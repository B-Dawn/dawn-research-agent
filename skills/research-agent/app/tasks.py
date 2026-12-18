#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""论文任务档案层（零依赖）。

解决的问题：以前 pipeline.json / paperflow.json 里**每个用户只有一份状态**，
跑新论文会把旧论文的实验结果、文献、初稿全部覆盖——这就是「缓冲冲突」。

本模块引入贯穿全局的「论文任务」概念：每篇论文 = 一个独立任务档案，
拥有自己的选题链路状态、论文全流程状态、缓存、模型、运行时间与得分。
历史任务全部保留，可在工作台 / 记录页 / 我的论文之间自由切换。

存储分工：
  data/tasks.json      —— 任务元数据（标题、类型、模型、创建/完成时间、状态、得分、目标期刊、投稿分析）
  data/pipeline.json   —— 每个任务的选题链路状态（见 pipeline.py，结构 {current, tasks:{tid:{...}}}）
  data/paperflow.json  —— 每个任务的论文全流程状态（见 paperflow.py，结构同上）

本模块是"当前任务指针"的唯一权威来源：切换任务时同时写入三个文件，保证三者一致。
"""

import json
import math
import os
import threading
import time

_DATA_DIR = (os.environ.get("POXIAO_DATA_DIR") or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")))  # 云沙箱部署时指向项目外持久目录，避免每次发布覆盖运行数据
_FILE = os.path.join(_DATA_DIR, "tasks.json")
_LOCK = threading.RLock()
_EMPTY = {"users": {}}

# 任务状态机
ST_ACTIVE = "active"      # 进行中
ST_DONE = "done"          # 已跑完（终稿已入库）
ST_ABORT = "aborted"      # 中途停止/失败
ST_LABEL = {ST_ACTIVE: "进行中", ST_DONE: "已完成", ST_ABORT: "已中断"}

META_FIELDS = ("title", "title_en", "input_type", "direction", "model_id", "model_name",
               "created", "updated", "finished", "status", "score", "target_journal",
               "paper_id", "journal_analysis", "journal_analysis_ts", "note",
               # —— 产物保留策略（见 artifacts.py）——
               #   retention   "30d"（默认，未下载，到期自动清除）| "keep"（已下载/长期保留）
               #   downloaded_at 用户下载成果的时间（一旦有值就转 keep）
               #   expires_at    到期时间（仅 30d 时有意义）
               #   cleared_at    产物被清除的时间（墓碑，记录本身保留）
               "retention", "downloaded_at", "expires_at", "cleared_at", "clear_note",
               # —— 教师共享（mentor.py）：被共享的学生名单（仅教师 owner 维护）——
               "shared_with")

RETENTION_DAYS = 30          # 未下载的论文产物保留天数（用户口径）
RET_30D = "30d"
RET_KEEP = "keep"


# ================================================================ IO
def _load():
    if os.path.isfile(_FILE):
        try:
            with open(_FILE, "r", encoding="utf-8") as f:
                o = json.load(f)
            o.setdefault("users", {})
            return o
        except Exception:
            pass
    return json.loads(json.dumps(_EMPTY))


def _save(obj):
    os.makedirs(_DATA_DIR, exist_ok=True)
    tmp = _FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    for i in range(5):
        try:
            os.replace(tmp, _FILE)
            return
        except PermissionError:
            if i == 4:
                with open(_FILE, "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False, indent=1)
                return
            time.sleep(0.15)


def _user(obj, by):
    return obj.setdefault("users", {}).setdefault(by or "", {"current": "", "items": {}, "order": []})


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


def new_id():
    return "t%d" % int(time.time() * 1000)


# ================================================================ 与两个引擎对接（懒加载，避免循环依赖）
def _engine(modname):
    try:
        return __import__(modname)
    except Exception:
        return None


def _engine_ids(by):
    """返回 ({tid: True}, current) —— 从 pipeline/paperflow 实际存储中读出任务槽。"""
    ids, cur = {}, ""
    for name in ("pipeline", "paperflow"):
        m = _engine(name)
        if not m or not hasattr(m, "task_ids"):
            continue
        try:
            got, c = m.task_ids(by)
        except Exception:
            got, c = [], ""
        for t in got or []:
            ids[t] = True
        cur = cur or (c or "")
    return ids, cur


def _push_current(by, tid):
    """把当前任务指针写入两个引擎（不存在则创建空槽）。"""
    for name in ("pipeline", "paperflow"):
        m = _engine(name)
        if not m or not hasattr(m, "switch_task"):
            continue
        try:
            m.switch_task(by, tid)
        except Exception:
            pass


def _drop_in_engines(by, tid):
    for name in ("pipeline", "paperflow"):
        m = _engine(name)
        if not m or not hasattr(m, "drop_task"):
            continue
        try:
            m.drop_task(by, tid)
        except Exception:
            pass


# ================================================================ 对外接口
def _synth(by, tid, raw):
    """没有元数据的旧任务 → 从实际状态合成一条，保证老数据在列表里可见。"""
    title, direction, created, finished, score, status = "", "", "", "", None, ST_ACTIVE
    try:
        p = _engine("pipeline")
        st = p.state(by, tid) if (p and hasattr(p, "state")) else None
        if st:
            t = st.get("topic") or {}
            title = (t.get("topic") if isinstance(t, dict) else t) or ""
            direction = st.get("direction") or ""
            created = st.get("ts") or ""
            if any((s.get("status") == "ok") for s in (st.get("stages") or [])):
                if not title:
                    status = ST_ABORT
    except Exception:
        pass
    try:
        pf = _engine("paperflow")
        st2 = pf.state(by, tid) if (pf and hasattr(pf, "state")) else None
        if st2:
            title = (st2.get("topic") or title) or ""
            sc = st2.get("scores") or []
            vals = []
            for x in sc:
                if isinstance(x, dict) and x.get("score"):
                    vals.append(x.get("score"))
                elif isinstance(x, (int, float)):
                    vals.append(x)
            if vals:
                score = max(vals)
            if st2.get("done"):
                status = ST_DONE
            pid = st2.get("mypaper_id") or ""
            if pid:
                raw.setdefault("paper_id", pid)
    except Exception:
        pass
    return {"id": tid, "title": title or "(未命名论文)", "title_en": "",
            "input_type": "topic" if title else "direction", "direction": direction,
            "model_id": "", "model_name": "", "created": created, "updated": created,
            "finished": finished, "status": status, "score": score,
            "target_journal": "", "paper_id": raw.get("paper_id") or "",
            "journal_analysis": "", "journal_analysis_ts": "", "note": "（历史任务，自动归档）"}


def items(by, include_empty=False):
    """列出该用户的全部论文任务（新→旧）。"""
    with _LOCK:
        obj = _load()
        u = _user(obj, by)
        meta = u.get("items") or {}
        ids, cur = _engine_ids(by)
        for tid in meta:
            ids.setdefault(tid, True)
        out = []
        for tid in ids:
            m = meta.get(tid)
            if not m:
                m = _synth(by, tid, {})
                obj.setdefault("users", {}).setdefault(by or "", {"current": "", "items": {}, "order": []})
                _user(obj, by).setdefault("items", {})[tid] = m
            row = dict(m)
            row["id"] = tid
            row["current"] = (tid == (u.get("current") or cur))
            row["status_label"] = ST_LABEL.get(row.get("status") or ST_ACTIVE, "进行中")
            out.append(row)
        # 排序：当前置顶，其余按创建时间倒序
        out.sort(key=lambda r: (0 if r.get("current") else 1, str(r.get("created") or ""), r.get("id") or ""),
                 reverse=False)
        # 当前在最前，其后按 created 新→旧
        cur_rows = [r for r in out if r.get("current")]
        rest = [r for r in out if not r.get("current")]
        rest.sort(key=lambda r: (str(r.get("created") or ""), r.get("id") or ""), reverse=True)
        out = cur_rows + rest
        if not include_empty:
            out = [r for r in out if not r.get("note") == "__placeholder__"]
        # 顺手把合成出来的元数据落盘，避免每次重算
        try:
            obj.setdefault("users", {}).setdefault(by or "", {}).setdefault("items", {}).update(
                {r["id"]: {k: r.get(k) for k in META_FIELDS} for r in out if r.get("id")})
            obj["users"][by or ""]["current"] = u.get("current") or cur
            _save(obj)
        except Exception:
            pass
        return out


def cur(by):
    with _LOCK:
        obj = _load()
        u = _user(obj, by)
        tid = u.get("current") or ""
        if not tid:
            _, c = _engine_ids(by)
            tid = c or ""
        return tid


def get(by, tid=None):
    tid = tid or cur(by)
    for r in items(by):
        if r.get("id") == tid:
            return r
    return {}


def ensure(by, bootstrap_title=""):
    """保证该用户至少有一个任务；返回当前任务 id。已存在则直接返回。"""
    with _LOCK:
        tid = cur(by)
        if tid:
            # 槽可能只在引擎里、元数据缺失 → items() 会自动补齐
            items(by)
            return tid
        # 老数据迁移：引擎里若已有槽，沿用最早的一个作为当前
        ids, c = _engine_ids(by)
        if c:
            _push_current(by, c)
            _set_meta(by, c, {"status": ST_ACTIVE}, only_if_missing=True)
            items(by)
            return c
        return create(by, {"title": bootstrap_title or "（新论文任务）",
                           "input_type": "direction"})["id"]


def create(by, meta=None):
    """新建任务档案并切为当前。meta: {title, input_type, model_id, model_name, direction}"""
    meta = dict(meta or {})
    tid = new_id()
    with _LOCK:
        obj = _load()
        u = _user(obj, by)
        # 同一毫秒内重复创建 → 加后缀
        while tid in (u.get("items") or {}):
            time.sleep(0.002)
            tid = new_id()
        row = {k: meta.get(k, "") for k in META_FIELDS}
        row["id"] = tid
        row["created"] = _now()
        row["updated"] = row["created"]
        row["status"] = row.get("status") or ST_ACTIVE
        row["title"] = row.get("title") or "（新论文任务）"
        row["input_type"] = row.get("input_type") or ("topic" if row.get("title") else "direction")
        u.setdefault("items", {})[tid] = row
        u["current"] = tid
        _save(obj)
    _push_current(by, tid)
    return dict(row)


def switch(by, tid):
    """切换当前任务（历史任务可切回去继续跑）。"""
    with _LOCK:
        obj = _load()
        u = _user(obj, by)
        ids, _ = _engine_ids(by)
        if tid not in (u.get("items") or {}) and tid not in ids:
            return {"ok": False, "error": "任务不存在"}
        u["current"] = tid
        _save(obj)
    _push_current(by, tid)
    return {"ok": True, "id": tid, "task": get(by, tid)}


def patch(by, tid, data, only_if_missing=False):
    """更新任务元数据（跑完时间 / 得分 / 目标期刊 / 入库 id…）。"""
    if not tid:
        return {}
    with _LOCK:
        obj = _load()
        u = _user(obj, by)
        row = (u.get("items") or {}).get(tid)
        if row is None:
            row = {"id": tid, "created": _now(), "status": ST_ACTIVE}
            u.setdefault("items", {})[tid] = row
        for k, v in (data or {}).items():
            if k not in META_FIELDS:
                continue
            if only_if_missing and row.get(k) not in (None, ""):
                continue
            if v is None:
                continue
            row[k] = v
        row["updated"] = _now()
        _save(obj)
        return dict(row)


def _set_meta(by, tid, data, only_if_missing=False):
    return patch(by, tid, data, only_if_missing=only_if_missing)


def mark_done(by, tid, score=None, paper_id="", title="", target_journal=""):
    d = {"status": ST_DONE, "finished": _now()}
    if score is not None:
        d["score"] = score
    if paper_id:
        d["paper_id"] = paper_id
    if title:
        d["title"] = title
    if target_journal:
        d["target_journal"] = target_journal
    return patch(by, tid, d)


def delete(by, tid):
    """删除任务档案：连同 pipeline / paperflow 里该任务的状态槽一起清掉。

    顺序很关键——必须**先把引擎里的状态槽删干净**，否则 items() 会从残留的槽
    重新"合成"出这条任务（表现为"删了又冒出来"）。故：先删引擎 → 再删元数据 → 兜底再删一次。
    """
    _drop_in_engines(by, tid)
    with _LOCK:
        obj = _load()
        u = _user(obj, by)
        items_map = u.setdefault("items", {})
        items_map.pop(tid, None)
        if u.get("current") == tid:
            rest = list(items_map.keys())
            u["current"] = rest[-1] if rest else ""
        _save(obj)
    _drop_in_engines(by, tid)          # 兜底：并发写入时可能被重新创建
    if not cur(by):
        create(by, {"title": "（新论文任务）"})
    return {"ok": True, "items": items(by)}


def resolve(by, tid):
    """前端传空 tid 时落到"当前任务"，避免各处重复判断。"""
    return (tid or "").strip() or cur(by)


def summary(by):
    """任务总览：总数 / 已完成 / 最近一篇。"""
    rows = items(by)
    done = [r for r in rows if r.get("status") == ST_DONE]
    return {"n": len(rows), "n_done": len(done), "n_active": len(rows) - len(done),
            "current": cur(by), "latest": (rows[0] if rows else {})}


def users():
    """全部用户（产物到期扫描需要遍历）。"""
    with _LOCK:
        return sorted((_load().get("users") or {}).keys())


# ================================================================ 产物保留策略
# 口径（用户定）：论文跑完 → 提示下载「实验数据 + 实验脚本 + 论文」；
# 若未下载 → 只保留 30 天，到期自动清除（每条论文显示删除倒计时）；
# 一旦下载过 → 转「长期保留」，不再倒计时。
def _parse_ts(s):
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime((s or "").strip(), f))
        except Exception:
            pass
    return None


def _fmt_ts(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def set_retention(by, tid, finished=None, days=RETENTION_DAYS):
    """跑完时登记保留策略：未下载 → finished + 30 天到期；已下载过 → 维持长期保留。"""
    row = get(by, tid) or {}
    fin = (finished or row.get("finished") or _now()).strip()
    if row.get("retention") == RET_KEEP or row.get("downloaded_at"):
        return patch(by, tid, {"finished": fin, "retention": RET_KEEP, "expires_at": ""})
    ts = _parse_ts(fin) or time.time()
    return patch(by, tid, {"finished": fin, "retention": RET_30D,
                           "expires_at": _fmt_ts(ts + days * 86400)})


def mark_downloaded(by, tid):
    """用户取走成果（打包下载 / 从「我的论文」下载）→ 转长期保留，停止倒计时。"""
    return patch(by, tid, {"downloaded_at": _now(), "retention": RET_KEEP, "expires_at": ""})


def retention_state(by, tid):
    """给界面用的保留状态：剩余天数 / 文案。"""
    row = get(by, tid) or {}
    ret = row.get("retention") or ""
    fin, dl = row.get("finished") or "", row.get("downloaded_at") or ""
    exp, clr = row.get("expires_at") or "", row.get("cleared_at") or ""
    base = {"retention": ret, "finished": fin, "downloaded_at": dl, "expires_at": exp,
            "cleared_at": clr, "days_left": None, "keep": False, "expired": False}
    if clr:
        return dict(base, label="产物已清除", expired=True)
    if not fin:
        return dict(base, label="未跑完")
    if ret == RET_KEEP or dl:
        return dict(base, retention=RET_KEEP, expires_at="", keep=True, label="已下载 · 长期保留")
    ts = _parse_ts(exp)
    if ts is None:
        return dict(base, label="已完成")
    left = int(math.ceil((ts - time.time()) / 86400.0))
    return dict(base, days_left=max(0, left), expired=left <= 0,
                label=("剩余 %d 天自动清除" % left) if left > 0 else "已到期，待清除")


def due_items(now=None):
    """全部「已到期且未下载、未清除」的任务：[(by, tid), ...]（单次读盘）。"""
    now = now or time.time()
    out = []
    with _LOCK:
        obj = _load()
        for by, u in (obj.get("users") or {}).items():
            for tid, row in (((u or {}).get("items")) or {}).items():
                row = row or {}
                if not row.get("finished"):
                    continue
                if row.get("cleared_at") or row.get("downloaded_at") \
                        or row.get("retention") == RET_KEEP:
                    continue
                ts = _parse_ts(row.get("expires_at"))
                if ts is not None and ts <= now:
                    out.append((by, tid))
    return out
