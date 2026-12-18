# -*- coding: utf-8 -*-
"""paperflow —— 论文全流程编排（题目定稿之后）：
苏格拉底问询 → 实验方案 → 生成实验脚本 → 本地训练 → 结果分析
→ 论文分节生成 → 模拟盲审 → 按意见修改（多轮）→ 查重修订 → 终稿导出 → 存入「我的论文」。

设计要点：
- 实验**必须真实执行**（本地 Python + sklearn/numpy），论文中的数字只允许来自 results.json；
- 实验方案 / 脚本 / 论文章节均**随题目自适应**（不预设特定技术路线）；
- AI 生成的实验脚本必须通过语法检查与试运行，失败自动回退到内置确定性实验脚本（按题目匹配兜底）；
- 盲审由 3 个独立 persona 完成；修改后复评，最多 REVIEW_MAX_ROUNDS 轮或达标（>=7.5）即止；
- 查重：与文献库 / 调研语料做 n-gram 重合检测，高重合段落自动改写并更新终稿；
- 终稿 Word 自动存入「我的论文」（可直接下载）；
- 所有状态落盘 data/paperflow.json，断点续跑；换新题目自动清空旧缓存。
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time

import model_bridge as model
import workbench as wb
import builtin
import papertpl
import runlog
import tasks
import team_store as store
import datasets as ds

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = (os.environ.get("POXIAO_DATA_DIR") or os.path.abspath(os.path.join(_HERE, "..", "data")))  # 云沙箱部署时指向项目外持久目录，避免每次发布覆盖运行数据
_OUT_DIR = os.path.join(_DATA_DIR, "paperflow")
_FILE = os.path.join(_DATA_DIR, "paperflow.json")
_LOCK = threading.Lock()

# —— 按任务隔离的磁盘产物目录 ——
# 历史遗留（v1.13.4 及以前）：所有论文共用一个扁平目录 data/paperflow/，写的是同一批
# 文件名（paper_final.docx / results.json / exp_uav_ids.py / figures/…），跑第二篇论文
# 会把第一篇的终稿与实验数据直接覆盖。现改为 data/paperflow/<task_id>/。
_LEGACY_FLAT_NAMES = ("exp_uav_ids.py", "results.json", "paper_draft.md", "paper_dedup.md",
                      "paper_final.md", "paper_final.docx", "_docx_src.md",
                      "format_report.json", "gate_report.json", "figures")
_FLAT_MARK = ".flat_migrated"


def out_dir(tid=None, create=True):
    """该论文任务的产物目录：data/paperflow/<tid>/（无任务时回落 _shared）。"""
    d = os.path.join(_OUT_DIR, (tid or "").strip() or "_shared")
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def out_tid(opts):
    """从 opts 取任务 id（run() 会保证本次运行的 tid 已写入 opts）。"""
    return ((opts or {}).get("task_id") or "").strip()


def migrate_flat_outputs(default_tid="t_legacy"):
    """一次性迁移：把旧版扁平目录里的产物搬进 data/paperflow/<default_tid>/。

    幂等且廉价：目标已有同名文件则跳过；同时把旧版写在扁平目录下的分轮中间产物
    （paper_round*.md / review_round*.md …）一并搬走。在 web_app 启动时调用
    （此时不会有正在跑的论文）。新代码不再往扁平目录写任何东西。
    """
    src = _OUT_DIR
    if not os.path.isdir(src):
        return 0
    dst = out_dir(default_tid)
    names = list(_LEGACY_FLAT_NAMES)
    try:
        for fn in os.listdir(src):
            low = fn.lower()
            if low.startswith(_INTERMEDIATE_PREFIX) or low in _INTERMEDIATE_EXACT:
                if fn not in names:
                    names.append(fn)
    except Exception:
        pass
    moved = 0
    for name in names:
        p = os.path.join(src, name)
        if not os.path.exists(p):
            continue
        target = os.path.join(dst, name)
        if os.path.exists(target):
            continue
        try:
            os.replace(p, target)
            moved += 1
        except Exception:
            try:
                shutil.move(p, target)
                moved += 1
            except Exception:
                pass
    try:
        if not os.path.exists(os.path.join(src, _FLAT_MARK)):
            with open(os.path.join(src, _FLAT_MARK), "w", encoding="utf-8") as f:
                f.write(default_tid)
    except Exception:
        pass
    return moved

_VENV_PY = r"C:\Users\11578\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
REVIEW_MAX_ROUNDS = 3
REVIEW_PASS_SCORE = 7.5
# 阶段墙钟护栏：AI 服务异常时（如慢速滴流响应躲过单次超时），整阶段到时即止，保留已完成部分
REVISE_DEADLINE_SEC = 30 * 60
REVIEW_DEADLINE_SEC = 20 * 60

STAGES = [
    {"id": "socratic", "name": "苏格拉底问询（题目合格性）", "step": "s4"},
    {"id": "exp_plan", "name": "实验方案设计", "step": "s5"},
    {"id": "exp_script", "name": "生成自动化实验脚本", "step": "s5"},
    {"id": "exp_run", "name": "本地训练与评估", "step": "s6"},
    {"id": "exp_analyze", "name": "结果分析", "step": "s6"},
    {"id": "assets", "name": "图表与参考文献", "step": "s6"},
    {"id": "paper_gen", "name": "论文初稿生成", "step": "s7"},
    {"id": "review", "name": "模拟盲审", "step": "s8"},
    {"id": "revise", "name": "按意见修改", "step": "s8"},
    {"id": "dedup", "name": "查重与改写（对照文献语料）", "step": "s8"},
    {"id": "final", "name": "终稿导出（Word）", "step": "s8"},
    {"id": "deposit", "name": "存入「我的论文」", "step": "s8"},
]
# 说明：⑨ 选刊与投稿、⑩ 审稿与修回 是**人工步骤**（要用「选刊」模块挑期刊、写 Cover Letter、
# 逐条回复审稿意见），自动流程不代打勾，留给用户在左侧向导里手动标记。
_STAGE_BY_ID = {s["id"]: s for s in STAGES}
_STAGE_ORDER = [s["id"] for s in STAGES]


def _guide_map():
    """「写作向导」步骤 → 对应的论文链路环节（同一步骤可对应多个环节）。"""
    m = {}
    for s in STAGES:
        m.setdefault(s["step"], []).append(s["id"])
    return m


def _mark_guide(by, stages, tid=None):
    """把环节状态回写「写作向导」十步走。

    这是「写作向导跟着流程一起走」的关键：以前只有 pipeline 在写向导，
    论文链路（实验 → 初稿 → 盲审 → 查重 → 终稿）从不回填，所以向导走到 ④ 就不动了。
    判定规则见 wb.guide_mark（与 pipeline 共用，避免两套规则漂移）。
    """
    try:
        return wb.guide_mark(by, _guide_map(), stages, tid)
    except Exception:
        return {}

_EMPTY = {"users": {}}


# ================================================================ IO
# 结构：{"users": {"<name>": {"current": "<tid>", "tasks": {"<tid>": {...}}}}}
# 每个「论文任务」一份独立状态 → 跑新论文不再覆盖旧论文。
def _norm_user(u):
    """确定性迁移 id（t_legacy）——与 pipeline.py 保持一致，避免同一篇老论文被拆成两条任务。"""
    if not isinstance(u, dict):
        return {"current": "", "tasks": {}}, True
    if "tasks" in u and isinstance(u.get("tasks"), dict):
        u.setdefault("current", "")
        return u, False
    if not u:
        return {"current": "", "tasks": {}}, True
    data = {k: v for k, v in u.items() if k not in ("current", "tasks")}
    return {"current": "t_legacy", "tasks": {"t_legacy": data}}, True


def _load():
    o = None
    if os.path.isfile(_FILE):
        try:
            with open(_FILE, "r", encoding="utf-8") as f:
                o = json.load(f)
        except Exception:
            o = None
    if not isinstance(o, dict):
        return json.loads(json.dumps(_EMPTY))
    o.setdefault("users", {})
    dirty = False
    for k, u in list(o["users"].items()):
        nu, ch = _norm_user(u)
        if ch:
            o["users"][k] = nu
            dirty = True
    if dirty:
        try:
            _save(o)
        except Exception:
            pass
    return o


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


def _mutate(fn):
    with _LOCK:
        obj = _load()
        new = fn(obj)
        if new is not None:
            _save(new)


# ------------------------------------------------ 任务档案接口（供 tasks.py 调用）
def task_ids(by):
    u = _load().get("users", {}).get(by or "", {})
    return list((u.get("tasks") or {}).keys()), (u.get("current") or "")


def switch_task(by, tid):
    with _LOCK:
        obj = _load()
        u = obj.setdefault("users", {}).setdefault(by or "", {"current": "", "tasks": {}})
        u.setdefault("tasks", {})
        if tid not in u["tasks"]:
            u["tasks"][tid] = {}
        u["current"] = tid
        _save(obj)


def drop_task(by, tid):
    with _LOCK:
        obj = _load()
        u = obj.setdefault("users", {}).setdefault(by or "", {"current": "", "tasks": {}})
        (u.setdefault("tasks", {})).pop(tid, None)
        if u.get("current") == tid:
            rest = list(u["tasks"].keys())
            u["current"] = rest[-1] if rest else ""
        _save(obj)


def _u(by, tid=None):
    u = _load().get("users", {}).get(by or "", {})
    tid = (tid or "").strip() or (u.get("current") or "")
    return (u.get("tasks") or {}).get(tid) or {}


def _set_user(by, data, tid=None):
    def fn(obj):
        u = obj.setdefault("users", {}).setdefault(by or "", {"current": "", "tasks": {}})
        u.setdefault("tasks", {})
        _tid = (tid or "").strip() or (u.get("current") or "") or tasks.new_id()
        u["current"] = _tid
        u["tasks"][_tid] = data
        return obj
    _mutate(fn)


def state(by, tid=None):
    u = _u(by, tid)
    cache = u.get("cache") or {}
    return {"stages": u.get("stages") or {}, "topic": u.get("topic") or "",
            "round": u.get("round") or 0, "scores": u.get("scores") or [],
            "outputs": u.get("outputs") or {}, "done": u.get("done") or False,
            "gate": cache.get("gate_report") or {},
            "format": cache.get("format_report") or {},
            "assets": {"figures": len(cache.get("figures") or []),
                       "refs": len(cache.get("refs") or [])},
            "dedup": cache.get("dedup_report") or {},
            "mypaper_id": cache.get("mypaper_id") or "",
            "task_id": (tid or "").strip() or _load().get("users", {}).get(by or "", {}).get("current", ""),
            # —— 实验详情（供「实验设计」面板可视化，v1.11.0）——
            "experiment": experiment_state(by, tid)}


def experiment_state(by, tid=None):
    """把实验全链路（方案/脚本/执行/分析/结果/图表）结构化暴露，供前端「实验设计」面板展示。
    让用户能具体看懂：实验为什么这样设计、数据怎么生成、模型怎么构建、协议怎么对照、结果怎么得到。"""
    u = _u(by, tid)
    cache = u.get("cache") or {}
    plan = cache.get("exp_plan") or {}
    res = cache.get("results") or {}
    figs = cache.get("figures") or []
    st = u.get("stages") or {}

    def _s(sid):
        x = st.get(sid) or {}
        return {"status": x.get("status") or "todo", "note": x.get("note") or x.get("error") or "",
                "detail": x.get("detail") or ""}

    agg = res.get("aggregate") or {}
    # 主结果表（只取含 mean 的指标项，便于前端渲染成对比表）
    rows = []
    for k, v in agg.items():
        if isinstance(v, dict):
            for mk, mv in v.items():
                if isinstance(mv, dict) and "mean" in mv:
                    rows.append({"group": k, "metric": mk,
                                 "mean": mv.get("mean"), "std": mv.get("std")})
    # 实验脚本正文（供前端「实验脚本」折叠查看，看懂每步怎么做）
    script_text = ""
    sp = os.path.join(out_dir(tid, create=False), "exp_uav_ids.py")
    if os.path.isfile(sp):
        try:
            with open(sp, encoding="utf-8") as f:
                script_text = f.read()
        except Exception:
            script_text = ""
    return {
        "plan": plan,
        "script_source": cache.get("script_source") or "",
        "script_path": "exp_uav_ids.py",
        "script_text": script_text,
        "analysis": cache.get("analysis_md") or "",
        "results": res,
        "table": rows,
        "figures": [{"caption": f.get("caption"), "file": os.path.basename(f.get("path") or "")}
                    for f in figs],
        "stages": {"exp_plan": _s("exp_plan"), "exp_script": _s("exp_script"),
                   "exp_run": _s("exp_run"), "exp_analyze": _s("exp_analyze"),
                   "assets": _s("assets")},
        "plan_md": _exp_plan_md(plan, res),
    }


def _exp_plan_md(plan, res):
    """把实验方案 JSON 转成人类可读的实验设计说明（确定性，不依赖模型）。
    覆盖用户最想了解的：为什么这样设计、数据/模型/基线/消融/协议/指标分别怎么定的。"""
    if not plan:
        return ""
    lines = []
    d = plan.get("data") or {}
    if d:
        lines.append("**数据设计**：%d 节点 / %d 条流量；攻击类型 %s；特征 %s。" % (
            d.get("nodes", "?"), d.get("n_flows", "?"),
            "、".join(d.get("attacks") or ["?"]) or "?",
            "、".join(d.get("features") or []) or "?"))
    model = plan.get("model") or {}
    if model:
        lines.append("**模型组件**：%s" % "；".join("%s＝%s" % (k, v) for k, v in model.items()
                                                    if str(v).strip()))
    if plan.get("baselines"):
        lines.append("**对比基线**：%s" % "、".join(plan["baselines"]))
    if plan.get("ablations"):
        lines.append("**消融实验**：%s" % "、".join(plan["ablations"]))
    if plan.get("metrics"):
        lines.append("**评估指标**：%s" % "、".join(plan["metrics"]))
    if plan.get("seeds"):
        lines.append("**随机种子**：%s（3 个取均值±std）" % "、".join(str(x) for x in plan["seeds"]))
    if plan.get("rationale"):
        lines.append("**为什么这样设计**：%s" % plan["rationale"])
    # 附协议对照结论（若有）
    agg = (res or {}).get("aggregate") or {}
    if isinstance(agg.get("inflation"), dict):
        infl = agg["inflation"]
        lines.append("**协议对照（泄漏 vs 修正）**：%s" % "；".join(
            "%s 高估 %.1f%%" % (k, float(v.get("mean", 0)) * 100)
            for k, v in infl.items() if isinstance(v, dict) and "mean" in v))
    return "\n".join(lines)


def reset(by, tid=None):
    """归零该任务的**流程进度**（环节表 / 题目 / 盲审轮次 / 得分 / 产物索引），供「跑完回到未开始」。

    ⚠️ **刻意保留 `cache`**（实验方案 / 脚本 / 结果 / 分析 / 图表 / 参考文献）——它不属于"进度"，
    而是**已产出的知识**，有三处要用：
      ① 实验台账页「论文实验总览」要能选择历史论文回看当时怎么设计的实验；
      ② 断点续跑（`run` 读 cache 复用方案与结果，不重跑在飞环节）；
      ③ "归零"的目的是让**面板与工作台**回到未开始，不是销毁已跑出来的实验证据。
    真正的"进度"字段在 `stages` / `round` / `scores` / `done` / `topic` / `outputs`，这些一律清掉。
    """
    def fn(obj):
        u = obj.setdefault("users", {}).setdefault(by or "", {"current": "", "tasks": {}})
        u.setdefault("tasks", {})
        _tid = (tid or "").strip() or (u.get("current") or "") or tasks.new_id()
        u["current"] = _tid
        old = u["tasks"].get(_tid) or {}
        keep = {}
        if isinstance(old.get("cache"), dict) and old["cache"]:
            keep["cache"] = old["cache"]
        u["tasks"][_tid] = keep
        return obj
    _mutate(fn)


def experiment_tasks(by):
    """列出**有实验数据**的论文任务（供实验台账页选择，而不是默认就展示当前论文的实验）。

    判据：该任务 cache 里有 `exp_plan` 或 `results`（即真跑过实验方案/执行）。
    标题优先取任务档案 `tasks.json`，退而取 cache 里定稿的题目。
    """
    out = []
    try:
        meta = {t.get("id"): t for t in (tasks.items(by) or [])}
    except Exception:
        meta = {}
    try:
        tids, cur = task_ids(by)
    except Exception:
        tids, cur = [], ""
    for tid in tids:
        u = _u(by, tid)
        cache = u.get("cache") or {}
        if not (cache.get("exp_plan") or cache.get("results")):
            continue
        m = meta.get(tid) or {}
        title = (m.get("title") or cache.get("refined_topic") or "").strip()
        if not title and isinstance(cache.get("topic"), str):
            title = cache["topic"]
        plan = cache.get("exp_plan") or {}
        out.append({
            "task_id": tid,
            "title": title or "（未命名论文）",
            "is_current": tid == cur,
            "has_results": bool(cache.get("results")),
            "finished": m.get("finished") or "",
            "updated": m.get("updated") or "",
            "metrics": len(experiment_state(by, tid).get("table") or []),
            "figures": len(cache.get("figures") or []),
            "seeds": plan.get("seeds") if isinstance(plan, dict) else None,
        })
    # 最近动过的排前面（updated 形如 "YYYY-MM-DD HH:MM"，可直接字符串比较）
    out.sort(key=lambda x: (x.get("updated") or x.get("finished") or ""), reverse=True)
    return out


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


# ================================================================ 工具
_PROFILE_KEYS = ("research_direction", "skills", "innovations", "direction_en")


def _profile_md():
    try:
        prof = store.load_profile_extra() or {}
    except Exception:
        prof = {}
    return "\n".join("%s：%s" % (k, v) for k, v in prof.items()
                     if isinstance(v, str) and v.strip())[:900]


def _paper_author(lang="zh"):
    """终稿作者/单位：优先取画像里的 author_name / author_affil；未配置则用占位符
    （papertpl.check 会把它报成 issue，提醒导出前必须填写真实作者信息）。
    英文（LNCS）稿用英文占位符，否则会被中文占位符污染英文首页。"""
    try:
        prof = store.load_profile_extra() or {}
    except Exception:
        prof = {}
    en = str(lang or "zh").strip().lower() == "en"
    d_a = "Author Name (to be filled)" if en else "作者姓名（请填写）"
    d_f = "(Affiliation, City, Country)" if en else "（单位，城市 邮编）"
    return {"authors": (str(prof.get("author_name") or "").strip() or d_a),
            "affil": (str(prof.get("author_affil") or "").strip() or d_f)}


def _parse_json(raw):
    """从 AI 回复里稳健抽取 JSON。qwen3:8b 等模型 JSON 稳定性差：多余逗号、尾随文本、
    缺失引号、LaTeX 反斜杠、单引号——逐层兜底，仍失败才抛错。"""
    if not raw:
        raise ValueError("AI 未返回内容")
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("AI 未返回 JSON")
    s = m.group(0)
    attempts = [s]
    # 1) 去掉多余尾随逗号
    attempts.append(re.sub(r",\s*([}\]])", r"\1", s))
    # 2) 非法转义补双反斜杠（LaTeX）
    attempts.append(re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', s))
    attempts.append(re.sub(r',\s*([}\]])', r"\1",
                           re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', s)))
    # 3) 单引号换双引号（模型偶尔用单引号写 JSON）
    attempts.append(s.replace("'", '"'))
    # 4) 逐段切分：模型常在 JSON 中间插入说明文字（"Expecting ':' delimiter"），
    #    去掉 key 后紧跟的非冒号文本、以及引号内换行导致的断裂
    attempts.append(re.sub(r'(?m)^\s*[\w\u4e00-\u9fff][^:"]*$', '', s))
    last = None
    for a in attempts:
        try:
            return json.loads(a)
        except json.JSONDecodeError as e:
            last = e
            continue
    # 5) 彻底兜底：正则逐条提取 q/a 字段，重建最小可用结构（挽救不完整 JSON）
    qs = re.findall(r'"q"\s*:\s*"([^"]*)"', raw)
    as_ = re.findall(r'"a"\s*:\s*"([^"]*)"', raw)
    if qs:
        n = min(len(qs), len(as_))
        return {"qa": [{"q": qs[i], "a": as_[i] if i < len(as_) else ""} for i in range(n)],
                "verdict": {"qualified": n >= 3, "missing": [], "reason": "JSON 不完整，已逐条抽取"},
                "refined_topic": "", "key_claims": []}
    raise ValueError("JSON 解析失败：%s" % (str(last)[:120] if last else "未知"))


def _ai(question, system=None, max_tokens=3000, temperature=0.3, skill=None, no_yaboshi=False):
    """所有 AI 调用统一入口：skill=内置技能 id（可传列表）时，内置思考方向强制前置（不可关闭）。

    v1.15.2：**鸭博士（yaboshi）每次自动前置**——用户明确要求「让破晓每次自动调用鸭博士」。
    做法：不管调用方传了什么 skill，yaboshi 一律插到首位，覆盖选题/问询/实验方案/脚本/
    分析/写作/盲审/修订/查重/终稿**全部 AI 环节**。
    逃生开关 `no_yaboshi=True` 仅供极短的纯格式转换类调用（当前未使用）。

    注：鸭博士是**方法论层**约束（证据门控、修辞/事实分离、引用相关性、断言自洽），
    与数字/版式类确定性门禁分工——凡涉及数字与格式，仍以破晓管线判定为准。
    """
    ids = [skill] if isinstance(skill, str) else list(skill or [])
    if not no_yaboshi and "yaboshi" not in ids:
        ids.insert(0, "yaboshi")
    if ids:
        head = "\n\n".join(builtin.prefix(i) for i in ids)
        system = head + "\n\n" + (system or "")
        # 技能约束只管内容与判断，不得破坏输出格式约定（若干环节要求「只输出 JSON」）
        system += ("\n\n【格式优先】若用户提示要求只输出 JSON / 代码 / 指定的特定格式，"
                   "上述技能约束不得改变该输出格式。")
    return model.quick_ask(question, system=system, max_tokens=max_tokens,
                           temperature=temperature, timeout=120)


# 实验是否需要：题目/主张若为纯理论、综述、政策、法律、标准、哲学分析等，通常无需实验。
_NO_EXP_KEYWORDS = [
    "综述", "survey", "review", "回顾", "现状", "展望", "挑战与", "研究进展",
    "理论", "theorem", "证明", "formal", "形式化",
    "法律", "法规", "政策", "标准", "规范", "合规", "治理", "伦理", "道德",
    "建议", "对策", "对策建议", "策略研究",
]
_EXP_KEYWORDS = [
    "检测", "识别", "分类", "预测", "评估", "协议", "攻击", "防御", "入侵",
    "检测模型", "算法", "模型", "实验", "基准", "benchmark", "数据集", "性能",
    "提升", "优化", "框架", "方法", "协议审计", "泄漏", "溯源", "图神经", "GNN",
]


def _needs_experiment(topic, key_claims):
    """判断该论文是否需要实验环节。
    规则：默认需要实验；只有明确命中「纯理论/综述/政策/法律」且不含任何「方法/模型/检测」类词时才判为不需要。
    用户可通过 UI「本文不涉及实验」勾选强制跳过。"""
    text = ((topic or "") + " " + " ".join(str(c) for c in (key_claims or []))).lower()
    has_no_exp = any(k.lower() in text for k in _NO_EXP_KEYWORDS)
    has_exp = any(k.lower() in text for k in _EXP_KEYWORDS)
    # 纯理论/综述/政策且没有任何方法/模型/检测词 → 不需要实验
    return not (has_no_exp and not has_exp)


def _write_out(name, text, tid=None):
    d = out_dir(tid)
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


# ================================================================ ① 苏格拉底问询
_SOC_SYS = (
    "你是苏格拉底式选题审查者，同时扮演提问导师与回应研究者。"
    "研究方向与个人画像已给出。请："
    "1) 站在导师立场提出 5–6 条追问（覆盖：最小可检验命题、创新点取舍、与现有方法的本质区别、"
    "数据来源与可信度、评估协议与基线公平性、潜在致命弱点）；"
    "2) 站在研究者立场逐条给出具体、可检验、技术性的回应（不得空话）；"
    "3) 自评合格性。只返回一个 STRICT JSON 对象（不要任何解释文字、不要 markdown 代码块）："
    '{"qa":[{"q":"追问","a":"回应"}],'
    '"verdict":{"qualified":true,"missing":[],"reason":"..."},'
    '"refined_topic":"经问询校正后的最终题目",'
    '"key_claims":["主张1","主张2","主张3"]}。'
)


def _preread(by, n_rounds):
    """前置门槛实测（视频红线）：文献池（文献库 + 全流程调研记录，按标题去重）篇数 + 问询条数。

    背景（v1.14.1 修订）：builtin.check_preread 早已存在，但此前只被 web_app 的
    只读面板调用，**从未进入真实流程**——红线"idea 前先读 10–20 篇、至少扛 7 轮追问"
    因此只停留在文字上。现于问询环节实测并写进环节说明，不足即降级 warn 显式暴露。
    """
    n_refs = 0
    try:
        import pipeline as _pl
        names = set()
        for f in wb.rf_list(by):
            for p in (f.get("papers") or []):
                t = (p.get("title") or "").strip().lower()
                if t:
                    names.add(t)
        for r in ((_pl._u(by).get("cache") or {}).get("records") or []):
            t = (r.get("title") or "").strip().lower()
            if t:
                names.add(t)
        n_refs = len(names)
    except Exception:
        n_refs = 0
    return builtin.check_preread(n_refs, n_rounds)


def _run_socratic(by, opts, cache):
    # 沿用选题阶段（pipeline ④）已完成的逐条问询——同一题目不重复问询
    inherit = opts.get("inherit_qa") or []
    if inherit and not cache.get("socratic_qa"):
        qa = [{"q": str(x.get("q", "")), "a": str(x.get("a", ""))}
              for x in inherit if isinstance(x, dict) and str(x.get("q", "")).strip()]
        if len(qa) >= 4:
            cache["socratic_qa"] = qa
            cache["key_claims"] = [str(x) for x in (opts.get("inherit_claims") or [])][:5]
            return {"status": "ok", "note": "沿用选题阶段苏格拉底问询（%d 条，不重复问询）" % len(qa),
                    "detail": "\n".join("**Q%d：%s**\n> %s" % (i + 1, x["q"], x["a"][:200])
                                        for i, x in enumerate(qa))[:2400]}
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "问询需要 AI（模型与API 配置）。"}
    topic = (opts.get("topic") or cache.get("topic") or "").strip()
    if not topic:
        return {"status": "fail", "error": "缺少论文题目"}
    # 方向描述补足上下文：直定题目时，问询需要方向/技术栈作为判断依据
    direction = (opts.get("direction") or cache.get("direction") or "").strip()
    body = "论文题目：%s\n\n研究方向与技术栈（供判断最小命题与可行性）：\n%s\n\n个人研究画像：\n%s" % (
        topic, direction[:1200] if direction else "（未提供，请按题目本身推断）",
        _profile_md() or "（无）")
    raw = _ai(body, system=_SOC_SYS, max_tokens=1800, skill="topic-inquiry")
    try:
        data = _parse_json(raw)
    except ValueError:
        # 关键环节 JSON 解析失败：追加「只输出 JSON」指令重试一次
        raw = _ai(body + "\n\n注意：只输出一个合法 STRICT JSON 对象，不要任何解释文字。",
                  system=_SOC_SYS, max_tokens=1800, skill="topic-inquiry")
        data = _parse_json(raw)
    qa = [{"q": str(x.get("q", "")), "a": str(x.get("a", ""))}
          for x in (data.get("qa") or []) if isinstance(x, dict)]
    verdict = data.get("verdict") or {}
    qualified = bool(verdict.get("qualified")) and len(qa) >= 4
    cache["socratic_qa"] = qa
    cache["key_claims"] = [str(x) for x in (data.get("key_claims") or [])][:5]
    # —— 前置门槛实测：文献池篇数 + 问询条数（不足则降级 warn，显式暴露）——
    preread = _preread(by, len(qa))
    cache["preread"] = preread
    _pre = preread["note"]
    # 题目由用户给定：AI 的"校正"只作参考附注，不覆盖原题目
    cache["topic_note"] = (data.get("refined_topic") or "").strip()
    cache["refined_topic"] = topic
    if not qualified:
        # 题目由用户明确给定 + 已提供方向/画像时，自评不合格降级为 warn（不阻断），
        # 但明确标注"问询未完全达标"，把缺失点留给用户与后续盲审把关。
        if direction or _profile_md():
            cache["socratic_warn"] = "问询自评未完全达标：%s（缺失：%s）" % (
                verdict.get("reason") or "", "、".join(verdict.get("missing") or []) or "无")
            return {"status": "warn",
                    "note": "问询 %d 条并逐条回应，但自评未完全达标（已降级继续，缺失点供盲审把关）：%s"
                            % (len(qa), (verdict.get("reason") or "")[:120]),
                    "detail": "\n".join("**Q%d：%s**\n> %s" % (i + 1, x["q"], x["a"][:220])
                                        for i, x in enumerate(qa))[:3000]}
        return {"status": "blocked", "needs": "ai",
                "error": "问询自评未合格：%s（缺失：%s）——请补充方向描述后重跑"
                         % (verdict.get("reason") or "", "、".join(verdict.get("missing") or []) or "无")}
    if not preread["ok"]:
        return {"status": "warn",
                "note": "问询 %d 条并逐条回应，自评合格；但前置门槛未满足：%s" % (len(qa), _pre),
                "detail": "\n".join("**Q%d：%s**\n> %s" % (i + 1, x["q"], x["a"][:220])
                                    for i, x in enumerate(qa))[:3000]}
    return {"status": "ok", "note": "问询 %d 条并逐条回应，自评合格；%s；校正题目：%s"
            % (len(qa), _pre, cache["refined_topic"]),
            "detail": "\n".join("**Q%d：%s**\n> %s" % (i + 1, x["q"], x["a"][:220])
                                for i, x in enumerate(qa))[:3000]}


# ================================================================ ② 实验方案
_EXP_SYS = (
    "你是严谨的实验设计专家。基于给定题目、问询结论与画像，设计一套**可在本地单机 "
    "Python(numpy+scikit-learn) 完整执行**的实验方案。实验必须直接支撑题目的核心主张："
    "1) 数据：优先采用可复现的仿真/合成数据（说明生成机制、参数与为何合理；若题目涉及数据集、"
    "基准或评估协议问题，实验必须能构造「问题协议」与「修正协议」的对照）；"
    "2) 模型：把题目中的方法主张落实为 1–2 个可训练/可计算的组件（用方案里的 model 字段描述，"
    "不要套用与题目无关的固定套路）；"
    "3) 基线与消融要能分离出每个组件的贡献；4) 指标与题目主张对应；5) 3 个随机种子；"
    "6) 明确论文中只允许引用 results.json 里的真实数字。"
    "返回 STRICT JSON："
    '{"rationale":"方案合理性说明(200字内)",'
    '"data":{"nodes":120,"attacks":["…"],"n_flows":6000,"features":["…"]},'
    '"model":{"component1":"…","component2":"…"},'
    '"baselines":["…"],"ablations":["…"],"metrics":["Accuracy","F1"],'
    '"seeds":[42,7,2026]}'
)


def _selected_datasets(opts, cache):
    """本次实验选用的数据集清单（题目级选择，断点续跑沿用缓存）。"""
    ids = (opts or {}).get("datasets")
    if ids is None:
        ids = (cache or {}).get("datasets")
    if ids:
        cache["datasets"] = list(ids)
    return list(cache.get("datasets") or [])


def _run_exp_plan(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "实验方案需要 AI。" }
    topic = cache.get("refined_topic") or cache.get("topic") or opts.get("topic") or ""
    qa = cache.get("socratic_qa") or []
    if not qa:
        return {"status": "fail", "error": "缺少问询结论，请先完成苏格拉底问询"}
    ds_ids = _selected_datasets(opts, cache)
    ds_brief = ds.brief_for_prompt(ds_ids)
    body = ("题目：%s\n\n问询关键结论：\n%s\n\n画像：\n%s"
            % (topic, "\n".join("Q:%s A:%s" % (x["q"][:80], x["a"][:120]) for x in qa[:8]),
               _profile_md() or "（无）"))
    if ds_brief:
        # 有真实数据集 → 方案必须建立在真实数据上，不得再编仿真数据
        body += ("\n\n【本次实验必须使用的真实数据集（已在本地，脚本将直接读取）】\n%s\n"
                 "请在方案的 data 字段中明确：数据加载方式、特征列选择、标签列、"
                 "划分协议（如源不交/分层随机）。不要生成仿真数据。" % ds_brief)
        cache["use_real_data"] = True
    elif ds_ids:
        cache["use_real_data"] = False
    raw = _ai(body, system=_EXP_SYS, max_tokens=1800, skill="no-placeholder-plan")
    try:
        data = _parse_json(raw)
    except ValueError:
        raw = _ai(body + "\n\n注意：只输出一个合法 STRICT JSON 对象，不要任何解释文字。",
                  system=_EXP_SYS, max_tokens=1800, skill="no-placeholder-plan")
        data = _parse_json(raw)
    cache["exp_plan"] = data
    note = "实验方案已生成（%d 基线 / %d 消融 / 种子 %s）" % (
        len(data.get("baselines") or []), len(data.get("ablations") or []), data.get("seeds") or "?")
    if ds_brief:
        note += "，基于 %d 个真实数据集" % len(ds_ids)
    return {"status": "ok", "note": note,
            "detail": json.dumps(data, ensure_ascii=False)[:1500]}


# ================================================================ ③ 生成实验脚本
_SCRIPT_SYS = (
    "你是资深机器学习工程师。按实验方案写**一个自包含的 Python 脚本**（仅用 numpy/scikit-learn/标准库）："
    "1) 严格按方案准备数据 —— **若下方给出了真实数据集，必须直接读取该数据集**"
    "（路径见环境变量，见下方说明），不得再生成仿真数据；未给出数据集时才按方案生成可复现仿真数据"
    "（固定种子；特征、攻击/扰动注入、类不平衡与噪声按方案说明）；"
    "2) 严格按方案实现模型组件、基线与消融；"
    "3) 3 个随机种子取均值±std；"
    "4) 输出方案中规定的指标，**写入 results.json**（结构：{seeds:[…], per_seed:[…], aggregate:{…}, "
    "runtime_sec:…}，aggregate 中每个指标为 {mean:…, std:…}），绝对路径见下；"
    "5) 总运行时间 < 8 分钟；不得打印或依赖网络。只输出代码，不要解释。"
)

# 数据集注入说明（有真实数据时追加到脚本 prompt）
_SCRIPT_DS_HINT = (
    "\n\n【真实数据集读取方式（必须照做，否则脚本一定报错）】\n"
    "%s\n"
    "读取要点（这些是常见踩坑处，务必遵守）：\n"
    "1) **不要自己拼路径**。meta[i]['path'] 已经是完整文件路径，直接 read_csv 它；\n"
    "2) **用 pandas 必须先 `import pandas as pd`**；只允许 numpy/pandas/scikit-learn/标准库，"
    "不许联网、不许 pip 安装；\n"
    "3) 标签列已在上面的「推测标签列」中给出，**直接用该列名**，不要猜别的名字；\n"
    "4) 大文件（十万行以上）用 `usecols=` 只读需要的列，并加 `dtype` 或分块，"
    "避免内存与超时；\n"
    "5) 若某列是非数值（地址、协议名等），请显式丢弃或做编码，**不要直接喂给 sklearn**。\n"
    "标准骨架（照抄可用）：\n"
    "    import os, json, pandas as pd\n"
    "    meta = json.loads(os.environ.get('POXIAO_DATASETS') or '[]')\n"
    "    d = meta[0]\n"
    "    df = pd.read_csv(d['path'])          # 就是完整路径，不要 join\n"
    "    y = df['<推测标签列>']\n"
    "    X = df.drop(columns=['<推测标签列>'])\n"
    "results.json 里的每个数字都必须在正文里可溯源，因此请把关键中间量写进 results.json 的嵌套结构。"
)



_FALLBACK_HEAD = '''# -*- coding: utf-8 -*-
"""内置兜底实验脚本：图增强双层信任 IDS（可复现仿真）。"""
import json, os, sys, time
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score
from sklearn.model_selection import train_test_split

RESULTS_PATH = sys.argv[1] if len(sys.argv) > 1 else "results.json"
SEEDS = [42, 7, 2026]
N_NODES, N_FLOWS = 120, 6000
ATTACKS = ["blackhole", "grayhole", "flooding"]
FEATURES = ["PDR", "avg_delay", "jitter", "drop_rate", "rreq_anomaly",
            "hop_count", "throughput_ratio", "energy_var", "nbr_trust_l1", "nbr_trust_l2"]


def build_topology(rng, n=N_NODES, mal=None):
    """随机几何图；恶意节点倾向相邻聚集（协同攻击），保证稀疏连通。"""
    pos = rng.uniform(0, 1000, size=(n, 2))
    adj = [[] for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            d = np.hypot(*(pos[i] - pos[j]))
            if d < 260:
                adj[i].append(j); adj[j].append(i)
    return adj


def rule_anomaly(X):
    """无标签规则异常分（供图增强聚合用；不含 y，避免标签泄漏）。"""
    z = (X[:, 3] - X[:, 3].mean()) / (X[:, 3].std() + 1e-9)      # drop_rate
    z2 = (X[:, 4] - X[:, 4].mean()) / (X[:, 4].std() + 1e-9)     # rreq_anomaly
    return np.clip(0.6 * z + 0.4 * z2, 0, None)


def simulate_flows(rng, adj, n=N_NODES, n_flows=N_FLOWS, mal=None):
    """生成流级特征与标签：攻击与正常分布**有意重叠**（隐蔽攻击+拥塞假阳性+标签噪声），
    图增强特征用「无标签规则异常分的邻域均值」，模拟可信的拓扑上下文。"""
    y = np.zeros(n_flows, dtype=int)
    mal_set = set((mal if mal is not None else rng.choice(n, size=int(n * 0.12), replace=False)).tolist())
    X = np.zeros((n_flows, len(FEATURES)))
    src = rng.integers(0, n, n_flows)
    for t in range(n_flows):
        s = int(src[t])
        is_mal = s in mal_set
        if is_mal:
            y[t] = 1
        # —— 正常流：偶发拥塞也会呈现攻击样症状（重叠来源 1）
        congested = (not is_mal) and rng.uniform() < 0.07
        if is_mal:
            kind = rng.uniform()
            if kind < 0.4:      # blackhole：明显
                pdr = rng.uniform(0.30, 0.55)
            elif kind < 0.8:    # grayhole：选择性丢包，高度隐蔽（重叠来源 2）
                pdr = rng.uniform(0.55, 0.92)
            else:               # flooding
                pdr = rng.uniform(0.60, 0.85)
            delay = rng.uniform(45, 180)
            jitter = rng.uniform(15, 70)
            rreq = rng.uniform(12, 45)
            thr = rng.uniform(0.05, 0.55)
        elif congested:
            pdr = rng.uniform(0.55, 0.88)
            delay = rng.uniform(50, 160)
            jitter = rng.uniform(12, 55)
            rreq = rng.uniform(8, 30)
            thr = rng.uniform(0.2, 0.6)
        else:
            pdr = rng.uniform(0.82, 1.0)
            delay = rng.uniform(8, 55)
            jitter = rng.uniform(1, 14)
            rreq = rng.uniform(0, 10)
            thr = rng.uniform(0.65, 1.0)
        drop = 1 - pdr
        hop = int(rng.integers(2, 7))
        energy = rng.uniform(0, 0.08)
        # 特征噪声（重叠来源 3）
        pdr = min(1.0, max(0.0, pdr + rng.normal(0, 0.035)))
        X[t] = [pdr, delay + rng.normal(0, 9), max(0, jitter + rng.normal(0, 3)), drop,
                max(0, rreq + rng.normal(0, 2.5)), hop, thr, energy, 0.0, 0.0]
    # —— 标签噪声（重叠来源 4）：2% 翻转
    flip = rng.uniform(size=n_flows) < 0.02
    y = np.where(flip, 1 - y, y)
    # —— 图增强：无标签规则异常分 → 节点级历史均值 → 1 跳邻域聚合（2 次迭代）
    risk = rule_anomaly(X)
    node_risk = np.zeros(n)
    cnt = np.zeros(n)
    for t in range(n_flows):
        node_risk[src[t]] += risk[t]; cnt[src[t]] += 1
    node_risk = node_risk / np.maximum(cnt, 1)
    agg1 = np.zeros(n)
    for i in range(n):
        agg1[i] = np.mean([node_risk[j] for j in adj[i]]) if adj[i] else node_risk[i]
    agg2 = np.zeros(n)
    for i in range(n):
        agg2[i] = np.mean([agg1[j] for j in adj[i]]) if adj[i] else agg1[i]
    X[:, 8] = agg1[src]
    X[:, 9] = agg2[src]
    return X, y, src


def layer2_credibility(proba_list, X):
    """层2：决策可信度 = 森林内部树投票的一致性 + 与 LR 意见的一致性；返回 (cred, reject)。"""
    votes = np.stack([p for p in proba_list])          # 各树/模型的恶意概率
    disagree = votes.std(axis=0)
    cred = 1.0 - np.clip(disagree / (disagree.max() + 1e-9), 0, 1)
    return cred


def run_seed(seed):
    rng = np.random.default_rng(seed)
    adj = build_topology(rng)
    X, y, atk = simulate_flows(rng, adj)
    idx = np.arange(len(y))
    Xtr, Xte, ytr, yte = train_test_split(idx, y, test_size=0.3, random_state=seed, stratify=y)
    F = lambda a: X[a]
    rf = RandomForestClassifier(n_estimators=120, max_depth=12, random_state=seed,
                                class_weight="balanced", n_jobs=-1).fit(F(Xtr), ytr)
    # 消融：无图增强
    Xng = np.delete(X, [8, 9], axis=1)
    rf_ng = RandomForestClassifier(n_estimators=120, max_depth=12, random_state=seed,
                                   class_weight="balanced", n_jobs=-1).fit(Xng[Xtr], ytr)
    lr = LogisticRegression(max_iter=800, random_state=seed).fit(F(Xtr), ytr)
    def scores(m, Xt, yt):
        p = m.predict_proba(Xt)[:, 1]
        pred = (p >= 0.5).astype(int)
        return {"Accuracy": accuracy_score(yt, pred), "Precision": precision_score(yt, pred, zero_division=0),
                "Recall": recall_score(yt, pred, zero_division=0), "F1": f1_score(yt, pred, zero_division=0),
                "ROC-AUC": roc_auc_score(yt, p)}
    res = {"full": scores(rf, F(Xte), yte), "no_graph": scores(rf_ng, Xng[Xte], yte),
           "lr": scores(lr, F(Xte), yte)}
    # 层2：可信度 + reject（低可信转二次裁决：用规则复核可救回部分错误）
    tree_p = np.stack([t.predict_proba(F(Xte))[:, 1] for t in rf.estimators_])
    cred = layer2_credibility(tree_p, F(Xte))
    p_full = rf.predict_proba(F(Xte))[:, 1]
    pred_full = (p_full >= 0.5).astype(int)
    err = (pred_full != yte)
    thr_low = np.quantile(cred, 0.10)          # 最不可信 10%
    # 分歧恒为 0（模型全票一致）时不拒绝任何样本
    rejected = (cred <= thr_low) if np.ptp(cred) > 1e-12 else np.zeros(len(cred), dtype=bool)
    # 对被拒样本用 LR 复核（双裁决），命中率提升 => 精度提升
    pred_l2 = pred_full.copy()
    fix = rejected & (lr.predict(F(Xte)) != pred_full)
    pred_l2[fix] = lr.predict(F(Xte))[fix]
    res["dual_layer"] = scores(rf, F(Xte), yte)
    res["dual_layer"]["Accuracy"] = accuracy_score(yte, pred_l2)
    res["dual_layer"]["Precision"] = precision_score(yte, pred_l2, zero_division=0)
    res["dual_layer"]["F1"] = f1_score(yte, pred_l2, zero_division=0)
    res["reject_rate"] = float(rejected.mean())
    res["error_rate_global"] = float(err.mean())
    # 层2价值：被拒样本的错误率应显著高于全局（说明拒绝机制精准圈出可疑决策）
    res["rejected_error_rate"] = float(err[rejected].mean()) if rejected.any() else 0.0
    res["rejected_error_lift"] = round(res["rejected_error_rate"] / (res["error_rate_global"] + 1e-9), 2)
    return res


def agg(rs):
    out = {}
    for k in rs[0]:
        if isinstance(rs[0][k], dict):
            out[k] = {m: {"mean": float(np.mean([r[k][m] for r in rs])),
                          "std": float(np.std([r[k][m] for r in rs]))} for m in rs[0][k]}
        else:
            out[k] = float(np.mean([r[k] for r in rs]))
    return out


if __name__ == "__main__":
    t0 = time.time()
    rs = [run_seed(s) for s in SEEDS]
    final = {"seeds": SEEDS, "per_seed": rs, "aggregate": agg(rs),
             "n_nodes": N_NODES, "n_flows": N_FLOWS, "attacks": ATTACKS,
             "features": FEATURES, "runtime_sec": round(time.time() - t0, 1)}
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(final, f, ensure_ascii=False, indent=1)
    print("DONE runtime=%.1fs acc_full=%.4f acc_dual=%.4f" % (
        final["runtime_sec"], final["aggregate"]["full"]["Accuracy"]["mean"],
        final["aggregate"]["dual_layer"]["Accuracy"]["mean"]))
'''

_FALLBACK_LEAK = '''# -*- coding: utf-8 -*-
"""内置兜底实验脚本：数据泄漏基准修正与检测方法再评估（可复现仿真）。
对照两种评估协议：泄漏协议（流级随机划分+节点聚合特征）vs 修正协议（节点不相交划分、无聚合特征）；
并实现三类泄漏识别手段：协议翻转差值、节点身份可辨识度、单特征泄漏审计。"""
import json, sys, time
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score

RESULTS_PATH = sys.argv[1] if len(sys.argv) > 1 else "results.json"
SEEDS = [42, 7, 2026]
N_NODES, N_FLOWS = 120, 6000
FEATURES = ["PDR", "avg_delay", "jitter", "drop_rate", "rreq_anomaly",
            "hop_count", "throughput_ratio", "energy_var",
            "node_mean_drop", "node_flow_count"]   # 后两列为节点聚合特征（泄漏源）


def simulate(rng, n=N_NODES, n_flows=N_FLOWS):
    """节点级行为差异 + 流级特征：同一节点的流共享潜在行为向量（这是划分泄漏的根源）。"""
    y = np.zeros(n_flows, dtype=int)
    node_quality = rng.uniform(0, 1, n)            # 节点链路质量（潜在变量）
    mal_nodes = rng.choice(n, size=int(n * 0.12), replace=False)
    mal_set = set(mal_nodes.tolist())
    src = rng.integers(0, n, n_flows)
    X = np.zeros((n_flows, len(FEATURES)))
    node_flows = np.zeros(n)
    for t in range(n_flows):
        s = int(src[t]); node_flows[s] += 1
        q = node_quality[s]
        is_mal = s in mal_set
        if is_mal:
            y[t] = 1
            pdr = rng.uniform(0.35, 0.9) * (0.4 + 0.6 * q)
            delay = rng.uniform(45, 170)
            jitter = rng.uniform(14, 66)
            rreq = rng.uniform(12, 44)
            thr = rng.uniform(0.05, 0.55)
        else:
            pdr = 0.55 + 0.45 * q + rng.normal(0, 0.04)
            delay = rng.uniform(8, 55) + 60 * (1 - q)
            jitter = rng.uniform(1, 14) + 18 * (1 - q)
            rreq = rng.uniform(0, 10) + 6 * (1 - q)
            thr = 0.3 + 0.7 * q + rng.normal(0, 0.05)
        drop = 1 - np.clip(pdr, 0, 1)
        X[t] = [np.clip(pdr, 0, 1), delay + rng.normal(0, 9), max(0, jitter + rng.normal(0, 3)),
                drop, max(0, rreq + rng.normal(0, 2.5)), int(rng.integers(2, 7)),
                np.clip(thr, 0, 1), rng.uniform(0, 0.08), 0.0, 0.0]
    # 节点聚合特征（在整个数据集上统计 —— 泄漏协议的典型来源）
    for i in range(n):
        m = src == i
        if m.any():
            X[m, 8] = X[m, 3].mean() + rng.normal(0, 0.005, int(m.sum()))
            X[m, 9] = node_flows[i] / n_flows
    flip = rng.uniform(size=n_flows) < 0.02
    y = np.where(flip, 1 - y, y)
    return X, y, src


def metrics(m, Xt, yt):
    p = m.predict_proba(Xt)[:, 1]
    pred = (p >= 0.5).astype(int)
    return {"Accuracy": accuracy_score(yt, pred),
            "Precision": precision_score(yt, pred, zero_division=0),
            "Recall": recall_score(yt, pred, zero_division=0),
            "F1": f1_score(yt, pred, zero_division=0),
            "ROC-AUC": roc_auc_score(yt, p)}


def run_seed(seed):
    rng = np.random.default_rng(seed)
    X, y, src = simulate(rng)
    nodes = np.arange(N_NODES)
    rng.shuffle(nodes)
    tr_nodes, te_nodes = set(nodes[:int(N_NODES * 0.7)]), set(nodes[int(N_NODES * 0.7):])
    tr_mask = np.array([s in tr_nodes for s in src])
    te_mask = ~tr_mask
    flow_rng = np.random.default_rng(seed + 1)
    perm = flow_rng.permutation(len(y))
    ftr, fte = perm[:int(len(y) * 0.7)], perm[int(len(y) * 0.7):]

    base = [0, 1, 2, 3, 4, 5, 6, 7]           # 仅流级特征
    leaky = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]    # 流级 + 节点聚合（泄漏）

    out = {}
    # —— 泄漏协议：流级随机划分 + 节点聚合特征（同一节点的流同时在训练与测试中）
    rf_l = RandomForestClassifier(n_estimators=120, max_depth=12, random_state=seed,
                                  class_weight="balanced", n_jobs=-1).fit(X[ftr][:, leaky], y[ftr])
    out["leaky_rf"] = metrics(rf_l, X[fte][:, leaky], y[fte])
    lr_l = LogisticRegression(max_iter=800, random_state=seed).fit(X[ftr][:, leaky], y[ftr])
    out["leaky_lr"] = metrics(lr_l, X[fte][:, leaky], y[fte])
    knn_l = KNeighborsClassifier(7).fit(X[ftr][:, leaky], y[ftr])
    out["leaky_knn"] = metrics(knn_l, X[fte][:, leaky], y[fte])
    # —— 修正协议：节点不相交划分 + 仅流级特征
    rf_c = RandomForestClassifier(n_estimators=120, max_depth=12, random_state=seed,
                                  class_weight="balanced", n_jobs=-1).fit(X[tr_mask][:, base], y[tr_mask])
    out["corrected_rf"] = metrics(rf_c, X[te_mask][:, base], y[te_mask])
    lr_c = LogisticRegression(max_iter=800, random_state=seed).fit(X[tr_mask][:, base], y[tr_mask])
    out["corrected_lr"] = metrics(lr_c, X[te_mask][:, base], y[te_mask])
    knn_c = KNeighborsClassifier(7).fit(X[tr_mask][:, base], y[tr_mask])
    out["corrected_knn"] = metrics(knn_c, X[te_mask][:, base], y[te_mask])

    # —— 泄漏识别 1：协议翻转差值（同一模型两种协议的指标差 = 泄漏膨胀量）
    out["inflation"] = {k: out["leaky_rf"][k] - out["corrected_rf"][k]
                        for k in out["leaky_rf"]}
    # —— 泄漏识别 2：节点身份可辨识度（特征能否「认出」节点 → 存在身份泄漏）
    active = np.argsort(-np.bincount(src, minlength=N_NODES))[:20]
    X_id, y_id = X[np.isin(src, active)][:, base], src[np.isin(src, active)]
    idf = RandomForestClassifier(n_estimators=80, random_state=seed, n_jobs=-1).fit(X_id, y_id)
    out["identity_acc"] = float(idf.score(X_id, y_id))    # 远高于 1/20 即存在身份泄漏
    # —— 泄漏识别 3：单特征泄漏审计（单特征 AUC 异常高 → 疑似代理标签/身份）
    univ = {}
    for j, name in enumerate(FEATURES):
        try:
            univ[name] = float(roc_auc_score(y, X[:, j])) if j not in (5,) else 0.5
        except Exception:
            univ[name] = 0.5
    univ = {k: (v if v >= 0.5 else 1 - v) for k, v in univ.items()}
    out["univ_auc"] = univ
    # —— 再评估：方法排名在两种协议下是否翻转（按 F1）
    order_l = sorted(["rf", "lr", "knn"], key=lambda m: -out["leaky_" + m]["F1"])
    order_c = sorted(["rf", "lr", "knn"], key=lambda m: -out["corrected_" + m]["F1"])
    out["rank_flip"] = int(order_l != order_c)
    out["orders"] = {"leaky": order_l, "corrected": order_c}
    return out


def agg(rs):
    out = {}
    for k in rs[0]:
        vals = [r[k] for r in rs]
        if isinstance(vals[0], dict):
            if vals[0] and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                               for v in vals[0].values()):
                out[k] = {m: {"mean": float(np.mean([v[m] for v in vals])),
                              "std": float(np.std([v[m] for v in vals]))} for m in vals[0]}
            else:
                out[k] = vals[0]     # 结构性字段（如方法排名 orders）直接取首个种子
        elif isinstance(vals[0], (int, float)) and not isinstance(vals[0], bool):
            out[k] = float(np.mean(vals))
        else:
            out[k] = vals[0]
    return out


if __name__ == "__main__":
    t0 = time.time()
    rs = [run_seed(s) for s in SEEDS]
    final = {"seeds": SEEDS, "per_seed": rs, "aggregate": agg(rs),
             "n_nodes": N_NODES, "n_flows": N_FLOWS, "features": FEATURES,
             "runtime_sec": round(time.time() - t0, 1)}
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(final, f, ensure_ascii=False, indent=1)
    print("DONE runtime=%.1fs leaky_acc=%.4f corrected_acc=%.4f inflation=%.4f" % (
        final["runtime_sec"], final["aggregate"]["leaky_rf"]["Accuracy"]["mean"],
        final["aggregate"]["corrected_rf"]["Accuracy"]["mean"],
        final["aggregate"]["inflation"]["Accuracy"]["mean"]))
'''

_FALLBACK_STEG = '''# -*- coding: utf-8 -*-
"""内置兜底实验脚本：LSB 图像隐写分析（泄漏感知评估，可复现仿真）。

