# -*- coding: utf-8 -*-
"""runlog —— 全流程运行状态与事件流（供「实时运行监控」秒级展示）。

落盘 data/runstate.json：
{
  "running": true, "kind": "论文全流程", "title": "题目…",
  "started_at": "2026-09-13 17:20:03", "updated_at": "…", "finished_at": "",
  "steps":  [{"name": "实验方案设计", "status": "ok", "note": "…", "ts": "…", "sec": 12.4}],
  "events": [{"ts": "…", "text": "…"}],           # 最多保留 300 条
  "result": {"ok": true, "note": "…", "outputs": {...}}
}

判定：running=True 但 updated_at 距今超过 STALE_SEC → 视为「已中断」（进程被杀/崩溃）。
"""
import json
import os
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = (os.environ.get("POXIAO_DATA_DIR") or os.path.abspath(os.path.join(_HERE, "..", "data")))  # 云沙箱部署时指向项目外持久目录，避免每次发布覆盖运行数据
_FILE = os.path.join(_DATA_DIR, "runstate.json")
_LOCK = threading.Lock()
STALE_SEC = 600          # 有后台心跳，此值只是最后兜底
_LAST = {"t": 0.0}          # 阶段计时用（进程内）


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _empty():
    return {"running": False, "kind": "", "title": "", "started_at": "", "updated_at": "",
            "finished_at": "", "steps": [], "events": [], "result": {}, "seq": 0,
            # 归属的「论文任务」id：跑完后前端据此把**该任务**的链路状态归零，
            # 而不是把当前下拉选中的任务当成刚跑完的那一个（用户可能中途切了任务）。
            "task_id": ""}


