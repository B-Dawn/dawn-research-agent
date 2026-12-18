#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""破晓「全流程」编排引擎（零依赖）。

目标（对齐用户要求）：
    ① 定方向 → ② 文献调研 → ③ 创新点与可行性 → ④ 苏格拉底问询定题 → ⑤（合格的题目）提交人工审核
    **交给人工审核之前的内容全自动**；人工审核交给「流程中心」（BPM）。

关键纪律：
    1. 只有**经过苏格拉底问询并逐条回应**的题目才判为「合格」，才允许提交人工审核。
    2. 不做假数据：需要 AI 而模型不可用时，该环节标记 blocked 并说明如何续跑，
       但**不阻断不需要 AI 的环节**（文献检索/收录/对比矩阵/提交审批照常执行）。
    3. 每步完成自动回写「论文十步走」进度，实现对话 ↔ 十步走 ↔ 各模块联动。

数据：data/pipeline.json = {"users": {"<name>": {"current": "<tid>", "tasks": {"<tid>": {stages, topic, cache, ts}}}}}
    每个「论文任务」一份独立状态——跑新论文不再覆盖旧论文（v1.12.0 起）。
"""

import json
import os
import re
import sys
import threading
import time

# 与 web_app 一致：把 scripts 目录加入 sys.path 后可复用检索/矩阵能力
_HERE = os.path.dirname(os.path.abspath(__file__))
_SCRIPTS = os.path.abspath(os.path.join(_HERE, "..", "scripts"))
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import model_bridge as model
import workbench as wb
import bpm
import builtin
import runlog
import tasks
import team_store as store

from lib import sources
import ra_matrix
import queryplan

_LOCK = threading.Lock()
_DATA_DIR = (os.environ.get("POXIAO_DATA_DIR") or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")))  # 云沙箱部署时指向项目外持久目录，避免每次发布覆盖运行数据
_FILE = os.path.join(_DATA_DIR, "pipeline.json")
_EMPTY = {"users": {}}

# AI 不可用时的统一话术
_AI_HINT = ("该环节需要 AI：请到「🔧 模型与API」配置可用模型（推荐智谱 glm-4-flash / SiliconFlow 等免费额度），"
            "配好后回到这里点「⚡ 一键全流程」或「继续全流程」即可从断点续跑。"
            "不需要 AI 的环节（文献检索 / 收录文献库 / 对比矩阵 / 提交审核）已照常完成。")

# 判定「模型不可用」的错误特征（401/403/Key/未配置…）→ 归为 blocked 而非 fail
_KEYERR = re.compile(r"401|403|API Key|未授权|无权限|模型不可用|未配置|令牌")

DIGEST_PROMPTS = {
    "gap": ("请基于给定论文文本做**研究空白分析**（Markdown）：## 论文自己承认的局限 → "
            "## 从文本推断的未覆盖点（注明推断依据）→ ## 可延伸的研究方向（每条给一句为什么值得做）。"
            "区分『原文承认』与『你的推断』，不编造文献。"),
    "feasibility": ("请基于给定论文文本做**可行性分析**（Markdown）：## 复现所需资源（数据/算力/代码/人天估计）→ "
                    "## 难点与风险（逐条，注明依据）→ ## 若移植到自己课题的适配建议。只依据文本；"
                    "文本未提及的资源需求标注【需向作者确认】。"),
}


def _stage(sid, name, step, needs):
    return {"id": sid, "name": name, "step": step, "needs": needs}


STAGES = [
    _stage("direction", "① 定方向（AI 分析简历/方向）", "s1", "ai"),
    _stage("search",    "② 文献调研（多源检索）",        "s2", "net"),
    _stage("collect",   "②b 收录文献库",                 "s2", "none"),
    _stage("matrix",    "②c 生成对比矩阵",               "s2", "none"),
    _stage("digest",    "③ 创新点与可行性（精读分析）",   "s3", "ai"),
    _stage("socratic",  "④ 苏格拉底问询（题目合格性关卡）", "s4", "ai"),
    _stage("topic",     "④b 生成合格题目",                "s4", "ai"),
    _stage("review",    "⑤ 提交人工审核（流程中心）",      "s4", "none"),
]
_STAGE_BY_ID = {s["id"]: s for s in STAGES}
_STAGE_ORDER = [s["id"] for s in STAGES]


# ================================================================ 存储
# 结构：{"users": {"<name>": {"current": "<tid>", "tasks": {"<tid>": {stages, cache, topic, ...}}}}}
# 每个「论文任务」一份独立状态 → 跑新论文不再覆盖旧论文。
def _norm_user(u):
    """返回 (规范化后的用户容器, 是否发生了迁移)。老结构 {stages, cache, ...} 自动收进一个任务槽。

    迁移用**确定性 id**（t_legacy），保证 pipeline / paperflow / tasks 三处迁移出同一个任务，
    否则同一篇老论文会被拆成两条任务。
    """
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
    if not os.path.isfile(_FILE):
        return json.loads(json.dumps(_EMPTY))
    try:
        with open(_FILE, "r", encoding="utf-8") as f:
            o = json.load(f)
    except Exception:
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
            _save_raw(o)   # 迁移结果立即落盘，避免每次读都重算
        except Exception:
            pass
    return o


def _save_raw(obj):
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


def _save(obj):
    _save_raw(obj)


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------ 任务档案接口（供 tasks.py 调用）
def task_ids(by):
    """返回 (该用户全部任务 id, 当前任务 id)。"""
    u = _load().get("users", {}).get(by or "", {})
    return list((u.get("tasks") or {}).keys()), (u.get("current") or "")


def switch_task(by, tid):
    """切换当前任务（不存在则建空槽）。"""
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
    with _LOCK:
        obj = _load()
        u = obj.setdefault("users", {}).setdefault(by or "", {"current": "", "tasks": {}})
        u.setdefault("tasks", {})
        tid = (tid or "").strip() or (u.get("current") or "") or tasks.new_id()
        u["current"] = tid
        u["tasks"][tid] = data
        _save(obj)


def state(by, tid=None):
    """给前端：每步状态 + 题目 + 缓存摘要。"""
    u = _u(by, tid)
    return {
        "stages": [{"id": s["id"], "name": s["name"], "step": s["step"], "needs": s["needs"],
                    **(u.get("stages", {}).get(s["id"]) or {"status": "todo"})} for s in STAGES],
        "topic": u.get("topic") or None,
        "direction": u.get("direction") or "",
        "query": u.get("query") or "",
        "review_inst": u.get("review_inst") or "",
        "ts": u.get("ts") or "",
        "task_id": (tid or "").strip() or _load().get("users", {}).get(by or "", {}).get("current", ""),
        "cache_counts": {
            "records": len((u.get("cache") or {}).get("records") or []),
            "folder_id": (u.get("cache") or {}).get("folder_id") or "",
            "has_matrix": bool((u.get("cache") or {}).get("matrix_md")),
            "has_digest": bool((u.get("cache") or {}).get("digest_md")),
            "has_socratic": bool((u.get("cache") or {}).get("socratic_md")),
        },
    }


def reset(by, tid=None):
    """归零该任务的**选题链路进度**（环节表 / 题目 / 方向 / 送审记录），供「跑完回到未开始」。

    ⚠️ **刻意保留 `cache`**（检索记录 / 对比矩阵 / 精读结论 / 苏格拉底问询）——那是**已产出的知识**，
    而且下游要用：
      ① 「查看全流程运行记录」（`records_md`）按任务回看调研与精读；
      ② 论文全流程贯通时从 `cache` 取题目/创新点/方向作为上下文；
      ③ 断点续跑复用已收录的文献，不重复检索。
    被清掉的都是"进度"字段：`stages / topic / direction / query / review_inst / ts`。
    """
    with _LOCK:
        obj = _load()
        u = obj.setdefault("users", {}).setdefault(by or "", {"current": "", "tasks": {}})
        u.setdefault("tasks", {})
        tid = (tid or "").strip() or (u.get("current") or "") or tasks.new_id()
        u["current"] = tid
        old = u["tasks"].get(tid) or {}
        keep = {}
        if isinstance(old.get("cache"), dict) and old["cache"]:
            keep["cache"] = old["cache"]
        u["tasks"][tid] = keep
        _save(obj)
    return {"ok": True, "state": state(by, tid)}


def _bad_stages(stages):
    """是否有环节**硬失败**（fail / blocked）。有 → 不归零，保留现场供排查。
    （warn 不算：例如"出图失败"是提醒，流程照样走完了，不该因此把面板一直挂着。）"""
    return any(isinstance(v, dict) and v.get("status") in ("fail", "blocked")
               for v in (stages or {}).values())


def reset_progress(by, tid=None):
    """把该任务的**进度**归零成「未开始（第一步）」，但**保留 `cache` 里已产出的知识**。

    为什么必须放在后端：原来只有前端在做"捕捉到运行结束那一跳变 → 归零"，
    它依赖用户页面正好开着、且正好看到那一帧；**关掉页面 / 刷新 / 切走再回来就永远不会归零**
    → 工作台与「论文创作」会一直挂着上一轮的进度（用户看到的就是 论文引导 4/10、
    全流程环节 4/8、盲审轮次 4），看起来像还有任务是活动的。
    归零是**流程收尾的一部分**，必须由执行方在收尾时完成，与页面开没开无关。

    清掉的（真·进度）：pipeline/paperflow 的环节表、题目、方向、盲审轮次、得分、产物索引，
    以及「写作向导」十步的勾选；
    保留的（已产出的知识）：`cache`，但会**先瘦身** —— 调研记录只留题名/年份/来源/链接等
    「检索痕迹」（去掉摘要正文），精读与对比矩阵压成简版开头；实验数据/图/脚本/参考文献保留
    （论文链路的大块缓存由 paperflow.run 收尾时另行瘦身）。
    于是"实验台账按论文回看实验""查看运行记录""断点续跑"都还可用，而 json 不再线性膨胀。
    """
    # 先瘦身再归零：reset 会**保留** cache，顺序反了落盘的就是未瘦身的旧版本。
    try:
        _uu = _u(by, tid)
        _dd = dict(_uu)
        _dd["cache"] = _archive_cache(_uu.get("cache") or {})
        _set_user(by, _dd, tid)
    except Exception:
        pass
    try:
        reset(by, tid)
    except Exception:
        pass
    try:
        import paperflow as _pf
        _pf.reset(by, tid)
    except Exception:
        pass
    try:
        # 写作向导回到 0/10：清空该任务的完成标记（内容本身在流程记录里，不会丢）
        wb.guide_save(by, {}, tid)
    except Exception:
        pass


# ================================================================ 各环节
def _run_direction(by, opts, cache):
    prof = {}
    try:
        prof = store.load_profile_extra() or {}
    except Exception:
        pass
    resume = (opts.get("resume_text") or "").strip()
    if resume and len(resume) >= 20 and model.status()["ok"]:
        sys_p = ("你是科研方向规划师。用户会给出个人简历/擅长技术/想要的研究方向（可能只有其中一两项）。"
                 "请只依据给定材料，返回 STRICT JSON（无代码栅栏）："
                 '{"analysis_md": "Markdown 分析：## 你的优势 → ## 可行的研究方向（2-3 个，每个含一句话可行性判断：数据/算力/时间）", '
                 '"direction_cn": "最适合的研究方向（中文，一句话）", '
                 '"skills": "用户技能栈（逗号分隔，未提及的不要编造）", '
                 '"direction_final": "建议定稿的最终研究方向（一句话，具体到可检索）"}。'
                 "不编造用户经历与文献；方向必须能复用用户已有技能。")
        try:
            raw = model.quick_ask(resume[:8000], system=sys_p, max_tokens=1300, temperature=0.4)
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
        except Exception as e:
            return {"status": "fail", "error": "AI 方向分析失败：%s" % e}
        try:
            store.save_profile_extra({k: data.get(k, "") for k in ("direction_cn", "skills")})
        except Exception:
            pass
        d = (data.get("direction_final") or data.get("direction_cn") or "").strip()
        if not d:
            return {"status": "fail", "error": "AI 未给出可用方向，请补充简历/方向描述后重试"}
        wb.wf_set_direction(by, d, data.get("analysis_md", ""))
        cache["direction"] = d
        return {"status": "ok", "note": "AI 已分析简历并定稿方向：%s" % d,
                "detail": (data.get("analysis_md") or "")[:3000]}
    # 不需要 AI：沿用已有方向
    d = ((wb.wf_get_direction(by) or {}).get("direction_final")
         or prof.get("direction_cn") or opts.get("query") or "").strip()
    if d:
        cache["direction"] = d
        return {"status": "ok", "note": "沿用已保存/已填写的方向（本步未调用 AI）", "detail": d}
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error":
                "没有可用方向。请任选其一：① 在「⚡ 一键全流程」里粘贴你的简历/方向描述（≥20字）后重跑；"
                "② 到「科研画像」填写研究方向；③ 配置模型后由 AI 从简历自动定方向。"}
    return {"status": "fail", "error": "请提供简历/方向描述（≥20字）或先在「科研画像」填写方向"}


def _run_search(by, opts, cache):
    """文献检索。

    V138 起必须先做**检索式规划**：用户给的多半是中文题目，而 arxiv/openalex/
    crossref/s2 全是英文源——中文整句丢进去只能被当字符片段模糊匹配，会召回
    大量无关文献（实测把「大语言模型隐蔽攻击下舆情认知任务偏移…」丢进去，命中
    的第2 条是《中国1895-1911年文学翻译研究》）。ra_search.py 的用法注释里本就
    写着「检索式，建议用英文」，这里把该转换补上：
      · 有模型 → queryplan 走 AI 生成多角度英文检索式；
      · 无模型 → 走内置术语词典（离线也能用，不因模型不可用而卡住检索）。
    规划出多条英文式子后逐条检索、跨源去重合并，再按关键词命中数做**相关性过滤**，
    防止宽召回的边角文献污染后面的收录/矩阵/精读环节。
    """
    topic = (opts.get("query") or cache.get("direction") or "").strip()
    if len(topic) < 4:
        return {"status": "skip", "note": "没有可用检索式（方向为空），跳过文献调研"}
    srcs = [s.strip() for s in (opts.get("sources") or "arxiv,openalex,crossref,s2").split(",") if s.strip()]
    limit = max(3, min(60, int(opts.get("limit") or 20)))

    # ── ① 规划英文检索式 ──
    plan = None
    try:
        plan = queryplan.plan_query(topic, model_quick_ask=model.quick_ask)
    except Exception as e:
        plan = None
        _plan_err = str(e)[:100]
    if not plan or not plan.get("queries"):
        plan = {"queries": [topic], "mode": "passthrough",
                "keywords_en": [], "keywords_zh": [], "note": "检索式规划失败，已用原文"}

    queries = plan["queries"]
    # ── ② 逐条检索 → 合并去重 ──
    per = max(3, min(30, int(round(float(limit) / max(1, len(queries)) * 1.6)) + 3))
    all_recs = []
    errs = []
    for q in queries:
        try:
            rs = sources.search(q, sources=srcs, limit=per)
            all_recs.extend(rs)
        except Exception as e:
            errs.append("%s: %s" % (q[:24], str(e)[:60]))
    try:
        all_recs = sources.dedup(all_recs)
    except Exception:
        pass

    # ── ③ 相关性过滤（只在规划出英文关键词时做；passthrough 不做，避免误杀） ──
    # 用 queryplan.relevance2 的分层分数：要求「研究对象类」命中（LLM/模型…），
    # 同时命中「主题类」（攻击/舆情/偏移/防御…）才给高分。单纯数关键词个数会放过
    # 一堆泛 LLM 综述（天然含 model+detection），也放过 "covert colonialism"
    # 这类纯词形巧合——分层能把这两类都挡在外面。
    kws = plan.get("keywords_en") or []
    stats = {}
    if kws and plan.get("mode") != "passthrough":
        scored = []
        for r in all_recs:
            s, why = queryplan.relevance2(r, kws)
            scored.append((s, r, why))
        scored.sort(key=lambda x: (-x[0], -(x[1].get("citations") or 0),
                                   -(x[1].get("year") or 0)))
        # 门槛 2：保住「对象+主题」与「仅对象」，丢掉纯词形巧合；
        # 若保住的不足 8 条则降到1，避免精读环节没料可用。
        keep = [(s, r, w) for s, r, w in scored if s >= 2]
        if len(keep) < 8:
            keep = [(s, r, w) for s, r, w in scored if s >= 1]
        stats = {"kept": len(keep), "dropped": len(all_recs) - len(keep),
                 "top": sum(1 for s, _r, _w in keep if s >= 3)}
        all_recs = [r for _s, r, _w in keep]
    else:
        # passthrough（英文题目直传）没有相关性分可用，退回按被引/年份排
        all_recs.sort(key=lambda r: (-(r.get("citations") or 0), -(r.get("year") or 0)))

    recs = all_recs
    # 注意：此处**不能**再按 citations 重排一次——那会把上面按相关性排好的顺序覆盖掉。
    # V138 实测踩过：排序纯按被引数时，「DDoS 攻击检测」「Is Your LLM Outdated（时间泛化）」
    # 这类高被引但只沾边的文献排在最前，真正对口的「LLM 攻击 × 舆情偏移」交叉文献全被埋到
    # 后面——而后面要拿这些去做对比矩阵与精读，等于喂了错的料。
    # 相关性为主键、被引与年份为辅的排序已在上面做完。
    cache["query"] = topic
    cache["query_en"] = queries
    cache["query_plan"] = {"mode": plan.get("mode"), "note": plan.get("note"),
                           "keywords_en": kws, "keywords_zh": plan.get("keywords_zh")}
    cache["records"] = [_trim(r) for r in recs]
    if not recs:
        return {"status": "warn",
                "note": "检索无结果（可能断网，或检索式过窄）——可改检索式后重跑"}
    note = "命中 %d 条（英文检索式 %d 条·%s）" % (len(recs), len(queries), plan.get("mode"))
    if stats:
        note += "，相关性过滤掉 %d 条（对象+主题双命中 %d 条）" % (stats["dropped"], stats["top"])
    if errs:
        note += "；%d 条子查询失败" % len(errs)
    return {"status": "ok", "note": note, "detail": "；".join(queries)}


def _trim(r):
    """裁剪记录，便于落盘与后续环节使用。link 优先取 link/url，退而取 doi 拼成可点开链接。"""
    link = (r.get("link") or r.get("url") or "").strip()
    doi = (r.get("doi") or "").strip()
    if not link and doi:
        link = doi if doi.lower().startswith(("http", "doi")) else "https://doi.org/" + doi.lstrip("doi:").lstrip(":")
    return {"title": r.get("title") or "", "year": r.get("year") or "",
            "venue": r.get("venue") or "", "source": r.get("source") or "",
            "citations": r.get("citations") or 0,
            "abstract": (r.get("abstract") or "")[:1500],
            "link": link, "doi": doi}


def _run_collect(by, opts, cache):
    recs = cache.get("records") or []
    if not recs:
        return {"status": "skip", "note": "没有检索结果，跳过收录"}
    q = cache.get("query") or ""
    fname = (opts.get("folder_name") or ("自动调研 · " + q[:24])).strip()[:60]
    top = max(1, min(100, int(opts.get("collect_n") or 30)))
    try:
        folders = wb.rf_list(by)
        fid = next((f.get("id") for f in folders if f.get("name") == fname), None)
        if not fid:
            r = wb.rf_create(by, fname)
            fid = ((r.get("folders") or [{}])[0]).get("id")
        papers = [{"title": p.get("title"), "year": p.get("year"), "venue": p.get("venue"),
                   "abstract": p.get("abstract") or "", "link": p.get("link") or "",
                   "source": p.get("source") or ""} for p in recs[:top] if p.get("title")]
        r2 = wb.rf_add_papers(fid, by, papers)
    except Exception as e:
        return {"status": "fail", "error": "收录失败：%s" % e}
    cache["folder_id"] = fid
    cache["folder_name"] = fname
    return {"status": "ok", "note": "已收录 %d 篇 →「文献库 · %s」" % (r2.get("added") or 0, fname),
            "folder_id": fid}


def _run_matrix(by, opts, cache):
    recs = cache.get("records") or []
    if not recs:
        return {"status": "skip", "note": "没有检索结果，跳过对比矩阵"}
    try:
        rows = sources.to_rows(sources.dedup(recs))
    except Exception as e:
        return {"status": "fail", "error": "矩阵生成失败：%s" % e}
    rows.sort(key=lambda r: (r.get("year") or 0), reverse=True)
    maxn = max(3, min(50, int(opts.get("matrix_max") or 15)))
    md = ra_matrix.render(rows[:maxn], "文献对比矩阵 · " + (cache.get("query") or ""),
                          [cache.get("query") or ""])
    cache["matrix_md"] = md
    return {"status": "ok", "note": "已生成 %d 行对比矩阵" % min(len(rows), maxn)}


def _abs_of(p):
    return " ".join(x for x in [p.get("title") or "", p.get("venue") or "",
                                str(p.get("year") or ""), p.get("abstract") or ""] if x).strip()


# 精读选取用的方向权重：题目里的**落点词**比通用词重要得多。
# 「舆情/opinion/sentiment/drift」这类决定研究对象的词，命中一个就说明这篇在讲本题；
# 而「detection/defense」几乎每篇安全文献都有，命中它区分度极低。
_DIGEST_TOPIC = [
    r"opinion", r"sentiment", r"social media", r"social network", r"weibo",
    r"microblog", r"twitter", r"reddit", r"rumou?r", r"fake news", r"misinformation",
    r"drift", r"concept drift", r"distribution shift", r"task shift",
    r"out-of-distribution", r"\bood\b", r"generaliz", r"generalisation",
    r"cross-domain", r"cross-platform", r"domain adaptation", r"transfer learning",
    r"attribution", r"explainab", r"credibility", r"cognitiv", r"perception",
    r"covert", r"stealth", r"implicit", r"calibrat", r"uncertainty",
]
_DIGEST_FILLER = [
    r"detect", r"defen[cs]e", r"robust", r"attack", r"adversarial", r"backdoor",
    r"survey", r"framework", r"model", r"network",
]


def _rank_for_digest(recs, cache):
    """按「与题目方向的贴近度」给精读候选重排（就地返回新list，不改 cache）。

    打分 = 落点词命中数 × 3 + 通用词命中数。
    为什么不用 queryplan.relevance2：那个分数把「检测/防御」与「舆情/漂移」等价看待，
    而实际上前者是安全文献的通用词、后者才决定本题方向。本题里两者都是 score 3，
    结果 16 篇 DDoS/后门检测压过了 6 篇舆情文献。精读要的不是"最相关"，
    而是**最能代表题目方向**的那几篇。
    """
    blob_all = " ".join([(cache.get("query") or ""),
                         (cache.get("query_plan") or {}).get("note") or ""]).lower()
    scored = []
    for p in recs or []:
        blob = ("%s %s" % (p.get("title") or "", (p.get("abstract") or "")[:600])).lower()
        top = sum(1 for k in _DIGEST_TOPIC if re.search(k, blob))
        fill = sum(1 for k in _DIGEST_FILLER if re.search(k, blob))
        # 题目自己也强调的词，加权
        bonus = 0
        for m in re.findall(r"[a-z]{5,}", blob_all):
            if m in blob:
                bonus += 1
        scored.append((-(top * 3 + min(fill, 3) + bonus), p))
    scored.sort(key=lambda x: x[0])
    return [p for _s, p in scored]


def _run_digest(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "精读分析需要 AI。" + _AI_HINT}
    recs = cache.get("records") or []
    if not recs:
        return {"status": "skip", "note": "没有检索结果，跳过精读"}
    top_n = max(1, min(8, int(opts.get("digest_n") or 3)))

    # V138 修：精读池**不能直接取 recs 前 N 条**。
    # recs 已按 (相关性, 被引, 年份) 排过，而同一相关性档位内**被引数是实际排序依据**，
    # 于是「被引很高但主题偏离」的文献会霸占精读位。
    # 实测后果（本题）：精读读到的是《BERT 仇恨言论检测》《BAIT 后门扫描》
    # 《IoT 网络攻击预测》，而真正对口的《Sentiment Drift Detection in Real Time Twitter》
    # 《Message Injection Attack on Rumor Detection》一篇没读到——精读结论因此答非所问。
    #
    # 修法：先按「与题目方向的语义贴近度」重排（覆盖检索式关键词 + 题目自身关键词），
    # 再从最贴近的开始取，而不是从被引最高的开始。
    ranked = _rank_for_digest(recs, cache)
    pool = [p for p in ranked if len((p.get("abstract") or "").strip()) >= 80]
    if len(pool) < top_n:
        for p in ranked:
            if len(pool) >= top_n:
                break
            if p in pool:
                continue
            a = _fetch_abs(p)
            if a:
                p["abstract"] = a
                pool.append(p)
    pool = pool[:top_n]
    if not pool:
        return {"status": "warn", "note": "前几篇文献都缺摘要且自动补齐失败，无法精读（可手动补摘要后重跑）"}
    parts, ok_n, fail_n, first_err = [], 0, 0, ""
    for i, p in enumerate(pool, 1):
        text = _abs_of(p)
        if len(text) < 100:
            continue
        chunk = ["### %d. %s（%s）" % (i, p.get("title") or "", p.get("year") or "—")]
        for kind in ("gap", "feasibility"):
            zh = "研究空白分析" if kind == "gap" else "可行性分析"
            try:
                reply = model.quick_ask(text[:12000],
                                        system=DIGEST_PROMPTS[kind] +
                                        " 回答用 Markdown；只依据给定文本，不引入文本之外的文献或数据。",
                                        max_tokens=1200, temperature=0.3)
                chunk.append("#### %s\n\n%s" % (zh, reply))
                ok_n += 1
            except Exception as e:
                chunk.append("#### %s\n\n（生成失败：%s）" % (zh, e))
                fail_n += 1
                first_err = first_err or str(e)
        parts.append("\n\n".join(chunk))
    if not ok_n:
        return {"status": "fail", "error": "精读分析全部失败：%s" % (first_err or "模型调用失败")}
    if not parts:
        return {"status": "fail", "error": "精读未产生任何结果"}
    # 汇总一句结论
    summary = ""
    try:
        summary = model.quick_ask("以下是多篇文献的空白分析与可行性分析，请汇总输出（Markdown）："
                                  "## 领域共识 → ## 尚未被覆盖的空白（按可信度排序）→ ## 本方向可行的切入点建议\n\n"
                                  + "\n\n".join(parts)[:14000],
                                  system="你是严谨的科研综述助手（中文），只依据给定材料，不编造文献。",
                                  max_tokens=1200, temperature=0.3)
    except Exception:
        pass
    cache["digest_md"] = "\n\n".join(parts)
    cache["digest_summary"] = summary
    note = "已精读 %d 篇（空白 + 可行性）" % len(parts)
    if fail_n:
        note += "，%d 次调用失败" % fail_n
    return {"status": "ok" if ok_n else "warn", "note": note,
            "detail": (summary or cache["digest_md"])[:4000]}


def _fetch_abs(p):
    """缺摘要时按 DOI 精确补齐（复用文献库的实现）。"""
    try:
        r = wb.rf_fetch_abstract(p.get("title") or "", p.get("link") or "")
        return r.get("abstract") if r.get("ok") else ""
    except Exception:
        return ""


def _run_socratic(by, opts, cache):
    """苏格拉底问询：题目合格性的**必要关卡**。"""
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai",
                "error": "苏格拉底问询需要 AI（这是题目合格性的必要关卡，不能用规则替代）。" + _AI_HINT}
    direction = cache.get("direction") or ""
    if not direction:
        return {"status": "fail", "error": "缺少研究方向，无法问询"}
    evidence = cache.get("digest_summary") or cache.get("digest_md") or ""
    try:
        _prof = store.load_profile_extra() or {}
    except Exception:
        _prof = {}
    _prof_md = "\n".join("%s：%s" % (k, v) for k, v in _prof.items()
                         if isinstance(v, str) and v.strip())[:600]
    body = ("研究方向（追问必须围绕该技术领域，不得偏到教育/政策/管理等其他领域）：%s\n\n%s\n\n"
            "调研与精读发现（空白/可行性）：\n%s"
            % (direction,
               ("个人研究画像：" + _prof_md) if _prof_md else "",
               evidence[:5000])).strip()
    # v1.15.2：鸭博士每次自动前置（与 paperflow._ai 同口径），覆盖选题链路
    r = wb.skill_run("socratic_idea",
                     builtin.prefix("yaboshi") + "\n\n" + builtin.prefix("topic-inquiry") + "\n\n" + body)
    if not r.get("ok"):
        return {"status": "fail", "error": r.get("error") or "问询生成失败"}
    cache["socratic_md"] = r.get("reply") or ""
    cache["socratic_input"] = body[:4000]
    qn = len(re.findall(r"^\s*(?:\d+[\.、)]|[①②③④⑤⑥⑦⑧⑨⑩]|[-*])\s*", cache["socratic_md"], re.M))
    return {"status": "ok", "note": "已生成苏格拉底追问（约 %d 条）——题目须逐条回应后才算合格" % max(qn, 1),
            "detail": cache["socratic_md"][:4000]}


_TOPIC_SYS = (
    "你是研究选题教练。用户给出研究方向、个人研究画像、文献调研/精读结论，以及一份苏格拉底式追问清单。"
    "请**逐条回答这些追问**，再据此收敛出最终论文题目，并自评合格性。"
    "合格标准：每条追问都有明确、具体、可检验的回应；题目一句话能说清「用什么方法解决什么问题、比谁好在哪」。"
    "**领域硬约束：题目必须落在「研究方向」所指的技术领域内（如其方向是 AI 安全/网络空间安全，"
    "则题目必须围绕安全技术的算法、模型、系统或实验验证）；严禁偏航到教育培训、人才培养、产业政策、"
    "管理思政等其他领域——除非研究方向本身就是该领域。若调研文献中出现其他领域的选题苗头，一律舍弃。**"
    "返回 STRICT JSON（无代码栅栏）："
    '{"qa":[{"q":"追问原文","a":"你的回应"}],'
    '"topic":"最终论文题目（中文，具体可检索）","topic_en":"English title",'
    '"hypothesis":"核心假设/命题（一句可检验的话）",'
    '"innovations":["创新点1","创新点2"],'
    '"gap_type":"工具缺口|证据缺口|理解缺口",'
    '"operational_def":"核心概念的操作性定义与度量方式",'
    '"feasibility":"可行性结论（数据/算力/时间）",'
    '"self_check":{"qualified":true,"missing":["仍未回应的点"],"reason":"判定理由"},'
    '"rationale":"为什么这个题目值得做（3 句内）"}。'
    "不编造文献与数据；无法确定处写【需核实】。"
)


def _run_topic(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "生成题目需要 AI。" + _AI_HINT}
    soc = cache.get("socratic_md") or ""
    if not soc:
        return {"status": "fail", "error": "尚未完成苏格拉底问询——按规则，未经问询的题目不合格，不能进入下一步"}
    # 注入用户研究画像，锚定题目领域（防止跑偏到教育/政策等其他领域）
    prof = {}
    try:
        prof = store.load_profile_extra() or {}
    except Exception:
        prof = {}
    prof_md = "\n".join("%s：%s" % (k, v) for k, v in prof.items()
                        if isinstance(v, str) and v.strip())[:800]
    body = ("研究方向（领域硬约束，题目不得偏出该技术领域）：%s\n\n%s\n\n调研与精读结论：\n%s\n\n苏格拉底追问清单：\n%s"
            % (cache.get("direction") or "",
               ("个人研究画像（优先贴合其中的技术积累）：" + prof_md) if prof_md else "",
               (cache.get("digest_summary") or cache.get("digest_md") or "")[:6000], soc[:6000]))
    try:
        raw = model.quick_ask(body,
                              system=builtin.prefix("yaboshi") + "\n\n"
                              + builtin.prefix("topic-inquiry") + "\n\n" + _TOPIC_SYS
                              + "\n\n【格式优先】只输出要求的 JSON，技能约束不得改变输出格式。",
                              max_tokens=2000, temperature=0.3,
                              timeout=300)  # 题目 JSON 较长，glm 等模型生成慢，放宽超时
        data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
    except Exception as e:
        return {"status": "fail", "error": "题目生成/解析失败（可重试）：%s" % e}
    sc = data.get("self_check") or {}
    qa = data.get("qa") or []
    qualified = bool(sc.get("qualified")) and bool(qa) and not (sc.get("missing") or [])
    topic = {
        "topic": (data.get("topic") or "").strip(),
        "topic_en": (data.get("topic_en") or "").strip(),
        "hypothesis": (data.get("hypothesis") or "").strip(),
        "innovations": [str(x).strip() for x in (data.get("innovations") or []) if str(x).strip()],
        "gap_type": (data.get("gap_type") or "").strip(),
        "operational_def": (data.get("operational_def") or "").strip(),
        "feasibility": (data.get("feasibility") or "").strip(),
        "rationale": (data.get("rationale") or "").strip(),
        "qa": [{"q": str(x.get("q", "")), "a": str(x.get("a", ""))} for x in qa if isinstance(x, dict)],
        "self_check": {"qualified": qualified, "missing": sc.get("missing") or [],
                       "reason": sc.get("reason") or ""},
        "qualified": qualified,
        "ts": _now(),
    }
    if not topic["topic"]:
        return {"status": "fail", "error": "AI 未给出题目，请重试"}
    cache["topic"] = topic
    if qualified:
        try:
            store.save_profile_extra({"innovations": "\n".join(topic["innovations"])[:1500],
                                      "direction_en": topic["topic_en"][:200]})
        except Exception:
            pass
        return {"status": "ok", "note": "已产出并通过问询的合格题目：%s" % topic["topic"],
                "detail": _topic_md(topic)}
    return {"status": "warn",
            "note": "已产出题目《%s》，但自评为**尚未完全合格**：%s" % (topic["topic"], topic["self_check"]["reason"]),
            "detail": _topic_md(topic)}


def _topic_md(t):
    if not t:
        return ""
    lines = ["## 候选题目", "", "**%s**" % t.get("topic"), ""]
    if t.get("topic_en"):
        lines += ["*%s*" % t["topic_en"], ""]
    lines += ["- 合格判定：**%s**（%s）" % ("合格 ✅" if t.get("qualified") else "待完善 ⚠️",
                                        t.get("self_check", {}).get("reason") or "—")]
    if t.get("hypothesis"):
        lines.append("- 核心假设：%s" % t["hypothesis"])
    if t.get("gap_type"):
        lines.append("- Gap 类型：%s" % t["gap_type"])
    if t.get("innovations"):
        lines += ["- 创新点："] + ["  - %s" % x for x in t["innovations"]]
    if t.get("operational_def"):
        lines.append("- 操作性定义：%s" % t["operational_def"])
    if t.get("feasibility"):
        lines.append("- 可行性：%s" % t["feasibility"])
    if t.get("rationale"):
        lines.append("- 选题理由：%s" % t["rationale"])
    miss = t.get("self_check", {}).get("missing") or []
    if miss:
        lines += ["", "**仍未回应（需补问）**："] + ["- %s" % x for x in miss]
    qa = t.get("qa") or []
    if qa:
        lines += ["", "## 苏格拉底问询与逐条回应（题目合格依据）", ""]
        for i, x in enumerate(qa, 1):
            lines += ["**Q%d. %s**" % (i, x.get("q")), "", "> %s" % x.get("a"), ""]
    return "\n".join(lines)


def review_payload(by, cache):
    """组装「论文选题审核」流程实例的标题与表单。

    自动送审（_run_review）与事后手动送审（submit_review）共用同一套组装与
    前置校验，避免两条路径的规则漂移。

    返回 (err, def_id, title, form)：err 非空表示不应送审，原因为 err。
    """
    t = cache.get("topic") or {}
    if not t.get("topic"):
        return "尚无合格题目，暂无可送审的内容", None, "", {}
    if not t.get("qualified"):
        return ("题目尚未通过苏格拉底问询（不合格）——按规则**不提交人工审核**，"
                "请先完成问询定题"), None, "", {}
    defn = next((d for d in bpm.def_list(by) if d.get("name") == "论文选题审核"), None)
    if not defn:
        return "找不到内置流程「论文选题审核」，请到「流程中心 → 流程设计」确认", None, "", {}
    recs = cache.get("records") or []
    evidence = "\n".join("- %s（%s）" % (p.get("title"), p.get("year") or "—")
                        for p in recs[:12] if p.get("title"))
    qa_txt = "\n".join("Q: %s\nA: %s" % (x.get("q"), x.get("a")) for x in (t.get("qa") or []))
    form = {
        "topic": t.get("topic"),
        "direction": cache.get("direction") or "",
        "hypothesis": t.get("hypothesis") or "",
        "innovations": "\n".join(t.get("innovations") or []),
        "feasibility": t.get("feasibility") or "",
        "socratic": qa_txt[:4000],
        "evidence": evidence,
    }
    return None, defn["id"], "选题审核：" + t["topic"], form


def submit_review(by, tid=None):
    """把当前（或指定）任务的「合格题目」提交到流程中心。

    用于「论文创作 → 提交人工审批」按钮：用户可随时补送审，不必重跑全流程。
    成功后就地回写 review_inst 并返回实例号，前端据此引导去「流程中心 → 我的待办」。
    """
    tid = (tid or "").strip() or tasks.cur(by)
    d = dict(_u(by, tid))
    cache = dict(d.get("cache") or {})
    err, def_id, title, form = review_payload(by, cache)
    if err:
        return {"ok": False, "error": err}
    r = bpm.wf_start(def_id, by, title=title, form=form,
                     business_key="TOPIC-" + time.strftime("%Y%m%d%H%M%S"))
    if not r.get("ok"):
        return {"ok": False, "error": r.get("error") or "提交审核失败"}
    inst = r.get("instance") or {}
    iid = inst.get("id") or ""
    # 回写实例号 + 环节状态，让界面上「⑤ 提交人工审核」显示为已完成
    cache["review_inst"] = iid
    st = d.get("stages") or {}
    st["review"] = {"status": "ok", "ts": _now(), "inst_id": iid,
                    "note": "已提交人工审核（流程实例 %s）——审核在「🔀 流程中心 → 我的待办」" % iid}
    d["stages"] = st
    d["cache"] = _slim_cache(cache)
    d["review_inst"] = iid
    d["ts"] = _now()
    _set_user(by, d, tid)
    try:
        runlog.step("⑤ 提交人工审核（流程中心）", "ok",
                    "已提交人工审核（流程实例 %s）" % iid)
    except Exception:
        pass
    # 流程实例的当前处理人（前端据此提示「谁需要审核」）
    handlers = []
    try:
        handlers = [x.get("name") for x in bpm.todo(by)] or []
    except Exception:
        pass
    return {"ok": True, "inst_id": iid, "title": title, "form": form,
            "def_name": "论文选题审核", "status": inst.get("status") or "running",
            "handlers": handlers, "task_id": tid,
            "note": "已提交人工审核（流程实例 %s）——请到「🔀 流程中心 → 我的待办」处理" % iid}


def _run_review(by, opts, cache):
    """把「合格题目」提交人工审核（BPM 流程中心）——**可选环节**：默认不送审，
    由用户在界面上主动勾选「提交人工审批」后才发起。"""
    err, def_id, title, form = review_payload(by, cache)
    if err:
        return {"status": "skip", "note": err}
    if not opts.get("auto_review"):
        return {"status": "skip", "note": "未勾选「提交人工审批」——按你的设置自动继续，不送审（可随时在流程中心手动发起）"}
    r = bpm.wf_start(def_id, by, title=title, form=form,
                     business_key="TOPIC-" + time.strftime("%Y%m%d%H%M"))
    if not r.get("ok"):
        return {"status": "fail", "error": r.get("error") or "提交审核失败"}
    iid = (r.get("instance") or {}).get("id")
    cache["review_inst"] = iid
    return {"status": "ok", "note": "已提交人工审核（流程实例 %s）——审核在「🔀 流程中心 → 我的待办」" % iid,
            "inst_id": iid}


_RUNNERS = {
    "direction": _run_direction, "search": _run_search, "collect": _run_collect,
    "matrix": _run_matrix, "digest": _run_digest, "socratic": _run_socratic,
    "topic": _run_topic, "review": _run_review,
}


# ================================================================ 编排
def _guide_map():
    """「写作向导」步骤 → 对应的选题链路环节（同一步骤可对应多个环节）。"""
    m = {}
    for s in STAGES:
        m.setdefault(s["step"], []).append(s["id"])
    return m


def _mark_guide(by, stages, tid=None):
    """把环节状态回写「写作向导」十步走（判定规则见 wb.guide_mark，与 paperflow 共用）。"""
    return wb.guide_mark(by, _guide_map(), stages, tid)


def run(by, opts=None):
    """跑全流程。

    opts: {topic, input_type, ask_when_topic, full, resume_text, query, sources, limit,
           collect_n, matrix_max, digest_n, folder_name, auto_review, only:[stage_id],
           force:bool, model:<profile_id>, task_id:<tid>, new_task:bool}

    输入类型（input_type）——这是「题目合格性」纪律的关键：
      · "direction"（默认）：topic 字段里填的是**研究方向**。必须走完整链路
        定方向 → 调研 → 精读 → **苏格拉底问询 → 生成合格题目**，问询环节不跳过。
      · "topic"：topic 字段里填的是**完整题目**。默认跳过问询定题；
        若 ask_when_topic=True，则仍执行「苏格拉底问询 → 生成合格题目」做合格性检验与收敛。

    full=True：题目产出合格后自动贯通「论文全流程」：
    苏格拉底问询（沿用选题问询，不重复）→ 实验 → 论文 → 盲审修改 → 查重 → Word 终稿 → 存入「我的论文」。"""
    opts = opts or {}
    only = [x for x in (opts.get("only") or []) if x in _STAGE_BY_ID]
    force = bool(opts.get("force"))
    full = bool(opts.get("full"))
    given_input = (opts.get("topic") or "").strip()
    input_type = (opts.get("input_type") or "").strip().lower()
    if input_type not in ("direction", "topic"):
        input_type = "topic" if given_input else "direction"
    _awt = opts.get("ask_when_topic")
    ask_on_topic = bool(_awt) and str(_awt).lower() not in ("0", "false", "none", "no", "off")
    if input_type == "direction":
        ask_on_topic = False          # 只给方向 → 一律走问询，用户无需选择
    is_direct_topic = (input_type == "topic")
    # 「题目已给定且不做问询」→ 这些环节跳过（仅此情形才允许跳过问询）
    skip_given = is_direct_topic and not ask_on_topic
    given_topic = given_input if is_direct_topic else ""

    # —— 归属任务档案：新建 or 复用当前 ——
    tid = (opts.get("task_id") or "").strip()
    if opts.get("new_task") or not tid:
        if opts.get("new_task") or not tasks.cur(by):
            tid = tasks.ensure(by, bootstrap_title=given_input[:80])
        else:
            tid = tasks.cur(by)
    if not tasks.get(by, tid):
        tid = tasks.ensure(by, bootstrap_title=given_input[:80]) or tid
    # —— 本轮模型：选中即切换全局激活模型（并记录到本任务）——
    _model_name = ""
    _model_id = str(opts.get("model") or "").strip()
    if _model_id.startswith("profile:"):      # 前端模型下拉的 id 形如 profile:pXXXX
        _model_id = _model_id.split(":", 1)[1]
    if _model_id:
        try:
            ok, res = model.activate_profile(_model_id)
            if ok:
                _model_name = res.get("profile_name") or res.get("model") or ""
        except Exception:
            pass
    _mm = model.status()
    _model_name = _model_name or _mm.get("profile_name") or _mm.get("model") or ""
    _meta = {"input_type": input_type, "model_id": _model_id, "model_name": _model_name}
    if given_input:
        _meta["title"] = given_input[:160]
    if input_type == "direction":
        _meta["direction"] = given_input[:300]
    try:
        tasks.patch(by, tid, _meta)
    except Exception:
        pass

    prev = _u(by, tid)
    stages = dict(prev.get("stages") or {})
    cache = dict(prev.get("cache") or {})
    # 直接给题目：不再自动定方向/送审，检索以题目为检索式（换题目则清空旧流程状态）
    #
    # V138 修：原来整个块被 `full and not only` 一起挡住，导致 opts["query"] 永远不赋值。
    # 于是走「重跑指定环节」（only=["search",...]）时，_run_search 拿到空检索式，
    # search 环节**必然skip** —— 「重跑指定环节」这个官方功能对检索环节实际是坏的。
    # 拆成两件事：换题目时清空状态仍要求 full（局部重跑不该清空别人的进度），
    # 但给检索式赋值必须无条件做。
    if is_direct_topic and given_topic:
        if full and not only:
            prev_t = prev.get("topic")
            prev_name = prev_t.get("topic") if isinstance(prev_t, dict) else (prev_t or "")
            if prev_name and given_topic != str(prev_name).strip():
                stages, cache = {}, {}
        cache["direction"] = cache.get("direction") or given_topic
        if not opts.get("query"):
            opts["query"] = given_topic
    # 只给方向：把方向交给「定方向」环节，并作为检索式兜底；**不清空、不跳过问询**
    if input_type == "direction" and given_input and not only:
        if not (opts.get("resume_text") or "").strip():
            opts["resume_text"] = given_input
        cache["direction"] = cache.get("direction") or given_input
        if not opts.get("query"):
            opts["query"] = given_input
    cache["direction"] = cache.get("direction") or prev.get("direction") or ""
    results = {}
    try:
        _planned = only or [x["id"] for x in STAGES
                            if force or (stages.get(x["id"]) or {}).get("status") != "ok"]
        runlog.begin("论文全流程" if full else "选题全流程",
                     title=cache.get("direction") or given_topic or "",
                     note="一键全流程" if not only else "重跑指定环节",
                     total=len(_planned), task_id=tid)
    except Exception:
        pass

    for sid in _STAGE_ORDER:
        if skip_given and full and sid in ("direction", "socratic", "topic", "review") and not only:
            results[sid] = stages[sid] = {"status": "skip", "ts": _now(),
                                          "note": "题目已由用户直接给定且未勾选「仍做苏格拉底问询」，本环节跳过"}
            continue
        st = _STAGE_BY_ID[sid]
        if only and sid not in only:
            results[sid] = stages.get(sid) or {"status": "todo"}
            continue
        # 已成功且非强制 → 跳过（支持「继续全流程」从断点续跑）
        if not force and not only and (stages.get(sid) or {}).get("status") == "ok":
            results[sid] = stages[sid]
            continue
        # 题目生成严格依赖苏格拉底问询：上游未完成时不再浪费一次 AI 调用
        if sid == "topic" and (stages.get("socratic") or {}).get("status") in ("blocked", "fail"):
            r = {"status": "blocked", "needs": "ai",
                 "error": "苏格拉底问询（④）未完成——按规则，未经问询的题目不合格，故不生成题目。"}
            r["ts"] = _now()
            results[sid] = r
            stages[sid] = r
            continue
        try:
            r = _RUNNERS[sid](by, opts, cache) or {"status": "fail", "error": "无返回"}
        except Exception as e:
            r = {"status": "fail", "error": "%s：%s" % (type(e).__name__, e)}
        try:
            runlog.step(st["name"], r.get("status") or "todo",
                        r.get("note") or r.get("error") or "")
        except Exception:
            pass
        # 把「模型不可用」类错误统一归类为 blocked（引导配置后从断点续跑，而非报成失败）
        if r.get("status") == "fail" and _KEYERR.search(str(r.get("error") or "")):
            r = {"status": "blocked", "needs": "ai",
                 "error": "模型暂不可用：%s" % str(r["error"])[:140],
                 "hint": _AI_HINT}
        r["ts"] = _now()
        results[sid] = r
        stages[sid] = r
        # 守门：题目环节没有（重新）产出合格题目时，清除残留旧题目，
        # 防止 review 环节拿历史旧题目「幽灵提交」人工审核
        if sid == "topic" and r.get("status") != "ok":
            cache.pop("topic", None)
        if r.get("status") == "blocked":
            # 后续 AI 环节也会 blocked，不必再逐个调用
            pass

    # —— full 模式：题目就绪后贯通「论文全流程」（实验→论文→盲审修改→查重→Word 终稿→入库） ——
    pf_result = None
    if full:
        t = cache.get("topic") or {}
        topic = given_topic or ""
        if not topic and isinstance(t, dict):
            # 题目 JSON 的 schema 里 `topic` 是中文、`topic_en` 才是英文。
            # 英文稿若沿用中文题目，写作环节会把整篇带成中文（实测：题目「基于拓扑深度漂移…」
            # → 初稿 236 字中文混在英文摘要里），所以 lang=en 时必须取英文题目。
            _lang = str(opts.get("lang") or "zh").strip().lower()
            if _lang.startswith("en"):
                topic = (t.get("topic_en") or "").strip()
            if not topic:
                topic = (t.get("topic") or "").strip()
        if not topic:
            results["paperflow"] = {"status": "blocked", "ts": _now(),
                                    "error": "未能获得合格题目（需先完成苏格拉底问询定题），无法贯通论文全流程"}
        else:
            try:
                import paperflow as _pf
                pf_opts = {"topic": topic, "force": force, "task_id": tid}
                # 把方向描述传给论文侧，供苏格拉底问询补足上下文（直定题目时尤其关键）
                if opts.get("resume_text"):
                    pf_opts["direction"] = str(opts["resume_text"]).strip()[:1500]
                # 本文不涉及实验（纯理论/综述等）：用户勾选或题目判定后跳过实验环节
                if opts.get("no_exp"):
                    pf_opts["no_exp"] = True
                # 论文语言（zh 中文 / en 英文，供英文会议如 IIHMSP 使用）
                if opts.get("lang"):
                    pf_opts["lang"] = str(opts["lang"]).strip()
                # 版式模板（zh/lncs/ieee/elsevier）——必须与语言一起透传，
                # 否则论文侧会按 lang=="en" 回落成 LNCS，选的刊白选。
                if opts.get("template"):
                    pf_opts["template"] = str(opts["template"]).strip()
                # 实验数据集（真实数据）——漏传的后果极严重：论文侧 `_selected_datasets`
                # 取不到 → `real=False` → 兜底退回**内置仿真脚本**（写死的「图增强双层信任 IDS」），
                # 产出一篇与本次题目无关、且与旧论文雷同的稿子。实测踩到（2026-10-14）。
                if opts.get("datasets"):
                    pf_opts["datasets"] = list(opts["datasets"])
                if not given_topic and isinstance(t, dict) and (t.get("qa") or []):
                    # 沿用选题阶段的逐条问询，避免对同一题目重复问询
                    pf_opts["inherit_qa"] = t.get("qa") or []
                    pf_opts["inherit_claims"] = t.get("innovations") or []
                if is_direct_topic and not ask_on_topic:
                    # 直定题目且未做问询：让论文侧自行完成问询（不得无问询直接成文）
                    pf_opts.pop("inherit_qa", None)
                pf_result = _pf.run(by, pf_opts)
                results["paperflow"] = {"status": "ok", "ts": _now(),
                                        "note": "论文全流程已贯通执行（阶段明细见论文阶段表）"}
            except Exception as e:
                pf_result = {"ok": False, "error": "论文全流程执行异常：%s" % str(e)[:200]}
                results["paperflow"] = {"status": "fail", "ts": _now(),
                                        "error": pf_result["error"]}

    data = {
        "stages": stages,
        "cache": _slim_cache(cache),
        "topic": cache.get("topic") or ({"topic": given_topic, "qualified": True}
                                        if given_topic else None) or prev.get("topic"),
        "direction": cache.get("direction") or "",
        "query": cache.get("query") or "",
        "review_inst": cache.get("review_inst") or "",
        "ts": _now(),
    }
    _set_user(by, data, tid)
    # 题目定稿后，把任务标题刷新为真正的论文题目（方向模式下初始标题是方向描述）
    try:
        _t = cache.get("topic") or {}
        if isinstance(_t, dict) and _t.get("topic"):
            tasks.patch(by, tid, {"title": str(_t["topic"])[:160],
                                  "title_en": str(_t.get("topic_en") or "")[:200]})
    except Exception:
        pass
    guide = _mark_guide(by, stages, tid)
    _st = state(by, tid)
    if not full:
        try:
            runlog.end(ok=True, note="选题流程结束：%d 个环节已完成" % len(
                [x for x in stages.values() if (x or {}).get("status") == "ok"]))
        except Exception:
            pass
    else:
        # —— 跑完归零：把该任务的**进度**清回「未开始（第一步）」——
        # 必须在 runlog 收尾**之前**做：前端是"看到 running 变 false 才去刷面板"的，
        # 归零若晚于收尾，页面会先读到旧进度、把"未开始"又画成上一轮的样子。
        # 只清进度、保留 cache（实验/文献等已产出知识），失败/受阻则保留现场便于排查。
        try:
            _pf_ok = (results.get("paperflow") or {}).get("status") == "ok"
            if _pf_ok and not _bad_stages(stages) and not _bad_stages(
                    (_pf._u(by, tid).get("stages") or {})):
                reset_progress(by, tid)   # 内含"跑完瘦身"（保留检索痕迹）+ 归零
        except Exception:
            pass
        # 全流程的收尾本应由 paperflow 负责；但 paperflow 提前返回（如题目缺失、
        # 阶段全就绪而直接 exit）时不会走到它的 runlog.end()，runlog 就会永远停在
        # running=True。此处兜底，否则超过 STALE_SEC 后前端误报「已中断」。
        try:
            runlog.finish_if_running(ok=True, note="论文全流程结束")
        except Exception:
            pass
    return {"ok": True, "stages": _st["stages"], "results": results,
            "topic": data["topic"], "direction": data["direction"],
            "review_inst": data["review_inst"], "guide_steps": guide,
            "paperflow": pf_result, "task_id": tid,
            "report_md": report_md(_st), "cache": _st["cache_counts"]}


def _slim_cache(cache):
    """落盘裁剪：records 只留前 40 条，长文本截断。"""
    out = dict(cache)
    recs = out.get("records") or []
    out["records"] = recs[:40]
    for k in ("matrix_md", "digest_md", "socratic_md"):
        if out.get(k) and len(out[k]) > 20000:
            out[k] = out[k][:20000]
    return out


# ================================================================ 跑完瘦身
# 用户口径：「选题链路」的缓存也在跑完时瘦身，但**保留检索痕迹**——
# 调研记录只留题名/年份/来源/链接等（去掉摘要正文），精读与对比矩阵压成简版开头。
# 这样记录页仍能看到"搜过什么、找到什么、读过什么"，而 json 不再随论文数量线性膨胀。
_PC_ARCHIVE_KEEP = ("direction", "query", "query_en", "query_plan", "folder_id", "folder_name")
_PC_REC_KEEP = ("title", "year", "venue", "source", "citations", "link", "doi")
_PC_TEXT_CAP = {"digest_summary": 3000, "socratic_md": 1500, "matrix_md": 1200, "digest_md": 800}
_PC_LOCAL_TEXT = ("folder_id", "folder_name", "query", "query_en", "direction")


def _archive_cache(cache):
    """跑完瘦身的选题链路缓存（保留检索痕迹的简版）。"""
    src = cache or {}
    out = {k: src[k] for k in _PC_ARCHIVE_KEEP if k in src and src[k] not in (None, "", [], {})}
    recs = src.get("records") or []
    if recs:
        out["records"] = [{k: r.get(k) for k in _PC_REC_KEEP
                           if isinstance(r, dict) and r.get(k) not in (None, "")}
                          for r in recs if isinstance(r, dict)]
        out["records_n"] = len(out["records"])
        out["records_note"] = ("跑完已瘦身：保留题名/年份/来源/链接等检索痕迹，"
                               "移除摘要正文（论文数字与参考文献以终稿为准）")
    for k, cap in _PC_TEXT_CAP.items():
        v = src.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v[:cap] + ("\n\n…（跑完已瘦身，仅保留开头；完整内容见论文终稿）"
                                if len(v) > cap else "")
    for k in ("topic", "review_inst", "ts"):
        if k in src and src[k] not in (None, "", [], {}):
            out[k] = src[k]
    out["archived_at"] = _now()
    return out


_STATUS_ICON = {"ok": "✅", "warn": "⚠️", "blocked": "⛔", "fail": "❌", "skip": "⏭️", "todo": "·"}


def report_md(st):
    """把流程状态渲染成 Markdown 报告单。"""
    lines = ["# 全流程报告", "", "> 交付规则：**只有经过苏格拉底问询并逐条回应的题目才合格**，合格后才提交人工审核。", "",
             "| 环节 | 状态 | 说明 |", "|---|---|---|"]
    for s in st.get("stages") or []:
        icon = _STATUS_ICON.get(s.get("status"), "·")
        txt = s.get("note") or s.get("error") or ""
        lines.append("| %s | %s %s | %s |" % (s.get("name"), icon, s.get("status"), txt[:160]))
    if st.get("direction"):
        lines += ["", "**研究方向**：%s" % st["direction"]]
    if st.get("query"):
        lines += ["", "**检索式**：%s" % st["query"]]
    qe = (st.get("cache") or {}).get("query_en") or []
    if qe:
        # V138：记录页要能看见「中文题目被规划成了哪些英文检索式」——
        # 这是判断检索质量的第一手依据，出问题时不用再去猜源在哪。
        lines += ["", "**英文检索式（自动规划）**："]
        lines += ["%d. `%s`" % (i, q) for i, q in enumerate(qe, 1)]
    t = st.get("topic")
    if t:
        lines += ["", _topic_md(t)]
    if st.get("review_inst"):
        lines += ["", "**人工审核**：已提交，流程实例 `%s`（在「🔀 流程中心 → 我的待办」处理）" % st["review_inst"]]
    blocked = [s for s in (st.get("stages") or []) if s.get("status") == "blocked"]
    if blocked:
        lines += ["", "## 如何继续", "",
                  "以下环节需要 AI，配置模型后点「⚡ 一键全流程 / 继续全流程」即可**从断点续跑**"
                  "（前面已完成的环节不会重跑）：", ""] + ["- %s" % s["name"] for s in blocked]
        lines += ["", "> 不需要 AI 的环节（文献检索 / 收录文献库 / 对比矩阵 / 提交审核）已照常完成，无需重跑。"]
    return "\n".join(lines)


def records_md(by, tid=None):
    """把选题链路的**运行记录**（方向 / 调研 / 精读 / 问询定题）渲染成 Markdown，
    供「文献检索 / 论文精读」页的「查看运行记录」按钮展示，让成果在对应模块可见。
    tid 指定历史任务时展示该任务当年的记录（不传则当前任务）。"""
    st = state(by, tid)
    u = _u(by, tid)
    cache = u.get("cache") or {}
    stages = {s.get("id"): s for s in (st.get("stages") or [])}
    lines = ["# 选题链路运行记录", ""]
    _tk = tasks.get(by, st.get("task_id") or tid)
    if _tk:
        lines += ["> **任务**：%s ｜ 类型：%s ｜ 创建：%s ｜ 状态：%s%s"
                  % (_tk.get("title") or "（未命名）",
                     "研究方向" if _tk.get("input_type") == "direction" else "完整题目",
                     _tk.get("created") or "—", _tk.get("status_label") or "—",
                     ("　｜　盲审得分：%s" % _tk.get("score")) if _tk.get("score") else ""), ""]

    def sec(title):
        lines.extend(["", "## %s" % title, ""])

    # ① 方向
    d = st.get("direction") or ""
    if d:
        sec("① 研究方向")
        lines.append(d)
        dd = (stages.get("direction") or {}).get("detail") or ""
        if dd:
            lines.append(dd)
    # ② 文献调研
    q = st.get("query") or ""
    if q or (stages.get("search") or {}).get("note"):
        sec("② 文献调研")
        if q:
            lines.append("**检索式**：%s" % q)
        lines.append((stages.get("search") or {}).get("note") or "")
        lines.append("**收录**：" + ((stages.get("collect") or {}).get("note") or "（未收录）"))
    # ③ 精读
    dm = cache.get("digest_md") or (stages.get("digest") or {}).get("detail") or ""
    if dm:
        sec("③ 创新点与可行性（精读分析）")
        lines.append(dm[:6000])
    # ④ 问询定题
    sm = cache.get("socratic_md") or (stages.get("socratic") or {}).get("detail") or ""
    if sm:
        sec("④ 苏格拉底问询")
        lines.append(sm[:6000])
    t = st.get("topic")
    if t:
        sec("⑤ 定稿题目")
        lines.append(_topic_md(t))
    if len(lines) <= 2:
        lines.append("> 还没有选题链路运行记录。到「论文创作」页填题目或方向，点「开始全流程」即可生成。")
    return "\n".join(lines)