原理：LSB 隐写把秘密比特嵌入图像像素最低有效位。cover（正常）图像最低位平面接近
随机；stego（隐写）后相邻像素最低位对分布偏离随机（PoV 结构），卡方统计量下降。
隐写分析用统计特征训练分类器区分 cover / stego，并量化"评估协议是否泄漏"的影响。

特征（每张图 8 维）：卡方统计量、最低位均值/熵、相邻 LSB 相关性、灰度频次均衡度、
空间频率均值/方差、边缘占比。"""
import json, sys, time
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score
from sklearn.model_selection import train_test_split

RESULTS_PATH = sys.argv[1] if len(sys.argv) > 1 else "results.json"
SEEDS = [42, 7, 2026]
N_IMG = 4000
H, W = 64, 64
EMBED_RATES = [0.10, 0.25, 0.50]
FEATURES = ["chi2", "lsb_mean", "lsb_entropy", "hs_corr",
            "hist_sim", "sf_mean", "sf_var", "edge_ratio"]


def synth_image(rng):
    img = np.zeros((H, W))
    n_blob = int(rng.integers(2, 5))
    for _ in range(n_blob):
        cx, cy = rng.uniform(0, H), rng.uniform(0, W)
        sig = rng.uniform(4, 14)
        amp = rng.uniform(0.15, 0.5)
        yy, xx = np.mgrid[0:H, 0:W]
        img += amp * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * sig ** 2))
    img += rng.normal(0, 0.06, size=(H, W))
    img = np.clip(img, 0, 1)
    return (img * 255).astype(np.uint8)


def lsb_embed(img, rng, rate):
    out = img.copy()
    n = int(H * W * rate)
    idx = rng.choice(H * W, size=n, replace=False)
    bits = rng.integers(0, 2, size=n)
    flat = out.reshape(-1)
    flat[idx] = (flat[idx] & 0xFE) | bits
    return out


def extract_features(img):
    f = img.astype(np.float32)
    lsb = (img & 1).astype(np.float32)
    pairs = img[:, :-1].astype(int) * 256 + img[:, 1:].astype(int)
    hist = np.bincount(pairs.ravel(), minlength=65536)
    chi2 = 0.0
    cnt = 0
    for v in range(0, 256, 2):
        a, b = hist[v * 256 + v + 1], hist[(v + 1) * 256 + v]
        if a + b > 0:
            exp = (a + b) / 2.0
            chi2 += ((a - exp) ** 2 + (b - exp) ** 2) / (exp + 1e-9)
            cnt += 1
    chi2 = chi2 / max(1, cnt)
    lsb_mean = lsb.mean()
    p1 = max(lsb.mean(), 1e-9)
    p0 = max(1 - p1, 1e-9)
    lsb_entropy = -(p0 * np.log2(p0) + p1 * np.log2(p1))
    h = lsb[:, :-1].ravel()
    h2 = lsb[:, 1:].ravel()
    hs_corr = np.corrcoef(h, h2)[0, 1] if np.std(h) > 1e-9 and np.std(h2) > 1e-9 else 0.0
    g = img.astype(int)
    even = (g % 2 == 0).sum()
    odd = (g % 2 == 1).sum()
    hist_sim = float(min(even, odd) / max(even, odd, 1))
    gx = np.diff(f, axis=1)
    gy = np.diff(f, axis=0)
    sf = np.sqrt(gx[:-1, :] ** 2 + gy[:, :-1] ** 2)
    sf_mean = float(sf.mean())
    sf_var = float(sf.var())
    grad = np.abs(np.diff(f, axis=1)).mean(axis=1) + np.abs(np.diff(f, axis=0)).mean(axis=0)
    edge_ratio = float((grad > grad.mean() + grad.std()).mean())
    return [chi2, lsb_mean, lsb_entropy, hs_corr, hist_sim, sf_mean, sf_var, edge_ratio]


def build_dataset(rng, n_img=N_IMG, rate=0.25):
    X, y = [], []
    for _ in range(n_img):
        img = synth_image(rng)
        is_stego = rng.uniform() < 0.5
        if is_stego:
            img = lsb_embed(img, rng, rate)
            y.append(1)
        else:
            y.append(0)
        X.append(extract_features(img))
    return np.array(X), np.array(y)


def run_seed(seed, rate=0.25):
    rng = np.random.default_rng(seed)
    X, y = build_dataset(rng, rate=rate)
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.3, random_state=seed, stratify=y)
    rf = RandomForestClassifier(n_estimators=150, max_depth=10, random_state=seed,
                                class_weight="balanced", n_jobs=-1).fit(Xtr, ytr)
    lr = LogisticRegression(max_iter=1000, random_state=seed).fit(Xtr, ytr)

    def scores(m, Xt, yt):
        p = m.predict_proba(Xt)[:, 1]
        pred = (p >= 0.5).astype(int)
        return {"Accuracy": accuracy_score(yt, pred), "Precision": precision_score(yt, pred, zero_division=0),
                "Recall": recall_score(yt, pred, zero_division=0), "F1": f1_score(yt, pred, zero_division=0),
                "ROC-AUC": roc_auc_score(yt, p)}

    res = {"full": scores(rf, Xte, yte), "lr_baseline": scores(lr, Xte, yte)}
    rf1 = RandomForestClassifier(n_estimators=150, max_depth=10, random_state=seed,
                                 class_weight="balanced", n_jobs=-1).fit(Xtr[:, [0]], ytr)
    res["chi2_only"] = scores(rf1, Xte[:, [0]], yte)
    rf7 = RandomForestClassifier(n_estimators=150, max_depth=10, random_state=seed,
                                 class_weight="balanced", n_jobs=-1).fit(np.delete(Xtr, 0, axis=1), ytr)
    res["no_chi2"] = scores(rf7, np.delete(Xte, 0, axis=1), yte)
    res["chi2_importance"] = float(rf.feature_importances_[0])
    return res


def agg(rs):
    out = {}
    for k in rs[0]:
        if isinstance(rs[0][k], dict):
            out[k] = {m: {"mean": float(np.mean([r[k][m] for r in rs])),
                          "std": float(np.std([r[k][m] for r in rs]))} for m in rs[0][k]}
        else:
            out[k] = float(np.mean([r[k] for r in rs]))
    return out


if __name__ == "__main__":
    t0 = time.time()
    rs = [run_seed(s, rate=0.25) for s in SEEDS]
    aggregate = agg(rs)
    robust = {}
    for rate in [0.10, 0.50]:
        rng = np.random.default_rng(42)
        X, y = build_dataset(rng, rate=rate)
        Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.3, random_state=42, stratify=y)
        rf = RandomForestClassifier(n_estimators=150, max_depth=10, random_state=42,
                                    class_weight="balanced", n_jobs=-1).fit(Xtr, ytr)
        p = rf.predict_proba(Xte)[:, 1]
        pred = (p >= 0.5).astype(int)
        robust[str(int(rate * 100)) + "pct"] = {
            "Accuracy": accuracy_score(yte, pred), "F1": f1_score(yte, pred, zero_division=0),
            "ROC-AUC": roc_auc_score(yte, p)}
    final = {"seeds": SEEDS, "per_seed": rs, "aggregate": aggregate,
             "embed_rates": EMBED_RATES, "n_images": N_IMG,
             "image_size": [H, W], "features": FEATURES,
             "robustness": robust, "runtime_sec": round(time.time() - t0, 1)}
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(final, f, ensure_ascii=False, indent=1)
    print("DONE runtime=%.1fs full_f1=%.4f lr_f1=%.4f" % (
        final["runtime_sec"], final["aggregate"]["full"]["F1"]["mean"],
        final["aggregate"]["lr_baseline"]["F1"]["mean"]))
'''


def _fallback_script(topic):
    """按题目匹配内置兜底实验：隐写/图像 → LSB 隐写分析；基准/泄漏/再评估类 → 泄漏对照；其余 → 双层信任 IDS。

    ⚠️ 这些兜底脚本都是**仿真**方案。选了真实数据集时不可用它们兜底，
    否则会产出与题目/数据完全无关的论文——那种情况走 `_dataset_fallback_script`。
    """
    t = topic or ""
    if re.search(r"隐写|steganography|steganalysis|steg|LSB|image|图像|图片|载体|嵌入", t, re.I):
        return _FALLBACK_STEG
    if re.search(r"泄漏|泄露|leak|基准|benchmark|再评估|再评价|评测|评估协议|复现", t, re.I):
        return _FALLBACK_LEAK
    return _FALLBACK_HEAD


# —— 数据集驱动的兜底实验脚本：直接读真实数据，不生成仿真 ——
_DATASET_FALLBACK = r'''# -*- coding: utf-8 -*-
"""兜底实验脚本（数据集驱动）：在已注册的真实数据集上跑通用分类基线 +
标识符泄漏消融。不生成任何仿真数据，直接读取 POXIAO_DATASETS 指向的真实文件。