def _load():
    if os.path.isfile(_FILE):
        try:
            with open(_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            base = _empty()
            base.update(d or {})
            return base
        except Exception:
            pass
    return _empty()


def _save(d):
    os.makedirs(_DATA_DIR, exist_ok=True)
    tmp = _FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    for i in range(5):
        try:
            os.replace(tmp, _FILE)
            return
        except PermissionError:
            if i == 4:
                with open(_FILE, "w", encoding="utf-8") as f:
                    json.dump(d, f, ensure_ascii=False, indent=1)
                return
            time.sleep(0.15)


def _mutate(fn):
    with _LOCK:
        d = _load()
        fn(d)
        d["updated_at"] = _now()
        _save(d)
        return d


def _event(d, text):
    if not text:
        return
    d.setdefault("events", []).append({"ts": _now(), "text": text[:400]})
    d["events"] = d["events"][-300:]


def _beat(started_at):
    """心跳：运行期间每 15s 刷新 updated_at，避免长环节被误判为中断。"""
    while True:
        time.sleep(15)
        try:
            d = _load()
            if not d.get("running") or d.get("started_at") != started_at:
                return
            def _tick(x):
                x["beats"] = int(x.get("beats") or 0) + 1
            _mutate(_tick)
        except Exception:
            return


def begin(kind, title="", note="", total=0, task_id=""):
    """开始一次运行（若已在运行，则追加一条事件而不重置）。"""
    _LAST["t"] = time.time()

    def fn(d):
        if d.get("running"):
            _event(d, "（续跑）%s%s" % (note or "", ("｜" + title) if title else ""))
            if title:
                d["title"] = title
            if task_id:
                d["task_id"] = task_id
            # 全流程会分两段各自 begin（选题链路 → 论文链路）。分母必须**累加**，
            # 否则第二段的环节数没有计入分母，进度会一直停在 100%（看似跑完其实还在跑）。
            if total:
                d["total"] = int(d.get("total") or 0) + int(total or 0)
            return
        fresh = _empty()
        d.clear()
        d.update(fresh)
        d.update({"running": True, "kind": kind or "全流程", "title": title or "",
                  "started_at": _now(), "total": int(total or 0),
                  "task_id": task_id or ""})
        _event(d, "启动：%s%s" % (kind or "全流程", ("｜" + title) if title else ""))
    d = _mutate(fn)
    try:
        if d.get("running"):
            threading.Thread(target=_beat, args=(d.get("started_at"),), daemon=True).start()
    except Exception:
        pass
    return d


def step(name, status="ok", note="", detail=""):
    """记录一个环节的状态（同名的会覆盖，保留耗时）。"""
    t = time.time()
    sec = round(t - _LAST.get("t", t), 1)
    _LAST["t"] = t

    def fn(d):
        steps = [s for s in d.get("steps", []) if s.get("name") != name]
        steps.append({"name": name, "status": status, "note": (note or "")[:200],
                      "detail": (detail or "")[:400], "ts": _now(), "sec": sec})
        d["steps"] = steps[-40:]
        icon = {"ok": "完成", "warn": "注意", "fail": "失败", "blocked": "受阻",
                "skip": "跳过", "run": "进行中"}.get(status, status)
        _event(d, "【%s】%s %s%s" % (icon, name, ("（%.1fs）" % sec) if sec else "",
                                    ("：" + note[:120]) if note else ""))
    return _mutate(fn)


def event(text):
    return _mutate(lambda d: _event(d, text))


def end(ok=True, note="", outputs=None):
    def fn(d):
        d["running"] = False
        d["finished_at"] = _now()
        d["result"] = {"ok": bool(ok), "note": (note or "")[:300],
                       "outputs": outputs or {}, "finished_at": d["finished_at"]}
        _event(d, ("已结束：" if ok else "异常结束：") + (note or "")[:150])
    return _mutate(fn)


def finish_if_running(ok=True, note=""):
    """兜底收尾：**仅当仍处于 running** 时才写结束。

    为什么需要：全流程（full=True）的收尾由 paperflow 负责，但 paperflow 若提前
    返回或未走到自己的 runlog.end()，runlog 会永远停在 running=True；心跳线程随
    之结束，超过 STALE_SEC 后前端就会把一次**已正常结束**的运行显示成
    「已中断（进程可能被终止）」。所以每个后台执行入口都要在退出前调用本函数。
    """
    try:
        if not _load().get("running"):
            return _load()
    except Exception:
        return _load()
    return end(ok=ok, note=note or "全流程结束")


def get():
    """给前端：附带 running 有效性判定与派生字段。"""
    d = _load()
    stale = False
    if d.get("running") and d.get("updated_at"):
        try:
            tt = time.mktime(time.strptime(d["updated_at"], "%Y-%m-%d %H:%M:%S"))
            stale = (time.time() - tt) > STALE_SEC
        except Exception:
            stale = False
    steps = d.get("steps") or []
    done = len([s for s in steps if s.get("status") in ("ok", "skip", "warn")])
    bad = len([s for s in steps if s.get("status") in ("fail", "blocked")])
    cur = ""
    for s in reversed(steps):
        if s.get("status") not in ("ok", "skip"):
            cur = s.get("name") or ""
            break
    if not cur and steps:
        cur = steps[-1].get("name") or ""
    elapsed = 0
    if d.get("started_at"):
        try:
            t0 = time.mktime(time.strptime(d["started_at"], "%Y-%m-%d %H:%M:%S"))
            t1 = time.time() if d.get("running") and not stale else \
                time.mktime(time.strptime(d.get("finished_at") or d["updated_at"],
                                          "%Y-%m-%d %H:%M:%S"))
            elapsed = max(0, int(t1 - t0))
        except Exception:
            elapsed = 0
    total = max(int(d.get("total") or 0), len(steps))
    return {"running": bool(d.get("running")) and not stale,
            "total_planned": total,
            "interrupted": bool(d.get("running")) and stale,
            "kind": d.get("kind") or "", "title": d.get("title") or "",
            "task_id": d.get("task_id") or "",
            "current": cur, "elapsed_sec": elapsed,
            "started_at": d.get("started_at") or "", "updated_at": d.get("updated_at") or "",
            "finished_at": d.get("finished_at") or "",
            "steps": steps, "events": (d.get("events") or [])[-40:],
            "result": d.get("result") or {},
            "progress": {"done": done, "bad": bad, "total": total,
                         "percent": int(round(done * 100.0 / total)) if total else 0}}


def reset():
    def fn(d):
        d.clear()
        d.update(_empty())
    return _mutate(fn)