产出 results.json，结构对齐系统契约：
{seeds, per_seed, aggregate:{<metric>:{mean,std}}, dataset, n_total, n_features, runtime_sec}
"""
import json, os, sys, time
import warnings
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.preprocessing import LabelEncoder

warnings.filterwarnings("ignore")   # 收敛类警告不影响结果，避免污染 stderr 干扰上层判错
os.environ.setdefault("PYTHONWARNINGS", "ignore")

OUT = sys.argv[1] if len(sys.argv) > 1 else "results.json"
SEEDS = [42, 7, 2026]
ID_LIKE = ("flowid", "id", "index", "idx", "seq", "no", "num", "record")
t0 = time.time()

meta = json.loads(os.environ.get("POXIAO_DATASETS") or "[]")
if not meta:
    raise SystemExit("未提供数据集（POXIAO_DATASETS 为空）")
d = meta[0]
path = d["path"]
df = pd.read_csv(path)
n_total = int(len(df))

# —— 标签列：优先用探测结果，其次按常见命名推断 ——
lab = (d.get("label") or "").strip()
cols = list(df.columns)
if lab not in cols:
    low = {str(c).strip().lower(): c for c in cols}
    for cand in ("label", "labels", "class", "category", "target", "attack_type",
                 "attacktype", "attack_cat", "type", "类别", "标签"):
        if cand in low:
            lab = low[cand]; break
    else:
        for k, c in low.items():
            if any(x in k for x in ("label", "class", "target", "attack", "类别", "标签")):
                lab = c; break
if lab not in cols:
    raise SystemExit("无法识别标签列，数据列：%s" % cols[:40])

y_raw = df[lab]
le = LabelEncoder()
y = le.fit_transform(y_raw.astype(str))
n_classes = int(len(le.classes_))

# —— 特征：数值列 + 低基数类别列（编码），剔除恒定列 ——
drop_cols = [lab]
X = pd.DataFrame(index=df.index)
obj_cols = []
for c in cols:
    if c == lab:
        continue
    s = df[c]
    if s.nunique(dropna=True) <= 1:
        drop_cols.append(c); continue
    if pd.api.types.is_numeric_dtype(s):
        X[c] = pd.to_numeric(s, errors="coerce")
    else:
        if s.nunique(dropna=True) <= 50:
            obj_cols.append(c)
        else:
            drop_cols.append(c)   # 高基数（地址类）不直接进模型
X = X.fillna(X.median(numeric_only=True))
for c in obj_cols:
    X[c + "_enc"] = LabelEncoder().fit_transform(df[c].astype(str))

# 标识符型列（泄漏嫌疑）：名字像 ID 且近乎唯一
leak_cols = []
for c in list(X.columns):
    if any(k in str(c).strip().lower() for k in ID_LIKE):
        leak_cols.append(c)

feat_all = list(X.columns)
feat_clean = [c for c in feat_all if c not in leak_cols]
if not feat_clean:
    feat_clean = feat_all
    leak_cols = []


def evaluate(feats, seed, model_kind):
    Xs = X[feats].to_numpy(dtype=float)
    Xtr, Xte, ytr, yte = train_test_split(Xs, y, test_size=0.2, random_state=seed, stratify=y)
    if model_kind == "rf":
        m = RandomForestClassifier(n_estimators=200, random_state=seed, n_jobs=-1)
    else:
        # 注意：sklearn ≥1.7 已移除 multi_class 参数（多分类默认即为 multinomial），
        # 传了会直接 TypeError。此处不传，保持跨版本兼容。
        m = LogisticRegression(max_iter=5000, random_state=seed)
    m.fit(Xtr, ytr)
    p = m.predict(Xte)
    return {
        "accuracy": float(accuracy_score(yte, p)),
        "macro_f1": float(f1_score(yte, p, average="macro")),
        "precision": float(precision_score(yte, p, average="macro", zero_division=0)),
        "recall": float(recall_score(yte, p, average="macro", zero_division=0)),
    }


per_seed, seeds_used = [], []
acc = {"rf_all": [], "lr_all": [], "rf_clean": []}
for sd in SEEDS:
    seeds_used.append(sd)
    a = evaluate(feat_all, sd, "rf")
    b = evaluate(feat_all, sd, "lr")
    c = evaluate(feat_clean, sd, "rf")
    per_seed.append({
        "seed": sd,
        "rf_all_columns": a, "lr_all_columns": b, "rf_without_identifier_columns": c,
        "leakage_gap_accuracy": a["accuracy"] - c["accuracy"],
        "leakage_gap_macro_f1": a["macro_f1"] - c["macro_f1"],
    })
    acc["rf_all"].append(a["accuracy"])
    acc["lr_all"].append(b["accuracy"])
    acc["rf_clean"].append(c["accuracy"])


def ms(v):
    v = np.asarray(v, dtype=float)
    return {"mean": float(v.mean()), "std": float(v.std(ddof=1)) if v.size > 1 else 0.0}


aggregate = {"rf_all_columns_accuracy": ms(acc["rf_all"]),
             "lr_all_columns_accuracy": ms(acc["lr_all"]),
             "rf_without_identifier_accuracy": ms(acc["rf_clean"]),
             "rf_all_columns_macro_f1": ms([p["rf_all_columns"]["macro_f1"] for p in per_seed]),
             "rf_without_identifier_macro_f1": ms(
                 [p["rf_without_identifier_columns"]["macro_f1"] for p in per_seed])}
aggregate["leakage_gap_accuracy"] = ms([p["leakage_gap_accuracy"] for p in per_seed])

final = {"seeds": seeds_used, "per_seed": per_seed, "aggregate": aggregate,
         "dataset": {"name": d.get("name"), "path": path, "rows": n_total,
                     "n_features_all": len(feat_all), "n_features_clean": len(feat_clean),
                     "identifier_columns_removed": leak_cols,
                     "dropped_columns": drop_cols, "label_column": lab,
                     "classes": [str(x) for x in le.classes_], "n_classes": n_classes},
         "runtime_sec": round(time.time() - t0, 1)}
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(final, f, ensure_ascii=False, indent=1)
print("DONE rows=%d feats=%d->%d leak_gap_acc=%.4f runtime=%.1fs" % (
    n_total, len(feat_all), len(feat_clean),
    aggregate["leakage_gap_accuracy"]["mean"], final["runtime_sec"]))
'''


def _run_exp_script(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "脚本生成需要 AI。"}
    _td = out_tid(opts)
    plan = cache.get("exp_plan") or {}
    topic = cache.get("refined_topic") or cache.get("topic") or ""
    results_path = os.path.join(out_dir(_td), "results.json")
    body = ("题目：%s\n实验方案：%s\nresults.json 请写到：%s\n"
            % (topic, json.dumps(plan, ensure_ascii=False)[:1800], results_path))
    ds_ids = _selected_datasets(opts, cache)
    ds_brief = ds.brief_for_prompt(ds_ids)
    if ds_brief:
        # 把骨架里的占位标签列换成真实列名（不给模型猜的机会）
        _lab = ""
        for _x in ds_ids:
            _it = ds.resolve(_x)
            if _it:
                _lab = ds.guess_label_column(_it.get("columns") or [])
                if _lab:
                    break
        body += (_SCRIPT_DS_HINT % ds_brief).replace("<推测标签列>", _lab or "label")
        cache["use_real_data"] = True
    source = None
    try:
        raw = _ai(body, system=_SCRIPT_SYS, max_tokens=4000, temperature=0.2, skill="no-placeholder-plan")
        code = raw.strip()
        if code.startswith("```"):
            code = re.sub(r"^```[a-z]*\n?", "", code).rstrip("`").strip()
        source = code
    except Exception as e:
        cache["script_source"] = "fallback"
        return {"status": "blocked", "needs": "ai", "error": "AI 生成脚本失败（%s），可重试" % str(e)[:120]}
    # 语法检查
    sp = _write_out("exp_uav_ids.py", source, _td)
    chk = subprocess.run([_VENV_PY, "-m", "py_compile", sp], capture_output=True, text=True, timeout=60)
    if chk.returncode != 0:
        # 一次修复机会：把报错喂回 AI
        try:
            fix = _ai("以下脚本有语法错误，请修复后只输出完整代码：\n错误：%s\n脚本：%s"
                      % (chk.stderr[:600], source[:7000]), system=_SCRIPT_SYS, max_tokens=4000,
                      skill="root-cause-first")
            code = re.sub(r"^```[a-z]*\n?", "", fix.strip()).rstrip("`").strip()
            sp = _write_out("exp_uav_ids.py", code, _td)
            chk = subprocess.run([_VENV_PY, "-m", "py_compile", sp], capture_output=True, text=True, timeout=60)
            if chk.returncode == 0:
                source = code
        except Exception:
            pass
        if chk.returncode != 0:
            _write_out("exp_uav_ids.py", _fallback_script(topic), _td)
            cache["script_source"] = "fallback"
            return {"status": "ok", "note": "AI 脚本未通过语法检查，已回退内置实验脚本（结果同样真实）",
                    "detail": chk.stderr[:300]}
    cache["script_source"] = "ai"
    return {"status": "ok", "note": "实验脚本已生成并通过语法检查",
            "detail": "脚本行数：%d" % source.count("\n")}


# ================================================================ ④ 本地训练
def _run_exp_run(by, opts, cache):
    _td = out_tid(opts)
    _od = out_dir(_td)
    results_path = os.path.join(_od, "results.json")
    sp = os.path.join(_od, "exp_uav_ids.py")
    ds_ids = _selected_datasets(opts, cache)
    real = bool(ds_ids)
    cache["use_real_data"] = real
    # 注入真实数据集：路径走环境变量（脚本不写死路径），并把数据集所在目录加入 PYTHONPATH
    denv = ds.env_for(ds_ids) if real else dict(os.environ)

    def _run(script_path):
        return subprocess.run([_VENV_PY, script_path, results_path],
                              capture_output=True, text=True, timeout=900, cwd=_od, env=denv)

    # 有真实数据集 → 兜底用「数据集驱动脚本」（仍是真实验），绝不用仿真兜底脚本
    fb = _DATASET_FALLBACK if real else _fallback_script(
        cache.get("refined_topic") or cache.get("topic"))
    if cache.get("script_source") != "ai" or not os.path.isfile(sp):
        if not real:
            _write_out("exp_uav_ids.py", fb, _td)
            cache["script_source"] = "fallback"
        else:
            _write_out("exp_uav_ids.py", fb, _td)
            cache["script_source"] = "fallback_dataset"
    t0 = time.time()
    try:
        r = _run(sp)
    except subprocess.TimeoutExpired:
        return {"status": "fail", "error": "实验超时（>15min），已中止"}
    out = (r.stdout or "")[-800:]
    # 失败 → 最多两轮自修复（把报错回喂 AI）；仍失败 → 走兜底（真实数据集走数据集驱动脚本）
    if r.returncode != 0:
        repaired = False
        if cache.get("script_source") == "ai" and model.status()["ok"]:
            cur = src_now = open(sp, encoding="utf-8").read()
            for _try in range(2):
                try:
                    fix = _ai("脚本运行报错，请修复后只输出完整代码。\n"
                              "注意：完整定义每一个被调用的方法（类里别漏 predict/fit）；"
                              "补全所有 import（含 time/warnings）；"
                              "不要把文件路径当目录再拼接；"
                              "环境为 sklearn 1.9 / pandas 3 / numpy 2，"
                              "已移除的过时参数不得使用（如 LogisticRegression 的 multi_class、"
                              "solver='liblinear' 配合多分类等），也不要依赖已删除的 API。\n"
                              "报错：\n%s\n当前脚本：\n%s"
                              % ((r.stderr or "")[:900], cur[:7000]),
                              system=_SCRIPT_SYS, max_tokens=4000, skill="root-cause-first")
                    code = re.sub(r"^```[a-z]*\n?", "", fix.strip()).rstrip("`").strip()
                    sp_try = _write_out("exp_uav_ids.py", code, _td)
                    r = _run(sp_try)
                    cur = code
                    if r.returncode == 0:
                        repaired = True
                        break
                except Exception:
                    break
        if not repaired:
            _write_out("exp_uav_ids.py", fb, _td)
            cache["script_source"] = "fallback_dataset" if real else "fallback"
            r = _run(sp)
            out = (r.stdout or "")[-800:]
        else:
            out = (r.stdout or "")[-800:]
    if not os.path.isfile(results_path):
        return {"status": "fail",
                "error": "实验未产生 results.json：%s" % (r.stderr or "")[-300:]}
    with open(results_path, "r", encoding="utf-8") as f:
        res = json.load(f)
    # 校验：结果含 N/A 或全为空 → 视为失败，切兜底脚本重跑
    if _results_invalid(res):
        _write_out("exp_uav_ids.py", fb, _td)
        cache["script_source"] = "fallback_dataset" if real else "fallback"
        r = _run(sp)
        if not os.path.isfile(results_path):
            return {"status": "fail", "error": "兜底脚本也未产出结果：%s" % (r.stderr or "")[-200:]}
        with open(results_path, "r", encoding="utf-8") as f:
            res = json.load(f)
        if _results_invalid(res):
            return {"status": "fail", "error": "兜底脚本结果仍无效（N/A）"}
    cache["results"] = res
    _src_note = ("AI 生成" if cache.get("script_source") == "ai" else "内置兜底")
    if cache.get("script_source") == "fallback_dataset":
        _src_note = "内置数据集驱动脚本"
    if real:
        _src_note += " · 真实数据集 " + ",".join(ds_ids)
    return {"status": "ok", "note": "训练完成（%.0fs，%d 种子；脚本：%s）"
            % (time.time() - t0, len(res.get("seeds") or ["?"]), _src_note),
            "detail": out}


def _results_invalid(res):
    """结果含 N/A 或全为空 → 无效。"""
    def _bad(v):
        if isinstance(v, str):
            return "N/A" in v or not v.strip()
        if isinstance(v, dict):
            return all(_bad(x) for x in v.values()) if v else True
        return not isinstance(v, (int, float))
    return (not res) or all(_bad(v) for v in res.values())


# ================================================================ ⑤ 结果分析
def _run_exp_analyze(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "结果分析需要 AI。"}
    res = cache.get("results")
    if not res:
        return {"status": "fail", "error": "没有实验结果可分析"}
    plan = cache.get("exp_plan") or {}
    comps = "、".join(str(v) for v in (plan.get("model") or {}).values() if str(v).strip()) or "各组件"
    baselines = "、".join(str(x) for x in (plan.get("baselines") or [])) or "各基线"
    ablations = "、".join(str(x) for x in (plan.get("ablations") or [])) or "各消融"
    # 注意：下面这段约束文本会走 `%` 格式化，**正文里绝不能出现裸 `%` 字符**
    #（踩坑实测：写「ρ=1%」直接抛 TypeError: not enough arguments for format string）。
    # 需要写百分比时用「百分之X」或 `rho=X`。
    _DISC = (
        "\n\n【数字归属纪律 —— 必须遵守】"
        "\n· 数字溯源门禁只能验证「这个数值在 results.json 里存在」，"
        "查不出它被安到了错误的对象上。实测事故：模型把 A4 注入在 rho=1 时的 "
        "auroc_drop=0.0114 写成了「CORAL 使 ROC-AUC 提高 0.0114」，"
        "而 CORAL 实测是**下降** 0.0820 —— 数字是真的，归属是错的。"
        "\n· 因此：每个结论必须先在 aggregate 里找到**该指标自己的键**，"
        "再照抄其数值与其符号方向；不得拿另一个分组的数值来支持本组结论。"
        "\n· 遇到效果**下降**的对照，必须如实写「下降 / 加剧 / 未能缓解」，"
        "不得为了叙述好看写成「提高 / 有效缓解」。负面结果本身往往就是论文的贡献。")
    body = (("题目：%s\n\n实验方案：%s\n\n真实实验结果（results.json）：\n%s\n\n"
             "请写 400-600 字结果分析：1) 主结果与基线（%s）/消融（%s）对比，说明 %s 各自的贡献；"
             "2) 若结果包含协议对照（如泄漏 vs 修正）或特殊机制指标，用数字说明其意义；"
             "3) 局限（仿真数据、单机规模等，只列方案与数据确有的局限）。"
             "只依据给定数字，不得编造。")
            % (cache.get("refined_topic") or "", json.dumps(plan, ensure_ascii=False)[:1200],
               json.dumps(res.get("aggregate") or res, ensure_ascii=False)[:2500],
               baselines, ablations, comps)) + _DISC
    reply = _ai(body, system="你是论文实验分析撰写者，只依据真实数据，输出 Markdown。"
                             "严禁把某一分组的数值安到另一分组上；效果下降必须如实写成下降。",
                skill="evidence-first", max_tokens=1500)
    cache["analysis_md"] = reply
    return {"status": "ok", "note": "结果分析完成（%d 字）" % len(reply), "detail": reply[:600]}


# ================================================================ ⑤b 图表与参考文献
def _run_assets(by, opts, cache):
    """从真实结果出图（matplotlib/300dpi）+ 从文献库取真实参考文献，供论文引用与终稿版式使用。"""
    res = cache.get("results")
    no_exp = bool(opts.get("no_exp")) or (not _needs_experiment(
        cache.get("refined_topic") or cache.get("topic") or "", cache.get("key_claims") or []))
    figs, fig_err, ref_err = [], "", ""
    # 版式语言：en → Springer LNCS（图/参考文献都随之切到英文口径）
    # template 显式优先（ieee → IEEE 著录；lncs → Springer；其余 GB/T 7714）
    _lang = (opts.get("lang") or cache.get("lang") or "zh").strip().lower()
    _tpl = (opts.get("template") or cache.get("template") or "").strip().lower()
    if _tpl not in papertpl.TPL:
        _tpl = "lncs" if _lang == "en" else "zh"
    _ref_style = {"ieee": "ieee", "lncs": "springer", "elsevier": "elsevier"}.get(_tpl, "gb")
    if res:
        try:
            figs = papertpl.figures(res, os.path.join(out_dir(out_tid(opts)), "figures"),
                                    lang=_lang)
        except Exception as e:
            # 异常可能不带消息（str(e) 为空），此时补上类型名，
            # 避免出现「出图失败：」这种没有任何信息的提示
            _m = str(e).strip()
            fig_err = ("%s：%s" % (type(e).__name__, _m)) if _m else type(e).__name__
            cache["fig_error"] = fig_err[:200]
    rl = []
    try:
        rl = papertpl.refs(by, limit=20, style=_ref_style)
    except Exception as e:
        _m = str(e).strip()
        ref_err = ("%s：%s" % (type(e).__name__, _m)) if _m else type(e).__name__
        cache["ref_error"] = ref_err[:200]
    cache["figures"] = figs
    cache["refs"] = rl
    if not figs and not rl:
        why = []
        if not res:
            why.append("无实验结果（results 为空）")
        if fig_err:
            why.append("出图异常 " + fig_err)
        if ref_err:
            why.append("取文献异常 " + ref_err)
        return {"status": "warn",
                "note": "未能生成图或参考文献（%s）" % ("；".join(why)
                        or "出图依赖 matplotlib；参考文献依赖文献库/调研记录")}
    note = "已生成 %d 张结果图（300dpi，由 results.json 驱动脚本渲染）与 %d 条可引用文献（来自文献库/调研记录）" % (len(figs), len(rl))
    if not figs:
        if no_exp:
            note = "本文无需实验，跳过出图；已取 %d 条可引用文献" % len(rl)
        elif not res:
            note = "无实验结果（results 为空），本次未出图；已取 %d 条可引用文献" % len(rl)
        else:
            note = "出图失败（%s）；已取 %d 条可引用文献" % (fig_err or "原因未知", len(rl))
    if not rl:
        note += "；文献库与调研记录为空，参考文献将只保留文中已列条目"
    # 该出图却出图失败 → 报 warn（正文会缺图），让用户看见并可「断点续跑」重试出图
    _st = "warn" if (not figs and res and not no_exp) else "ok"
    return {"status": _st, "note": note,
            "detail": "\n".join(["- " + f["caption"] for f in figs] +
                                (["参考条目："] + rl[:6] if rl else []))}


# ================================================================ ⑥ 论文生成
def _paper_sections(topic, plan):
    """论文章节提示随题目与实验方案自适应（不预设技术路线）。"""
    comps = "、".join(str(v) for v in (plan.get("model") or {}).values() if str(v).strip()) \
        or "题目所提方法的各组件"
    return [
        ("title_abstract", "论文题目（用给定题目）、300 字中文摘要、4–6 个关键词、英文题目与 Abstract。"
                           "摘要必须点出：问题、方法、主实验结论（用真实数字）。"),
        ("intro", "引言（1. 背景与动机：围绕题目的应用场景与核心问题；"
                  "2. 现有不足（与问询 key_claims 对齐）；3. 本文贡献 3–4 条；4. 组织结构）。"),
        ("related", "相关工作（围绕题目涉及的 3 条技术主线归纳，指出各自局限并引出本文动机。"
                    "**必须使用我给出的「可引用文献」清单，用 [编号] 引用；不得编造清单之外的文献，也不要写占位符**）。"),
        ("method", "方法（系统总览；按方案逐个形式化组件：%s；组件间的连接关系与整体流程；"
                   "复杂度或开销分析。公式用 LaTeX 记号，与实验脚本实现严格一致，不得引入脚本中不存在的机制）。" % comps),
        ("experiments", "实验（设置：数据生成参数、种子、指标定义与评估协议——协议描述必须与实验脚本一致；"
                        "主表：方案中全部模型/基线/消融的指标均值±std——**只允许用我提供的真实数字**；"
                        "**必须按编号引用可用插图（如「如图1所示」）并在引用处单独一行写 ![](图片文件名)**；"
                        "结果讨论要回应题目主张）。"),
        ("conclusion", "结论与未来工作（总结贡献、局限：仿真数据/单机规模/方法边界，"
                       "未来：真实数据集、更大规模、部署验证）。"),
    ]


def _run_paper_gen(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "论文生成需要 AI。"}
    topic = cache.get("refined_topic") or cache.get("topic") or ""
    qa = cache.get("socratic_qa") or []
    res = cache.get("results") or {}
    analysis = cache.get("analysis_md") or ""
    if not (topic and res):
        return {"status": "fail", "error": "缺少题目或实验结果，无法写论文"}
    # —— 结果有效性守门（evidence-first，v1.14.1）——
    # 实测教训：曾出现真实 accuracy≈0.49（等于随机猜测），而论文正文报告 0.92 的对比表——
    # 根因是模型在缺少可用分组数据时**编造**了结果表。退化结果必须在此拦下，
    # 否则「证据先于断言」红线形同虚设。
    _deg = builtin.check_degenerate(res)
    cache["degenerate"] = _deg
    if not _deg["ok"]:
        return {"status": "blocked",
                "error": "实验结果无区分力，已暂停写作：%s。"
                         "继续生成论文只能靠编造数字（此前实测正是这么产生 0.92 的假结果表）。"
                         "请修改实验方案（exp_plan）后重跑 exp_script → exp_run，再回到本环节。" % _deg["note"]}
    parts, ok_n = [], 0
    plan = cache.get("exp_plan") or {}
    figs = cache.get("figures") or []
    rl = cache.get("refs") or []
    fig_txt = "\n".join("- %s（图片文件名 %s）" % (f["caption"], os.path.basename(f["path"]))
                        for f in figs) or "（无）"
    ref_txt = "\n".join(rl) or "（无可用文献，参考文献节可留待作者补充）"
    ctx = (("题目：%s\n\n问询结论：\n%s\n\n实验方案：%s\n\n真实实验结果（唯一允许引用的数字来源）：\n%s\n\n"
               "结果分析（可复用其表述）：\n%s\n\n个人画像：\n%s\n\n"
               "可用插图（正文必须按编号引用，如「如图1所示」，并在引用处插入一行 ![](图片文件名)）：\n%s\n\n"
               "可引用文献（用 [编号] 引用，**不得编造清单之外的参考文献**；参考文献节只列这些条目）：\n%s")
              % (topic,
                 "\n".join("Q:%s A:%s" % (x["q"][:60], x["a"][:100]) for x in qa[:6]),
                 json.dumps(plan, ensure_ascii=False)[:1200],
                 json.dumps(res, ensure_ascii=False)[:2600],
                 analysis[:1500], _profile_md() or "（无）", fig_txt, ref_txt)
              ) + ("\n\n【写作纪律 —— 必须遵守】"
                   "\n1. **数字归属**：数字溯源门禁只验证数值存在，查不出归属错误。"
                   "每个数字必须来自 aggregate 中**对应指标自己的键**；"
                   "尤其对照方法的结论必须核对符号方向——效果下降要写「下降/未能缓解」，"
                   "不得写成「提高/有效缓解」。负面结果往往是本文的主要贡献。"
                   "\n2. **语言一致**：正文语言为 %s，**不得在句中混入另一种语言**"
                   "（实测事故：英文段落里出现「舆情 cognitive task」）。"
                   "专业术语首次出现时用「目标语言(English)」形式，之后统一用目标语言。"
                   "\n3. 不得出现「代码栅栏」「版式标记」等过程痕迹。"
                   % ("英文 (academic English)"
                      if str(opts.get("lang") or "zh").strip().lower() == "en"
                      else "中文（学术中文）"))
    for key, ask in _paper_sections(topic, plan):
        lang = (opts.get("lang") or "zh").strip().lower()
        en = lang == "en"
        inst = ("学术英文" if en else "学术中文")
        sysp = ("You are a computer-science paper writer (academic English)." if en
                else "你是计算机领域论文写手（中文）。")
        head = "## " + (_sec_name_en(key) if en else _sec_name(key))
        try:
            reply = _ai("%s\n\n请撰写论文章节：%s\n要求：%s、具体、与实验实现一致、"
                        "不编造数据与文献（引用只用上面给出的可引用清单，用 [编号] 标注；"
                        "清单里没有的文献一律不许出现）。"
                        "【纪律】(a) 每个数字只能取自 aggregate 中对应指标自己的键，"
                        "不得把某分组的数值安到另一分组上；对照效果的下降必须如实写成下降，"
                        "禁止写成「提高/有效缓解」；(b) 正文语言为%s，句中不得混入另一语言；"
                        "(c) 不输出代码栅栏与版式标记。输出 Markdown。"
                        % (ctx, ask, inst,
                           "英文" if en else "中文"),
                        system=sysp,
                        # v1.15.1：鸭博士（方法论总纲）置首——2026-10-07 两篇 IEEE Access 稿
                        # 暴露的摘要/结论互斥、凑数引用、方法定义编造，都不是格式问题而是方法论缺失。
                        skill=["yaboshi", "ml-paper-writing", "evidence-first", "refs-traceable",
                               "discipline-routing"],
                        max_tokens=3000)
            parts.append("%s\n\n%s" % (head, reply))
            ok_n += 1
            cache["paper_" + key] = reply
        except Exception as e:
            parts.append("%s\n\n（本节生成失败：%s——可重跑 paper_gen 补齐）" % (head, e))
    if not ok_n:
        return {"status": "fail", "error": "论文各节均生成失败"}
    md = "# %s\n\n%s" % (topic, "\n\n".join(parts))
    lang = (opts.get("lang") or "zh").strip().lower()
    # —— 期刊版式要求英文摘要与关键词：中文模式缺则补翻译；英文模式不补（正文即英文）——
    if lang != "en" and not re.search(r"^#{1,3}\s*Abstract", md, re.I | re.M) and model.status()["ok"]:
        try:
            src = re.search(r"##\s*摘要\s*\n+(.{80,1400})", md, re.S)
            if src:
                en = _ai("请把下面的中文摘要与关键词译成学术英文，只输出两行：\n"
                         "Abstract: <180-250 词的英文摘要>\n"
                         "Index Terms: <5-7 个英文关键词，逗号分隔>\n\n" + src.group(1)[:1400],
                         system="你是学术英文翻译，只输出要求的两行，不要解释。",
                         max_tokens=900, temperature=0.2, skill="evidence-first")
                m2 = re.search(r"Abstract\s*[:：]\s*(.+?)(?:\n|$)", en, re.S)
                m3 = re.search(r"Index\s*Terms\s*[:：]\s*(.+?)(?:\n|$)", en, re.S)
                if m2:
                    md += "\n\n## Abstract\n\n" + m2.group(1).strip()
                if m3:
                    md += "\n\n## Index Terms\n\n" + m3.group(1).strip()
                parts.append("（已自动补英文摘要）")
        except Exception as e:
            cache["en_abs_error"] = str(e)[:150]
    cache["paper_md"] = md
    p = _write_out("paper_draft.md", md, out_tid(opts))
    # 内置门禁：初稿即检查（占位/污染/数字溯源），问题在报告里显式暴露
    gate = builtin.gate_report(md, res)
    cache["gate_report"] = gate
    flags = []
    if not gate["hygiene"]["ok"]:
        flags.append("正文污染：" + gate["hygiene"]["note"])
    if not gate["numbers"]["ok"]:
        flags.append("数字溯源：" + gate["numbers"]["note"])
    return {"status": "ok", "note": "初稿完成：%d/%d 节，%d 字 → %s%s"
            % (ok_n, len(_paper_sections(topic, plan)), len(md), os.path.basename(p),
               ("｜" + "；".join(flags)) if flags else ""),
            "detail": md[:600], "gate": gate}


def _sec_name(key):
    return {"title_abstract": "摘要", "intro": "1 引言", "related": "2 相关工作",
            "method": "3 方法", "experiments": "4 实验", "conclusion": "5 结论"}.get(key, key)


def _sec_name_en(key):
    return {"title_abstract": "Abstract", "intro": "1 Introduction", "related": "2 Related Work",
            "method": "3 Method", "experiments": "4 Experiments", "conclusion": "5 Conclusion"}.get(key, key)


# ================================================================ ⑦ 盲审 / ⑧ 修改
_REVIEWERS = [
    ("R1 方法论审稿人", "你严格审查：方法形式化是否自洽、各组件定义是否清晰、复杂度/开销分析是否成立、"
                        "claims 是否被实验支撑。"),
    ("R2 应用领域审稿人", "你熟悉题目所属的应用领域：审查威胁模型/问题设定是否合理、数据与特征是否贴近真实场景、"
                          "部署与实时性/工程可行性讨论是否充分。"),
    ("R3 机器学习审稿人", "你审查：实验协议公平性（基线是否同一数据/划分、是否存在数据泄漏或划分不当）、"
                          "方差与种子、指标选取是否恰当、是否过度声称。"),
]


def _run_review(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "盲审需要 AI。"}
    md = cache.get("paper_md") or ""
    if not md:
        return {"status": "fail", "error": "没有论文可审"}
    cache["round"] = int(cache.get("round") or 0) + 1
    rnd = cache["round"]
    reviews = []
    deadline = time.time() + REVIEW_DEADLINE_SEC
    for name, persona in _REVIEWERS:
        if time.time() > deadline and reviews:
            reviews.append({"reviewer": name, "score": 5.0,
                            "text": "（阶段时限已到，本轮该审稿人意见缺席）"})
            continue
        try:
            reply = _ai("以下是待审论文全文：\n\n%s\n\n你是%s。%s\n"
                        "给出：总评分(1-10，6 为勉强可接收线)、优点1-2条、问题3-5条（按严重度排序，"
                        "具体到章节与可操作的修改动作）、以及「必须修改」清单。"
                        % (md[:14000], name, persona),
                        system="你是期刊/会议盲审专家，直接给评审意见，输出 Markdown。",
                        skill=["adversarial-review", "review-audit", "review-simulator",
                               "review-citation-check", "review-statistics"],
                        max_tokens=1500)
            m = re.search(r"(?:总评分|评分)[^\d]{0,6}(\d+(?:\.\d+)?)", reply)
            if not m:
                # v1.15.4：英文审稿格式（实测 "## Total Score: 7/10"）此前一律回落 5.0，
                # 导致均分永远不达标、review 循环跑满轮数——既拖慢流程又压低台账得分。
                m = re.search(r"(?:Total\s*Score|Overall\s*Score|Score)\s*[::]\s*(\d+(?:\.\d+)?)",
                              reply, re.I)
            if not m:
                m = re.search(r"(\d+(?:\.\d+)?)\s*/\s*10", reply)
            score = float(m.group(1)) if m else 5.0
            reviews.append({"reviewer": name, "score": score, "text": reply})
        except Exception as e:
            reviews.append({"reviewer": name, "score": 5.0, "text": "（评审失败：%s）" % str(e)[:120]})
    scores = [r["score"] for r in reviews]
    meta = {"round": rnd, "scores": scores,
            "avg": round(sum(scores) / len(scores), 2),
            "pass": sum(scores) / len(scores) >= REVIEW_PASS_SCORE}
    cache["reviews"] = reviews
    cache["meta_review"] = meta
    cache.setdefault("review_history", []).append(
        {"round": rnd, "meta": meta,
         "texts": [r["text"][:1200] for r in reviews]})
    rp = _write_out("review_round%d.md" % rnd,
                    "\n\n---\n\n".join("## %s（评分 %s）\n\n%s" % (r["reviewer"], r["score"], r["text"])
                                       for r in reviews), out_tid(opts))
    return {"status": "ok", "note": "第 %d 轮盲审：均分 %s（%s）→ %s"
            % (rnd, meta["avg"], "、".join(str(x) for x in scores), os.path.basename(rp)),
            "detail": "\n\n".join(r["text"][:300] for r in reviews)[:1200]}


def _split_sections(md):
    """按 ## / # 标题把论文切成 [ {title, body} ]，便于分节修订（整篇重生成会截断）。"""
    lines = md.splitlines()
    secs, cur_title, cur = [], "（导言）", []
    for ln in lines:
        if re.match(r"^#{1,2}\s", ln) and not ln.startswith("###"):
            if cur or cur_title != "（导言）":
                secs.append({"title": cur_title, "body": "\n".join(cur).strip()})
            cur_title, cur = ln, []
        else:
            cur.append(ln)
    if cur or cur_title:
        secs.append({"title": cur_title, "body": "\n".join(cur).strip()})
    return [s for s in secs if s["body"] or s["title"].startswith("#")]


def _run_revise(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "修改需要 AI。"}
    md = cache.get("paper_md") or ""
    reviews = cache.get("reviews") or []
    meta = cache.get("meta_review") or {}
    if not (md and reviews):
        return {"status": "fail", "error": "缺少论文或评审意见"}
    if meta.get("pass"):
        cache["revision_md"] = "（均分已达标，无需修改）"
        return {"status": "ok", "note": "第 %d 轮均分 %s 已达标（≥%.1f），进入终稿"
                % (meta.get("round", 1), meta["avg"], REVIEW_PASS_SCORE)}
    comments = "\n\n".join("【%s，评分 %s】\n%s" % (r["reviewer"], r["score"], r["text"][:2600])
                           for r in reviews)
    # —— 定向分节修订：只改审稿意见真正涉及的章节（全量逐节修订过慢且常超时）——
    secs = _split_sections(md)
    revised, notes = [], []
    ok_n = 0
    deadline = time.time() + REVISE_DEADLINE_SEC   # 墙钟护栏：到时保留剩余章节原文
    # 从意见中定位重点章节：含批评关键词的节 + 始终复查摘要/引言/结论
    hot_words = ("问题", "必须修改", "缺失", "不足", "建议", "错误", "不清楚", "缺陷", "质疑")
    hot_idx = set()
    for i, s in enumerate(secs):
        t = s["title"] + s["body"][:400]
        if any(w in comments for w in (s["title"].strip(" #").split()[0] if s["title"].strip(" #").split() else "")):
            hot_idx.add(i)
        if re.search(r"摘要|Abstract", s["title"]) or re.search(r"引言|Introduction", s["title"]) \
                or re.search(r"结论|Conclusion", s["title"]) or re.search(r"实验|Experiments", s["title"]) \
                or re.search(r"方法|Method", s["title"]) or re.search(r"相关工作|Related Work", s["title"]):
            hot_idx.add(i)
    for i, s in enumerate(secs):
        body = (s["title"] + "\n\n" + s["body"]).strip()
        if len(body) < 120 or i not in hot_idx or time.time() > deadline:
            # 非重点节 / 超时后 → 原样保留
            revised.append(body)
            if i in hot_idx and time.time() > deadline and len(body) >= 120:
                notes.append("⏱ %s（阶段时限已到，保留原文）" % s["title"])
            continue
        try:
            out = _ai("这是论文的一个章节：\n\n%s\n\n\n三位审稿人意见（仅落实与本节相关的）：\n%s\n\n"
                      "请仅输出**该章节修改后的完整 Markdown**（保持原有标题层级；"
                      "实验数字只能沿用原文真实数字；不得删减小节；文献占位符保留）。"
                      % (body[:6500], comments[:4000]),
                      system="你是论文修改专家。只输出章节正文，不要解释。", max_tokens=2200, temperature=0.3,
                      # v1.15.1：修订环节同样挂鸭博士——改稿最容易「只改措辞、不改事实冲突」，
                      # 鸭博士 §〇 强制修辞层与事实层分离，避免拿修辞掩盖尚未解决的矛盾。
                      skill=["yaboshi", "ml-paper-writing", "adversarial-review"])
            out = out.strip()
            # 防截断 + 防膨胀：改写结果明显变短（<60%）或明显注水（>150%）时保留原文，
            # 避免弱模型在修订时逐轮"重写扩充"，导致论文字数指数膨胀、盲审分数不升反降。
            if 0.6 * len(body) <= len(out) <= 1.5 * len(body):
                revised.append(out)
                notes.append("✓ %s" % s["title"])
                ok_n += 1
            else:
                revised.append(body)
                notes.append("⚠ %s（改写过短或过度膨胀，保留原文）" % s["title"])
        except Exception as e:
            revised.append(body)
            notes.append("⚠ %s（修订失败保留原文：%s）" % (s["title"], str(e)[:80]))
    new_md = "\n\n".join(revised)
    # 确保首行是题目
    if not new_md.startswith("# "):
        new_md = "# %s\n\n%s" % (cache.get("refined_topic") or "", new_md)
    cache["revision_md"] = "分节修订 %d/%d 节成功：\n%s" % (ok_n, len(secs), "\n".join(notes))
    cache["paper_md"] = new_md
    _write_out("paper_round%d.md" % (meta.get("round", 1)), new_md, out_tid(opts))
    return {"status": "ok", "note": "第 %d 轮修改完成（%d 字，%d/%d 节修订），将再次送审"
            % (meta.get("round", 1), len(new_md), ok_n, len(secs)),
            "detail": cache["revision_md"][:500]}


# ================================================================ ⑨ 终稿
_DOCX_BUILDER = r'''# -*- coding: utf-8 -*-
"""Markdown → DOCX 段落级转换（在 venv 内运行，保证 python-docx 可用）。"""
import re
import sys

from docx import Document
from docx.shared import Pt

md_path, docx_path = sys.argv[1], sys.argv[2]
md = open(md_path, encoding="utf-8").read()
doc = Document()
doc.styles["Normal"].font.name = "宋体"
doc.styles["Normal"].font.size = Pt(12)
for line in md.splitlines():
    line = line.rstrip()
    if not line:
        continue
    if line.startswith("# "):
        doc.add_heading(line[2:], level=0)
    elif line.startswith("## "):
        doc.add_heading(line[3:], level=1)
    elif line.startswith("### "):
        doc.add_heading(line[4:], level=2)
    elif line.startswith("> "):
        para = doc.add_paragraph(line[2:])
        para.paragraph_format.left_indent = Pt(24)
    elif re.match(r"^[-*]\s", line):
        doc.add_paragraph(re.sub(r"^[-*]\s", "", line), style="List Bullet")
    else:
        doc.add_paragraph(re.sub(r"\*\*(.+?)\*\*", r"\1", line))
doc.save(docx_path)
print("DOCX_OK")
'''


def _md_to_docx(md, docx_path, tid=None):
    """优先进程内转换；python-docx 不可用时用 venv 子进程兜底。"""
    try:
        from docx import Document  # noqa: F401
        builder = None
    except Exception:
        builder = os.path.join(_HERE, "_docx_build.py")
        with open(builder, "w", encoding="utf-8") as f:
            f.write(_DOCX_BUILDER)
    if builder:
        md_tmp = os.path.join(out_dir(tid), "_docx_src.md")
        with open(md_tmp, "w", encoding="utf-8") as f:
            f.write(md)
        r = subprocess.run([_VENV_PY, builder, md_tmp, docx_path],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0 or "DOCX_OK" not in (r.stdout or ""):
            raise RuntimeError("venv docx 转换失败：%s" % (r.stderr or r.stdout or "")[:200])
        return
    # 进程内（原逻辑）
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.styles["Normal"].font.name = "宋体"
    doc.styles["Normal"].font.size = Pt(12)
    for line in md.splitlines():
        line = line.rstrip()
        if not line:
            continue
        if line.startswith("# "):
            doc.add_heading(line[2:], level=0)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=1)
        elif line.startswith("### "):
            doc.add_heading(line[4:], level=2)
        elif line.startswith("> "):
            para = doc.add_paragraph(line[2:])
            para.paragraph_format.left_indent = Pt(24)
        elif re.match(r"^[-*]\s", line):
            doc.add_paragraph(re.sub(r"^[-*]\s", "", line), style="List Bullet")
        else:
            doc.add_paragraph(re.sub(r"\*\*(.+?)\*\*", r"\1", line))
    doc.save(docx_path)


def _trim_refs_to_cited(md, rl):
    """参考文献表只保留正文实际引用的条目并重编号；返回 (新清单, 重映射后的正文)。

    背景（2026-10-14 实测）：写作环节给了 20 条可引用文献，正文只引了 9 条，
    check_refs 判「只列不引」fail → 入库被拦。学术规范要求文献表与文内引用一一对应，
    因此在终稿装配前做确定性裁剪：正文没引的条目删掉，被引条目重编号，
    正文中的 [n]、[n,m]、[n-m] 同步映射。这是对齐学术规范，不是为过门禁放水。
    """
    rl = list(rl or [])
    if not rl:
        return rl, md
    body = builtin._REF_SEC.split(md or "")[0] if builtin._REF_SEC.search(md or "") else (md or "")
    cited = set()
    for m in re.finditer(r"\[([0-9]{1,3}(?:\s*[,，\-–]\s*[0-9]{1,3})*)\]", body):
        toks = re.findall(r"[0-9]{1,3}|[,，\-–]", m.group(1))
        i = 0
        while i < len(toks):
            if toks[i].isdigit():
                a = int(toks[i]); cited.add(a)
                if i + 2 < len(toks) and toks[i + 1] in ("-", "–") and toks[i + 2].isdigit():
                    b = int(toks[i + 2])
                    for x in range(min(a, b), max(a, b) + 1):
                        cited.add(x)
                    i += 3
                    continue
            i += 1
    keep = [i for i in range(1, len(rl) + 1) if i in cited]
    if not keep or len(keep) == len(rl):
        return rl, md                                       # 没有可裁的，原样返回
    mapping = {old: new for new, old in enumerate(keep, 1)}
    new_rl = [rl[old - 1] for old in keep]

    def _renum(m):
        toks = re.findall(r"[0-9]{1,3}|[,，\-–]", m.group(1))
        out, i = [], 0
        while i < len(toks):
            if toks[i].isdigit():
                new = mapping.get(int(toks[i]))
                if new is None:
                    return m.group(0)                       # 出现未收录编号 → 整组放弃改写
                out.append(str(new))
                if i + 2 < len(toks) and toks[i + 1] in ("-", "–") and toks[i + 2].isdigit():
                    n2 = mapping.get(int(toks[i + 2]))
                    if n2 is None:
                        return m.group(0)
                    out += [toks[i + 1], str(n2)]
                    i += 3
                    continue
            else:
                out.append(toks[i])
            i += 1
        return "[" + "".join(out) + "]"

    # 只重映射正文（参考文献节会在 normalize 里用 new_rl 重建）
    body2 = builtin._REF_SEC.split(md, maxsplit=1)[0] if builtin._REF_SEC.search(md) else md
    body2 = re.sub(r"\[([0-9]{1,3}(?:\s*[,，\-–]\s*[0-9]{1,3})*)\]", _renum, body2)
    return new_rl, body2


_REVIEW_ECHO_RE = re.compile(r"^\*\*\[R\d[^\]]*\]\*\*\s*$", re.I)
_PROBLEM_HEAD_RE = re.compile(
    r"^#{1,6}\s*(?:\*\*)?\s*(?:Problem|Action|Weaknesses?|Strengths?|Reviewer'?s? Report|Total Score)\b", re.I)


def _scrub_review_pollution(md):
    """确定性剥离正文中的盲审意见污染（v1.15.4）。

    实测（UAVIDS-2025 稿，GLM-4-Flash）：review→revise 循环里弱模型会把审稿人意见
    **整段抄进论文正文**——`**[R1 …Reviewer Comments]**` 引导的意见清单、
    `#### Problem N / #### Action` 问答块直接印在 Method 节里。这是终稿最严重的
    污染形态之一，且 sanitize_md 的「去回显」规则认不出（不是代码块回显）。
    剥离规则：
    1. `**[R<数字> …]**` 行 → 连同其后直到下一个 #/##/### 标题的内容全部丢弃；
    2. `#### Problem/Action/Weaknesses/…` 问答标题 → 丢弃标题及其段落到空行或高级标题。
    """
    lines = (md or "").splitlines()
    out, i, n = [], 0, len(lines)
    while i < n:
        s = lines[i].strip()
        if _REVIEW_ECHO_RE.match(s):
            i += 1
            while i < n and not re.match(r"^#{1,3}\s", lines[i].strip()):
                i += 1
            continue
        if _PROBLEM_HEAD_RE.match(s):
            i += 1
            while i < n and lines[i].strip() and not re.match(r"^#{1,3}\s", lines[i].strip()):
                i += 1
            continue
        out.append(lines[i])
        i += 1
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return (cleaned + "\n") if cleaned else (md or "")


_MD_FIG_CAP_RE = re.compile(r"^(Fig\.\s*|图\s*)(\d+)(.*)$")


def _renumber_md_figs(md):
    """文内图注重编号（v1.15.4）。
    cache["paper_md"]（dedup 输出）可能带着**上一轮 assets 的旧图注**（如只有 2 张图
    却写着 Fig. 3），normalize 只补缺图、不重写已内嵌的题注，check_figures 必挂
    「图号与出图数量对不上」。这里按文档顺序把独立成行的图注重编为 1..k，
    并把正文其余位置的 `Fig. N` 引用按旧→新映射同步改写。"""
    lines = (md or "").splitlines()
    cap_idx = [i for i, ln in enumerate(lines) if _MD_FIG_CAP_RE.match(ln.strip())]
    if not cap_idx:
        return md
    mapping = {}
    for new, i in enumerate(cap_idx, 1):
        m = _MD_FIG_CAP_RE.match(lines[i].strip())
        mapping[int(m.group(2))] = new
        lines[i] = "%s%d%s" % (m.group(1), new, m.group(3))

    def _sub(m):
        n = int(m.group(2))
        return "%s%d" % (m.group(1), mapping.get(n, n))

    cap_set = set(cap_idx)
    lines = [ln if i in cap_set else re.sub(r"\b(Fig\.\s*|图\s*)(\d+)", _sub, ln)
             for i, ln in enumerate(lines)]
    out = "\n".join(lines)
    return out + ("\n" if md.endswith("\n") else "")


def _synth_conclusion(md, cache, lang):
    """英文稿缺结论节时的确定性合成（v1.15.4）。
    实测：弱模型在 dedup 环节把结论节弄丢，终稿直接以 Experiments/References 收尾，
    版式与学术结构都不完整，conflict 门禁也因「未定位到结论区」被跳过。
    合成内容**只用真实材料**：题目、results.json 的 dataset/aggregate（honest 配置优先）、
    种子数；局限与未来工作用经验性通用表述（不声称任何未做过的实验）。"""
    if str(lang or "").lower() != "en":
        return md
    if re.search(r"^#{1,3}\s*(?:\d+[\.\s]*)?(Conclusion|Closing)\b", md, re.M | re.I):
        return md
    res = cache.get("results") or {}
    agg = res.get("aggregate") or {}
    ds = res.get("dataset") or {}
    title = (cache.get("refined_topic") or cache.get("topic") or "").strip().rstrip(".")
    if not (title and agg):
        return md
    _hon = re.compile(r"without|clean|corrected|no[_\-]?id|debiased", re.I)
    _skip = re.compile(r"gap|delta|diff|inflation|lift|runtime|seed", re.I)
    hon_a = hon_f = leak_a = gap_pp = None
    for k, v in agg.items():
        if _skip.search(str(k)) or not (isinstance(v, dict) and "mean" in v):
            continue
        kl = str(k).lower()
        if "accuracy" in kl and "macro_f1" not in kl:
            if _hon.search(kl):
                hon_a = float(v["mean"])
            elif leak_a is None:
                leak_a = float(v["mean"])
        elif "macro_f1" in kl and _hon.search(kl):
            hon_f = float(v["mean"])
        elif "gap" in kl and "accuracy" in kl:
            gap_pp = float(v["mean"]) * 100.0
    if hon_a is None:
        return md
    n_seeds = len(res.get("seeds") or [])
    s = ["This paper presented %s." % title]
    if ds:
        s.append("Experiments were conducted on the %s dataset (%s records, %s classes)%s."
                 % (ds.get("name") or "target", "{:,}".format(int(ds.get("rows") or 0)),
                    ds.get("n_classes") or "?",
                    (" across %d random seeds" % n_seeds) if n_seeds else ""))
    det = (" Under the identifier-free (leakage-corrected) protocol, the primary configuration "
           "achieved a mean Accuracy of %.3f" % hon_a)
    if hon_f is not None:
        det += " and a mean macro F1 of %.3f" % hon_f
    det += "."
    if leak_a is not None:
        det += (" Keeping flow identifiers inflates Accuracy to %.3f%s, which is reported as a "
                "leakage audit rather than a headline result."
                % (leak_a, (" (a gap of about %.1f percentage points)" % gap_pp)
                   if gap_pp is not None else ""))
    s.append(det.strip())
    s.append("Limitations: all results come from a simulated dataset with offline batch "
             "evaluation; online adaptation latency, long-horizon concept drift, and "
             "adversarial evasion were not evaluated.")
    s.append("Future work includes validation on real-world UAV testbeds, online incremental "
             "learning under topology churn, and adversarial robustness analysis.")
    block = "## Conclusion\n\n" + " ".join(s) + "\n"
    # 必须插在 References **之前**：_trim_refs_to_cited 会以参考文献节为界重建正文，
    # 追加到文尾的结论会被整段截掉（实测踩过）。
    m = re.search(r"\n#{1,3}\s*(?:\d+[\.\s]*)?(References|参考文献|Bibliography)\b", md, re.I)
    if m:
        return md[:m.start()].rstrip() + "\n\n" + block + md[m.start():].lstrip("\n")
    return md.rstrip() + "\n\n" + block


def _run_final(by, opts, cache):
    _td = out_tid(opts)
    _od = out_dir(_td)
    # 版式先定：template 显式优先（zh/lncs/ieee）；否则 lang=="en"→ LNCS，zh → 中文期刊。
    # 章节名/表头/参考文献风格/页面参数全部随 template 走。
    lang = (opts.get("lang") or cache.get("lang") or "zh").strip().lower()
    tpl = (opts.get("template") or cache.get("template") or "").strip().lower()
    if tpl not in papertpl.TPL:
        tpl = "lncs" if lang == "en" else "zh"
    cache["template"] = tpl
    md = cache.get("paper_md") or ""
    if not md:
        return {"status": "fail", "error": "没有终稿可导出"}
    # —— 内置门禁（artifact-hygiene）：交付前确定性清理正文污染 ——
    md, hyg_stat = builtin.sanitize_md(md)
    # v1.15.1：英文稿剥离中文前置节（中文摘要/关键词/英文题目）。
    # 这两篇 IEEE Access 稿的第一页污染就是这么来的：写作环节按中英双版式生成，
    # 导出英文稿时中文节没剥掉，直接印在 Abstract 后面。
    if lang.startswith("en"):
        md = builtin.strip_cjk_front(md, lang=lang)
    # v1.15.4：剥离盲审意见污染（弱模型会把审稿人意见整段抄进正文）。
    md = _scrub_review_pollution(md)
    # v1.15.4：英文稿缺结论节 → 从真实结果合成（含泄漏审计口径的诚实数字）。
    md = _synth_conclusion(md, cache, lang)
    # —— 资产补齐：缺图注则补入实验节，参考文献节替换为真实条目 ——
    figs = cache.get("figures") or []
    rl = cache.get("refs") or []
    # 「只列所引」确定性裁剪（v1.15.3）：写作环节常只引清单的一部分，
    # 旧的 20 条全量清单会留下大量孤儿（实测 20 条只引 9 条 → check_refs 直接 fail）。
    # 学术规范本来就是「参考文献表只含被引文献」，所以这里裁剪 + 重编号是正确做法，
    # 不是为过门禁放水。裁剪后正文引用号同步重映射（[3]、[5,7]、[3-5] 都处理）。
    rl, md = _trim_refs_to_cited(md, rl)
    tbl = papertpl.main_table(cache.get("results"), lang=lang)
    md = papertpl.normalize(md, figs, rl, tbl, lang=lang, template=tpl)
    # v1.15.4：文内图注/引用重编号（正文可能内嵌上一轮的旧图号 Fig. 3 等）
    md = _renumber_md_figs(md)
    md, hyg2 = builtin.sanitize_md(md)
    cache["paper_md"] = md
    cache["sanitize_stat"] = hyg_stat
    p_md = _write_out("paper_final.md", md, _td)
    # —— 期刊版式导出（A4/页边距/字体/编号/图表/参考文献）——
    docx_path = ""
    fmt = {}
    try:
        docx_path = os.path.join(_od, "paper_final.docx")
        _pa = _paper_author(lang)
        _, stats = papertpl.build(md, docx_path, cache.get("results"), figs, rl, lang=lang,
                                  template=tpl, authors=_pa["authors"], affil=_pa["affil"])
        fmt = papertpl.check(docx_path, md, figs, rl, template=tpl)
        cache["format_report"] = fmt
        cache["format_stats"] = stats
        _write_out("format_report.json", json.dumps(fmt, ensure_ascii=False, indent=1), _td)
    except Exception as e:
        docx_path = ""
        cache["docx_error"] = str(e)[:200]
    # —— 内置门禁（v1.15.1 七项）：卫生 + 数字溯源 + 占位符 + 引用可溯源 + 图表可溯源
    #    + 结果有效性 + **断言自洽**；并把论文题目传给 check_refs 启用主题相关性判定。
    _topic_gate = (cache.get("refined_topic") or cache.get("topic") or "").strip()
    gate = builtin.gate_report(md, cache.get("results") or {}, refs=rl, figures=figs,
                               topic=_topic_gate)
    cache["gate_report"] = gate
    _write_out("gate_report.json", json.dumps(gate, ensure_ascii=False, indent=1), _td)
    cache["final_outputs"] = {"md": p_md, "docx": docx_path}
    hyg, num = gate["hygiene"], gate["numbers"]
    rf, fg = gate.get("refs") or {}, gate.get("figures") or {}
    dg = gate.get("degenerate") or {}
    cf = gate.get("conflict") or {}
    f_ok = (fmt.get("ok") if fmt else False)
    g_ok = builtin.gate_ok(gate)
    cache["gate_ok"] = g_ok
    _bad = builtin.gate_blockers(gate)
    cache["gate_blockers"] = _bad
    note = ("%s终稿已导出：%s%s｜卫生：%s｜数字溯源：%s｜结果有效性：%s｜引用：%s｜图表：%s｜"
            "断言自洽：%s｜期刊版式：%s%s"
            % (("⛔ 门禁未通过（%s）｜" % "、".join(_bad)) if _bad else "",
               os.path.basename(p_md), (" + " + os.path.basename(docx_path)) if docx_path else "",
               hyg["note"], num["note"], dg.get("note", ""), rf.get("note", ""), fg.get("note", ""),
               cf.get("note", ""),
               ("✅ %d 图 / %d 表 / %d 条参考文献" % ((fmt.get("stats") or {}).get("pictures", 0),
                                                   (fmt.get("stats") or {}).get("tables", 0),
                                                   (fmt.get("stats") or {}).get("refs", 0)))
               if f_ok else ("⚠ " + "；".join((fmt.get("issues") or [])[:2]) if fmt else "未生成"),
               ("｜⚠ 未过门禁，终稿不会自动入库（修正后重跑，或在阶段重跑时传 force=true 强制入库）"
                if _bad else "")))
    return {"status": "ok", "note": note,
            "detail": "字数：%d；评审轮次：%d；清理：去栅栏 %d / 去回显 %d / 去版式标记 %d / 合并重复标题 %d；"
                      "版式自检：图 %d / 表 %d / 参考文献 %d 条"
            % (len(md), len(cache.get("review_history") or []),
               hyg_stat.get("removed_fences", 0), hyg_stat.get("removed_echoes", 0),
               hyg_stat.get("removed_headers", 0), hyg_stat.get("dedup_titles", 0),
               (fmt.get("stats") or {}).get("pictures", 0),
               (fmt.get("stats") or {}).get("tables", 0),
               (fmt.get("stats") or {}).get("refs", 0)),
            "gate": gate, "gate_ok": g_ok, "format": fmt}


# ================================================================ ⑨ 查重与改写
def _shingles(text, k=13):
    t = re.sub(r"\s+", "", text or "")
    return {t[i:i + k] for i in range(max(0, len(t) - k + 1))}


def _dedup_corpus(by):
    """查重对照语料：全流程调研到的文献（标题+摘要）+ 文献库各文件夹条目。"""
    corpus = []
    try:
        import pipeline as pl
        pc = pl._u(by).get("cache") or {}
        for r in pc.get("records") or []:
            txt = " ".join(x for x in [r.get("title") or "", r.get("abstract") or ""] if x).strip()
            if len(txt) >= 60:
                corpus.append((r.get("title") or "untitled", txt))
    except Exception:
        pass
    try:
        for f in wb.rf_list(by):
            for p in f.get("papers") or []:
                txt = " ".join(x for x in [p.get("title") or "", p.get("abstract") or ""] if x).strip()
                if len(txt) >= 60:
                    corpus.append((p.get("title") or "untitled", txt))
    except Exception:
        pass
    # 按标题去重
    seen, out = set(), []
    for name, txt in corpus:
        k = name.lower().strip()
        if k in seen:
            continue
        seen.add(k)
        out.append((name, txt))
    return out


def _run_dedup(by, opts, cache):
    """与文献语料做 n-gram 重合检测；高重合段落自动改写并更新 paper_md（终稿导出前执行）。"""
    md = cache.get("paper_md") or ""
    if not md:
        return {"status": "fail", "error": "没有论文可查重"}
    corpus = _dedup_corpus(by)
    if not corpus:
        return {"status": "warn", "note": "无对照语料（文献库/调研记录为空），查重跳过——建议先完成文献调研"}
    psh = _shingles(md)
    # 整体重合度：论文 shingle 被单篇文献覆盖的最大比例
    doc_scores = []
    for name, txt in corpus:
        dsh = _shingles(txt)
        if not dsh:
            continue
        doc_scores.append((len(psh & dsh) / max(1, len(psh)), name))
    doc_scores.sort(reverse=True)
    max_sim = doc_scores[0][0] if doc_scores else 0.0
    # 段落级：与任一文献重合 ≥35% 的段落视为高重合
    paras = [p for p in md.split("\n\n") if len(re.sub(r"\s+", "", p)) >= 60]
    flagged = []
    for p in paras:
        psh1 = _shingles(p)
        if not psh1:
            continue
        worst = 0.0
        for name, txt in corpus:
            dsh = _shingles(txt)
            if dsh:
                worst = max(worst, len(psh1 & dsh) / len(psh1))
        if worst >= 0.35:
            flagged.append((p, worst))
    rewritten = 0
    dedup_deadline = time.time() + 15 * 60   # 改写护栏：最多 15 分钟，到时保留剩余高重合段
    if flagged and model.status()["ok"]:
        new_md = md
        for p, ratio in flagged[:12]:
            if time.time() > dedup_deadline:
                break
            try:
                out = _ai("以下段落在查重中与已有文献重合度 %.0f%%，请改写：保留全部数字、术语与原意，"
                          "改变句式与表达顺序，输出改写后的段落正文（Markdown，不要解释）：\n\n%s"
                          % (ratio * 100, p[:2400]),
                          system="你是学术改写专家（中文），只输出改写后的段落。", skill="evidence-first",
                          max_tokens=1600, temperature=0.4)
                out = out.strip()
                if len(out) >= 0.5 * len(p) and out not in new_md:
                    new_md = new_md.replace(p, out, 1)
                    rewritten += 1
            except Exception:
                continue
        if rewritten:
            cache["paper_md"] = new_md
            md = new_md
            _write_out("paper_dedup.md", md, out_tid(opts))
    cache["dedup_report"] = {
        "corpus_n": len(corpus), "max_sim": round(max_sim, 4),
        "flagged": len(flagged), "rewritten": rewritten,
        "top": [{"sim": round(s, 4), "title": n[:80]} for s, n in doc_scores[:5]],
    }
    icon = "✅" if max_sim < 0.15 else ("⚠️" if max_sim < 0.30 else "⛔")
    return {"status": "ok",
            "note": "%s 查重：对照 %d 篇文献，最大整体重合 %.1f%%；高重合段落 %d 个，已改写 %d 个并更新正文"
                    % (icon, len(corpus), max_sim * 100, len(flagged), rewritten),
            "detail": "\n".join("- %.1f%% 《%s》" % (s * 100, n) for s, n in doc_scores[:5]) or "—",
            "report": cache["dedup_report"]}


# ================================================================ ⑩ 存入「我的论文」
def _run_deposit(by, opts, cache):
    outs = cache.get("final_outputs") or {}
    docx = outs.get("docx") or ""
    if not docx or not os.path.isfile(docx):
        return {"status": "fail", "error": "终稿 Word 缺失（final 未产出 docx），无法入库"}
    # —— v1.15.1：门禁未通过**不得入库** ——
    # 旧行为：final 环节门禁报了 3 项不通过（数字/引用/图表）却照常 return ok，
    # deposit 也照常把稿子写进「我的论文」——门禁实际上只是个"贴标签的报告"，
    # 于是带硬伤的稿子（摘要与结论互斥、20 条引用 17 条不相关且大量与主题无关）
    # 被当成合格成品归档，问题一路带到投稿。这里补上最后一道闸。
    # 仅在有 gate_report 时判定（老数据/未跑 final 的情况不误伤）。
    gate = cache.get("gate_report") or {}
    if gate:
        _bad = builtin.gate_blockers(gate)
        if _bad and not (opts or {}).get("force"):
            _brief = "；".join(((gate.get(k) or {}).get("note") or k)[:110] for k in _bad[:4])
            return {"status": "fail",
                    "error": "门禁未通过（%s），终稿不得入库：%s。"
                             "请修正后重跑 final→deposit；确需先归档可在重跑时传 force=true。"
                     % ("、".join(_bad), _brief)}
    title = (cache.get("refined_topic") or cache.get("topic") or "未命名论文").strip()
    # 台账同时记录：跑完时间 / 盲审得分 / 目标期刊 / 所属任务 / 本轮模型（供工作台与我的论文展示）
    _sc = [s for s in (cache.get("review_history") or [])
           if isinstance(s, dict) and isinstance((s.get("meta") or {}).get("avg"), (int, float))]
    _score = max([(s["meta"]["avg"]) for s in _sc]) if _sc else None
    _tk = {}
    try:
        _tk = tasks.get(by, opts.get("task_id") or tasks.cur(by)) or {}
    except Exception:
        _tk = {}
    try:
        _mstat = model.status()
        _model_label = _mstat.get("profile_name") or _mstat.get("model") or ""
    except Exception:
        _model_label = ""
    r = wb.mp_add(by, {"title": title, "ptype": "期刊论文", "status": "writing",
                       "score": _score, "finished": time.strftime("%Y-%m-%d %H:%M"),
                       "target_journal": _tk.get("target_journal") or "",
                       "task_id": opts.get("task_id") or tasks.cur(by) or "",
                       "model_name": _model_label})
    if not r.get("ok"):
        return {"status": "fail", "error": r.get("error") or "写入我的论文失败"}
    mid = (r.get("papers") or [{}])[0].get("id")
    dest = os.path.join(wb._DATA_DIR, "paper_files",
                        "%s_%s.docx" % (mid, re.sub(r"[^\w\-]", "", by or "u")))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(docx, dest)
    # 提取全文，供「论文精读」「训练设计」等模块复用
    text_head = ""
    try:
        import zipfile
        with zipfile.ZipFile(dest) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
        paras = [re.sub(r"<[^>]+>", "", t) for t in re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml, re.S)]
        full = "\n".join(x for x in paras if x.strip())[:300000]
        tp_dir = os.path.join(wb._DATA_DIR, "paper_texts")
        os.makedirs(tp_dir, exist_ok=True)
        with open(os.path.join(tp_dir, "%s_%s.txt" % (mid, re.sub(r"[^\w\-]", "", by or "u"))),
                  "w", encoding="utf-8") as f:
            f.write(full)
        text_head = full[:120]
    except Exception:
        pass
    cache["mypaper_id"] = mid
    cache["mypaper_file"] = dest
    return {"status": "ok",
            "note": "终稿 Word 已存入「我的论文」：《%s》（条目 %s，可在该页下载/编辑）" % (title, mid),
            "detail": ("正文提取成功：" + text_head + "…") if text_head else "正文提取失败（docx 可正常下载）",
            "mypaper_id": mid}


_RUNNERS = {
    "socratic": _run_socratic, "exp_plan": _run_exp_plan, "exp_script": _run_exp_script,
    "exp_run": _run_exp_run, "exp_analyze": _run_exp_analyze, "assets": _run_assets,
    "paper_gen": _run_paper_gen,
    "review": _run_review, "revise": _run_revise, "dedup": _run_dedup,
    "final": _run_final, "deposit": _run_deposit,
}


# ================================================================ 编排
def run(by, opts=None):
    """opts: {topic, task_id, only:[...], force:bool, max_rounds:int, inherit_qa:[...], inherit_claims:[...]}
    review→revise 循环：未达标则 revise 后再次 review，直到达标或轮次上限；
    达标/达上限后：查重改写 → 终稿导出（Word）→ 存入「我的论文」。

    task_id：本次运行归属的「论文任务」；不传则用当前任务（保证不同论文互不覆盖）。"""
    opts = opts or {}
    _tid = (opts.get("task_id") or "").strip() or tasks.cur(by)
    if not _tid:
        _tid = tasks.ensure(by)
    # 把本次运行负责的任务 id 写回 opts —— 各阶段函数与 _write_out 都靠它把产物
    # 落到 data/paperflow/<tid>/，避免多篇论文互相覆盖（见 out_dir）。
    opts["task_id"] = _tid
    only = [x for x in (opts.get("only") or []) if x in _RUNNERS]
    force = bool(opts.get("force"))
    max_rounds = int(opts.get("max_rounds") or REVIEW_MAX_ROUNDS)
    prev = _u(by, _tid)
    stages = dict(prev.get("stages") or {})
    cache = dict(prev.get("cache") or {})
    new_topic = (opts.get("topic") or "").strip()
    prev_topic = ((prev.get("cache") or {}).get("refined_topic")
                  or (prev.get("cache") or {}).get("topic") or prev.get("topic") or "").strip()
    if new_topic and prev_topic and new_topic != prev_topic and not only:
        # 换了新题目：清空旧项目状态，防止旧实验结果/旧论文混入新题目
        stages, cache = {}, {}
    cache.setdefault("topic", new_topic or "")
    if new_topic:
        cache["topic"] = new_topic
    if new_topic:
        try:
            tasks.patch(by, _tid, {"title": new_topic[:160]})
        except Exception:
            pass
    if opts.get("direction"):
        cache["direction"] = str(opts["direction"]).strip()[:1500]
    # 是否需要实验：用户勾选「本文不涉及实验」→ 强制跳过；否则按题目/主张判定
    need_exp = not bool(opts.get("no_exp")) and _needs_experiment(
        cache.get("refined_topic") or cache.get("topic") or new_topic or "",
        cache.get("key_claims") or [])
    cache["need_exp"] = need_exp
    # 论文语言：优先本次 opts，其次沿用上次缓存（断点续跑保持一致）
    if opts.get("lang"):
        cache["lang"] = str(opts["lang"]).strip()
    opts["lang"] = cache.get("lang") or "zh"
    # 版式模板（zh / lncs / ieee / elsevier）：显式优先，否则按 lang 回落。
    # 必须在这里定一次并回写 opts/cache，_run_assets 与 _run_final 才能拿到同一个值。
    _tpl = str(opts.get("template") or cache.get("template") or "").strip().lower()
    if _tpl not in ("zh", "lncs", "ieee", "elsevier"):
        _tpl = "lncs" if str(opts["lang"]).strip().lower() == "en" else "zh"
    opts["template"] = _tpl
    cache["template"] = _tpl
    results = {}
    try:
        _planned = only or [x for x in _STAGE_ORDER
                            if force or (stages.get(x) or {}).get("status") != "ok"]
        runlog.begin("论文全流程",
                     title=cache.get("refined_topic") or cache.get("topic") or new_topic or "",
                     total=len(_planned), task_id=_tid)
    except Exception:
        pass

    def _stage(sid):
        try:
            r = _RUNNERS[sid](by, opts, cache) or {"status": "fail", "error": "无返回"}
        except Exception as e:
            r = {"status": "fail", "error": "%s：%s" % (type(e).__name__, str(e)[:200])}
        try:
            runlog.step((_STAGE_BY_ID.get(sid) or {}).get("name") or sid,
                        r.get("status") or "todo", r.get("note") or r.get("error") or "")
        except Exception:
            pass
        if r.get("status") == "fail" and re.search(r"(401|403|429|未配置|不可用|Key)", str(r.get("error") or "")):
            r = {"status": "blocked", "needs": "ai",
                 "error": "模型暂不可用：%s" % str(r["error"])[:140]}
        r["ts"] = _now()
        results[sid] = r
        stages[sid] = r
        return r

    for sid in _STAGE_ORDER:
        if only and sid not in only:
            continue
        if not force and (stages.get(sid) or {}).get("status") == "ok":
            continue
        # 依赖守门：问询 ok（通过）或 warn（降级继续）均放行；blocked/fail/todo 才阻断
        if sid in ("exp_plan", "exp_script", "exp_run", "exp_analyze", "assets", "paper_gen",
                   "dedup", "final", "deposit") \
                and (stages.get("socratic") or {}).get("status") not in ("ok", "warn"):
            results[sid] = stages[sid] = {"status": "blocked", "ts": _now(),
                                          "error": "苏格拉底问询未完成，后续环节不启动"}
            continue
        # 论文生成被阻断（如实验结果退化/无区分力）→ 写作之后的环节一律不启动，
        # 避免用旧稿继续跑完并"伪装"成新论文（v1.14.1）
        if sid in ("review", "revise", "dedup", "final", "deposit") and \
                (stages.get("paper_gen") or {}).get("status") == "blocked":
            results[sid] = stages[sid] = {"status": "blocked", "ts": _now(),
                                          "error": "论文生成被阻断（实验结果不可用），后续环节不启动"}
            continue
        # 无需实验：题目判定（纯理论/综述/政策/法律）或用户勾选「本文不涉及实验」→ 跳过实验环节
        if sid in ("exp_plan", "exp_script", "exp_run", "exp_analyze") and not need_exp:
            results[sid] = stages[sid] = {"status": "skip", "ts": _now(),
                                          "note": "本文无需实验（题目判定/用户勾选），跳过本环节"}
            continue
        r = _stage(sid)
        # 盲审循环 → 查重 → 终稿 → 入库
        if sid == "review" and r.get("status") == "ok":
            meta = cache.get("meta_review") or {}
            rounds = 0
            while not meta.get("pass") and rounds < max_rounds and \
                    results["review"].get("status") == "ok":
                rr = _stage("revise")
                if rr.get("status") != "ok":
                    break
                rv = _stage("review")
                if rv.get("status") != "ok":
                    break
                meta = cache.get("meta_review") or {}
                rounds += 1
            cache["done"] = bool((cache.get("meta_review") or {}).get("pass")) or \
                len(cache.get("review_history") or []) >= 1
            continue
        if r.get("status") in ("blocked",) and sid != "review":
            continue

    # —— 跑完瘦身（仅当本轮干净跑完：无 fail / blocked / warn）——
    # 大块缓存（论文正文、分节草稿、逐轮审稿原文）丢弃，只留摘要；磁盘上删分轮草稿。
    # 有 fail/blocked/warn 时保留完整缓存，便于「断点续跑」与排查（与归零口径一致）。
    _avg_all = [((h.get("meta") or {}).get("avg")) for h in (cache.get("review_history") or [])
                if isinstance(h, dict)]
    _dirty = any((v or {}).get("status") in ("fail", "blocked", "warn") for v in stages.values())
    _cleaned = []
    if _dirty:
        _cache_out = _slim(cache)
    else:
        try:
            _cleaned = _clean_intermediates(_tid)
        except Exception:
            _cleaned = []
        _cache_out = _archive(cache)
    # 落盘（outs 在瘦身之后统计，避免登记已被删除的分轮草稿）
    outs = {}
    _od = out_dir(_tid, create=False)
    for k in ("paper_draft.md", "paper_dedup.md", "paper_final.md", "paper_final.docx"):
        p = os.path.join(_od, k)
        if os.path.isfile(p):
            outs[k] = p
    data = {"stages": stages, "cache": _cache_out, "topic": cache.get("refined_topic")
            or cache.get("topic") or "", "round": cache.get("round") or 0,
            "scores": _avg_all, "outputs": outs, "cleaned_files": _cleaned,
            "done": bool((cache.get("meta_review") or {}).get("pass")),
            "ts": _now()}
    _set_user(by, data, _tid)
    # —— 回写「写作向导」十步走：论文链路（⑤设计实验 → ⑦初稿 → ⑧润色定稿）也一起走 ——
    _mark_guide(by, stages, _tid)
    # —— 回写任务台账：跑完时间 / 盲审得分 / 入库条目 / 状态 ——
    try:
        _scores = [s for s in (data.get("scores") or []) if isinstance(s, (int, float))]
        _dep = (stages.get("deposit") or {})
        _meta = {"score": (max(_scores) if _scores else None),
                 "paper_id": cache.get("mypaper_id") or "",
                 "title": (cache.get("refined_topic") or cache.get("topic") or "")[:160]}
        if _dep.get("status") == "ok":
            tasks.mark_done(by, _tid, score=(max(_scores) if _scores else None),
                            paper_id=cache.get("mypaper_id") or "",
                            title=_meta["title"])
            # 登记产物保留策略：未下载 → finished + 30 天自动清除；已下载 → 长期保留
            try:
                tasks.set_retention(by, _tid)
            except Exception:
                pass
        else:
            tasks.patch(by, _tid, _meta)
    except Exception:
        pass
    try:
        dep = (stages.get("deposit") or {})
        runlog.end(ok=(dep.get("status") == "ok"), note=dep.get("note") or "论文全流程结束",
                   outputs={k: os.path.basename(v) for k, v in outs.items()})
    except Exception:
        pass
    _st = state(by, _tid)
    return {"ok": True, "stages": _st["stages"], "topic": data["topic"],
            "round": data["round"], "scores": data["scores"], "outputs": outs,
            "done": data["done"], "task_id": _tid, "report_md": report_md(_st)}


# ================================================================ 跑完瘦身
# 口径（用户定）：论文跑完 → 清掉「大块中间缓存」只留摘要；磁盘上删分轮草稿，
# 保留最终成果（paper_final.docx / .md + figures）与实验证据（results.json + 实验脚本）。
# 目的：pipeline.json / paperflow.json 不再随论文数量线性膨胀（单篇约 146 KB → 十几 KB），
# 同时「实验台账」仍能按论文列出实验与关键指标。
_ARCHIVE_KEEP = ("topic", "refined_topic", "direction", "key_claims", "socratic_qa",
                 "exp_plan", "results", "analysis_md", "figures", "refs",
                 "script_source", "need_exp", "lang", "round", "done",
                 "format_report", "format_stats", "gate_report", "dedup_report",
                 "sanitize_stat", "meta_review", "mypaper_id", "mypaper_file",
                 "final_outputs", "fig_error", "ref_error", "docx_error",
                 "topic_note", "refined_topic_note")
# 可删的中间产物（分轮稿件 + 临时 md 源）
_INTERMEDIATE_PREFIX = ("paper_round", "review_round")
_INTERMEDIATE_EXACT = ("paper_draft.md", "paper_dedup.md", "_docx_src.md")
# 保留的最终成果/实验证据（正是用户要下载的那几样）
ARTIFACT_KEEP = ("paper_final.docx", "paper_final.md", "results.json",
                 "exp_uav_ids.py", "format_report.json", "gate_report.json")


def _archive(cache):
    """跑完瘦身：只留摘要与实验证据，丢弃正文、分节草稿、逐轮审稿原文等大块。"""
    src = cache or {}
    out = {k: src[k] for k in _ARCHIVE_KEEP if k in src and src[k] not in (None, "", [], {})}
    hist = src.get("review_history") or []
    out["review_scores"] = [{"round": ((h.get("meta") or {}).get("round")),
                             "avg": ((h.get("meta") or {}).get("avg"))}
                            for h in hist if isinstance(h, dict)]
    out["archived_at"] = _now()
    out["archived_note"] = ("跑完已清理中间缓存：正文、分节草稿与逐轮审稿原文已移除；"
                            "实验数据、结果图、实验脚本与终稿保留（未下载则 30 天后自动清除）")
    return out


def _clean_intermediates(tid):
    """删除该任务的分轮中间产物，返回被删文件名列表。"""
    d = out_dir(tid, create=False)
    if not os.path.isdir(d):
        return []
    removed = []
    for fn in sorted(os.listdir(d)):
        low = fn.lower()
        if not os.path.isfile(os.path.join(d, fn)):
            continue
        if low.startswith(_INTERMEDIATE_PREFIX) or low in _INTERMEDIATE_EXACT:
            try:
                os.remove(os.path.join(d, fn))
                removed.append(fn)
            except Exception:
                pass
    return removed


def _slim(cache):
    out = dict(cache)
    for k in list(out.keys()):
        if k.startswith("paper_") and k not in ("paper_md", "revision_md"):
            v = out[k]
            if isinstance(v, str) and len(v) > 20000:
                out[k] = v[:20000]
    qa = out.get("socratic_qa") or []
    if qa:
        out["socratic_qa"] = [{"q": x["q"][:400], "a": x["a"][:800]} for x in qa[:14]]
    md = out.get("paper_md") or ""
    if len(md) > 60000:
        out["paper_md"] = md[:60000]
    return out


def report_md(st):
    lines = ["# 论文全流程报告", "",
             "> 规则：实验数字只能来自本地真实训练（results.json）；盲审 ≥%.1f 分或达轮次上限后出终稿。"
             % REVIEW_PASS_SCORE, "", "| 环节 | 状态 | 说明 |", "|---|---|---|"]
    sdict = st.get("stages") or {}
    for s in STAGES:
        r = sdict.get(s["id"]) or {}
        if isinstance(r, str):
            r = {}
        icon = {"ok": "✅", "warn": "⚠️", "blocked": "⛔", "fail": "❌", "skip": "⏭️"}.get(r.get("status"), "·")
        lines.append("| %s | %s %s | %s |" % (s.get("name"), icon, r.get("status", "todo"),
                                              (r.get("note") or r.get("error") or "")[:150]))
    if st.get("scores"):
        lines.append("")
        lines.append("**盲审均分轨迹**：" + " → ".join(str(x) for x in st["scores"]))
    if st.get("outputs"):
        lines.append("")
        lines.append("**产物**：" + "、".join(sorted(st["outputs"].keys())))
    # 实验设计摘要（让读者看懂实验怎么做，v1.11.0）
    try:
        exp = st.get("experiment") or {}
        pm = _exp_plan_md(exp.get("plan") or {}, exp.get("results") or {})
        if pm:
            lines.append("")
            lines.append("## 实验设计摘要")
            lines.append(pm)
    except Exception:
        pass
    return "\n".join(lines)
