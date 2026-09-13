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
import team_store as store

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = os.path.abspath(os.path.join(_HERE, "..", "data"))
_OUT_DIR = os.path.join(_DATA_DIR, "paperflow")
_FILE = os.path.join(_DATA_DIR, "paperflow.json")
_LOCK = threading.Lock()

_VENV_PY = r"C:\Users\11578\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
REVIEW_MAX_ROUNDS = 3
REVIEW_PASS_SCORE = 7.5
# 阶段墙钟护栏：AI 服务异常时（如慢速滴流响应躲过单次超时），整阶段到时即止，保留已完成部分
REVISE_DEADLINE_SEC = 30 * 60
REVIEW_DEADLINE_SEC = 20 * 60

STAGES = [
    {"id": "socratic", "name": "苏格拉底问询（题目合格性）", "step": "s3"},
    {"id": "exp_plan", "name": "实验方案设计", "step": "s5"},
    {"id": "exp_script", "name": "生成自动化实验脚本", "step": "s5"},
    {"id": "exp_run", "name": "本地训练与评估", "step": "s5"},
    {"id": "exp_analyze", "name": "结果分析", "step": "s5"},
    {"id": "assets", "name": "图表与参考文献", "step": "s5"},
    {"id": "paper_gen", "name": "论文初稿生成", "step": "s6"},
    {"id": "review", "name": "模拟盲审", "step": "s6"},
    {"id": "revise", "name": "按意见修改", "step": "s6"},
    {"id": "dedup", "name": "查重与改写（对照文献语料）", "step": "s6"},
    {"id": "final", "name": "终稿导出（Word）", "step": "s6"},
    {"id": "deposit", "name": "存入「我的论文」", "step": "s6"},
]
_STAGE_BY_ID = {s["id"]: s for s in STAGES}
_STAGE_ORDER = [s["id"] for s in STAGES]

_EMPTY = {"users": {}}


# ================================================================ IO
def _load():
    if os.path.isfile(_FILE):
        try:
            with open(_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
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
    os.replace(tmp, _FILE)


def _mutate(fn):
    with _LOCK:
        obj = _load()
        new = fn(obj)
        if new is not None:
            _save(new)


def _u(by):
    return (_load().get("users") or {}).get(by or "", {})


def _set_user(by, data):
    def fn(obj):
        obj.setdefault("users", {})[by] = data
        return obj
    _mutate(fn)


def state(by):
    u = _u(by)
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
            # —— 实验详情（供「实验设计」面板可视化，v1.11.0）——
            "experiment": experiment_state(by)}


def experiment_state(by):
    """把实验全链路（方案/脚本/执行/分析/结果/图表）结构化暴露，供前端「实验设计」面板展示。
    让用户能具体看懂：实验为什么这样设计、数据怎么生成、模型怎么构建、协议怎么对照、结果怎么得到。"""
    u = _u(by)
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
    sp = os.path.join(_OUT_DIR, "exp_uav_ids.py")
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


def reset(by):
    def fn(obj):
        obj.setdefault("users", {})[by] = {}
        return obj
    _mutate(fn)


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


def _ai(question, system=None, max_tokens=3000, temperature=0.3, skill=None):
    """所有 AI 调用统一入口：skill=内置技能 id（可传列表）时，内置思考方向强制前置（不可关闭）。"""
    ids = [skill] if isinstance(skill, str) else list(skill or [])
    if ids:
        head = "\n\n".join(builtin.prefix(i) for i in ids)
        system = head + "\n\n" + (system or "")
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


def _write_out(name, text):
    os.makedirs(_OUT_DIR, exist_ok=True)
    p = os.path.join(_OUT_DIR, name)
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
    return {"status": "ok", "note": "问询 %d 条并逐条回应，自评合格；校正题目：%s"
            % (len(qa), cache["refined_topic"]),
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


def _run_exp_plan(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "实验方案需要 AI。" }
    topic = cache.get("refined_topic") or cache.get("topic") or opts.get("topic") or ""
    qa = cache.get("socratic_qa") or []
    if not qa:
        return {"status": "fail", "error": "缺少问询结论，请先完成苏格拉底问询"}
    body = ("题目：%s\n\n问询关键结论：\n%s\n\n画像：\n%s"
            % (topic, "\n".join("Q:%s A:%s" % (x["q"][:80], x["a"][:120]) for x in qa[:8]),
               _profile_md() or "（无）"))
    raw = _ai(body, system=_EXP_SYS, max_tokens=1800, skill="no-placeholder-plan")
    try:
        data = _parse_json(raw)
    except ValueError:
        raw = _ai(body + "\n\n注意：只输出一个合法 STRICT JSON 对象，不要任何解释文字。",
                  system=_EXP_SYS, max_tokens=1800, skill="no-placeholder-plan")
        data = _parse_json(raw)
    cache["exp_plan"] = data
    return {"status": "ok", "note": "实验方案已生成（%d 基线 / %d 消融 / 种子 %s）"
            % (len(data.get("baselines") or []), len(data.get("ablations") or []),
               data.get("seeds") or "?"),
            "detail": json.dumps(data, ensure_ascii=False)[:1500]}


# ================================================================ ③ 生成实验脚本
_SCRIPT_SYS = (
    "你是资深机器学习工程师。按实验方案写**一个自包含的 Python 脚本**（仅用 numpy/scikit-learn/标准库）："
    "1) 严格按方案生成可复现仿真数据（固定种子；特征、攻击/扰动注入、类不平衡与噪声按方案说明）；"
    "2) 严格按方案实现模型组件、基线与消融；"
    "3) 3 个随机种子取均值±std；"
    "4) 输出方案中规定的指标，**写入 results.json**（结构：{seeds:[…], per_seed:[…], aggregate:{…}, "
    "runtime_sec:…}，aggregate 中每个指标为 {mean:…, std:…}），绝对路径见下；"
    "5) 总运行时间 < 8 分钟；不得打印或依赖网络。只输出代码，不要解释。"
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


def _fallback_script(topic):
    """按题目匹配内置兜底实验：基准/泄漏/再评估类 → 泄漏对照实验；其余 → 双层信任 IDS。"""
    t = topic or ""
    if re.search(r"泄漏|泄露|leak|基准|benchmark|再评估|再评价|评测|评估协议|复现", t, re.I):
        return _FALLBACK_LEAK
    return _FALLBACK_HEAD


def _run_exp_script(by, opts, cache):
    if not model.status()["ok"]:
        return {"status": "blocked", "needs": "ai", "error": "脚本生成需要 AI。"}
    plan = cache.get("exp_plan") or {}
    topic = cache.get("refined_topic") or cache.get("topic") or ""
    results_path = os.path.join(_OUT_DIR, "results.json")
    os.makedirs(_OUT_DIR, exist_ok=True)
    body = ("题目：%s\n实验方案：%s\nresults.json 请写到：%s\n"
            % (topic, json.dumps(plan, ensure_ascii=False)[:1800], results_path))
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
    sp = _write_out("exp_uav_ids.py", source)
    chk = subprocess.run([_VENV_PY, "-m", "py_compile", sp], capture_output=True, text=True, timeout=60)
    if chk.returncode != 0:
        # 一次修复机会：把报错喂回 AI
        try:
            fix = _ai("以下脚本有语法错误，请修复后只输出完整代码：\n错误：%s\n脚本：%s"
                      % (chk.stderr[:600], source[:7000]), system=_SCRIPT_SYS, max_tokens=4000,
                      skill="root-cause-first")
            code = re.sub(r"^```[a-z]*\n?", "", fix.strip()).rstrip("`").strip()
            sp = _write_out("exp_uav_ids.py", code)
            chk = subprocess.run([_VENV_PY, "-m", "py_compile", sp], capture_output=True, text=True, timeout=60)
            if chk.returncode == 0:
                source = code
        except Exception:
            pass
        if chk.returncode != 0:
            _write_out("exp_uav_ids.py", _fallback_script(topic))
            cache["script_source"] = "fallback"
            return {"status": "ok", "note": "AI 脚本未通过语法检查，已回退内置实验脚本（结果同样真实）",
                    "detail": chk.stderr[:300]}
    cache["script_source"] = "ai"
    return {"status": "ok", "note": "实验脚本已生成并通过语法检查",
            "detail": "脚本行数：%d" % source.count("\n")}


# ================================================================ ④ 本地训练
def _run_exp_run(by, opts, cache):
    results_path = os.path.join(_OUT_DIR, "results.json")
    sp = os.path.join(_OUT_DIR, "exp_uav_ids.py")
    fb = _fallback_script(cache.get("refined_topic") or cache.get("topic"))
    if cache.get("script_source") != "ai" or not os.path.isfile(sp):
        # 非 AI 脚本（或缺失）→ 始终用按题目匹配的内置脚本，避免旧文件残留
        _write_out("exp_uav_ids.py", fb)
        cache["script_source"] = "fallback"
    t0 = time.time()
    try:
        r = subprocess.run([_VENV_PY, sp, results_path], capture_output=True, text=True,
                           timeout=900, cwd=_OUT_DIR)
    except subprocess.TimeoutExpired:
        return {"status": "fail", "error": "实验超时（>15min），已中止"}
    out = (r.stdout or "")[-800:]
    if r.returncode != 0:
        # 一次自修复：把报错回喂 AI；仍失败 → 内置脚本兜底
        if cache.get("script_source") == "ai" and model.status()["ok"]:
            try:
                fix = _ai("脚本运行报错，请修复后只输出完整代码：\n%s\n当前脚本：\n%s"
                          % ((r.stderr or "")[:800], open(sp, encoding="utf-8").read()[:7000]),
                          system=_SCRIPT_SYS, max_tokens=4000, skill="root-cause-first")
                code = re.sub(r"^```[a-z]*\n?", "", fix.strip()).rstrip("`").strip()
                sp2 = _write_out("exp_uav_ids.py", code)
                r2 = subprocess.run([_VENV_PY, sp2, results_path], capture_output=True, text=True,
                                    timeout=900, cwd=_OUT_DIR)
                if r2.returncode == 0:
                    out = (r2.stdout or "")[-800:]
                else:
                    raise RuntimeError(r2.stderr[:300])
            except Exception:
                _write_out("exp_uav_ids.py", fb)
                cache["script_source"] = "fallback"
                r = subprocess.run([_VENV_PY, sp, results_path], capture_output=True, text=True,
                                   timeout=900, cwd=_OUT_DIR)
                out = (r.stdout or "")[-800:]
        else:
            _write_out("exp_uav_ids.py", fb)
            cache["script_source"] = "fallback"
            r = subprocess.run([_VENV_PY, sp, results_path], capture_output=True, text=True,
                               timeout=900, cwd=_OUT_DIR)
            out = (r.stdout or "")[-800:]
    if not os.path.isfile(results_path):
        return {"status": "fail", "error": "实验未产生 results.json：%s" % (r.stderr or "")[:200]}
    with open(results_path, "r", encoding="utf-8") as f:
        res = json.load(f)
    # 校验：结果里出现 N/A（脚本内部异常被吞）→ 视为失败，自动切兜底脚本重跑
    if _results_invalid(res):
        _write_out("exp_uav_ids.py", fb)
        cache["script_source"] = "fallback"
        r = subprocess.run([_VENV_PY, sp, results_path], capture_output=True, text=True,
                           timeout=900, cwd=_OUT_DIR)
        if not os.path.isfile(results_path):
            return {"status": "fail", "error": "兜底脚本也未产出结果：%s" % (r.stderr or "")[:200]}
        with open(results_path, "r", encoding="utf-8") as f:
            res = json.load(f)
        if _results_invalid(res):
            return {"status": "fail", "error": "兜底脚本结果仍无效（N/A）"}
    cache["results"] = res
    return {"status": "ok", "note": "训练完成（%.0fs，%d 种子；脚本：%s）"
            % (time.time() - t0, len(res.get("seeds") or ["?"]),
               "AI 生成" if cache.get("script_source") == "ai" else "内置兜底"),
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
    body = ("题目：%s\n\n实验方案：%s\n\n真实实验结果（results.json）：\n%s\n\n"
            "请写 400–600 字结果分析：1) 主结果与基线（%s）/消融（%s）对比，说明 %s 各自的贡献；"
            "2) 若结果包含协议对照（如泄漏 vs 修正）或特殊机制指标，用数字说明其意义；"
            "3) 局限（仿真数据、单机规模等，只列方案与数据确有的局限）。"
            "只依据给定数字，不得编造。"
            % (cache.get("refined_topic") or "", json.dumps(plan, ensure_ascii=False)[:1200],
               json.dumps(res.get("aggregate") or res, ensure_ascii=False)[:2500],
               baselines, ablations, comps))
    reply = _ai(body, system="你是论文实验分析撰写者，只依据真实数据，输出 Markdown。", skill="evidence-first",
                max_tokens=1500)
    cache["analysis_md"] = reply
    return {"status": "ok", "note": "结果分析完成（%d 字）" % len(reply), "detail": reply[:600]}


# ================================================================ ⑤b 图表与参考文献
def _run_assets(by, opts, cache):
    """从真实结果出图（matplotlib/300dpi）+ 从文献库取真实参考文献，供论文引用与终稿版式使用。"""
    res = cache.get("results")
    no_exp = bool(opts.get("no_exp")) or (not _needs_experiment(
        cache.get("refined_topic") or cache.get("topic") or "", cache.get("key_claims") or []))
    figs = []
    if res:
        try:
            figs = papertpl.figures(res, os.path.join(_OUT_DIR, "figures"))
        except Exception as e:
            cache["fig_error"] = str(e)[:200]
    rl = []
    try:
        rl = papertpl.refs(by, limit=20)
    except Exception as e:
        cache["ref_error"] = str(e)[:200]
    cache["figures"] = figs
    cache["refs"] = rl
    if not figs and not rl:
        return {"status": "warn",
                "note": "未能生成图或参考文献（出图依赖 matplotlib；参考文献依赖文献库/调研记录）"}
    note = "已生成 %d 张结果图（300dpi，由 results.json 驱动脚本渲染）与 %d 条可引用文献（来自文献库/调研记录）" % (len(figs), len(rl))
    if not figs:
        note = ("本文无需实验，跳过出图；已取 %d 条可引用文献" % len(rl)) if no_exp else \
               ("出图失败：" + str(cache.get("fig_error") or "")[:80])
    if not rl:
        note += "；文献库与调研记录为空，参考文献将只保留文中已列条目"
    return {"status": "ok", "note": note,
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
    parts, ok_n = [], 0
    plan = cache.get("exp_plan") or {}
    figs = cache.get("figures") or []
    rl = cache.get("refs") or []
    fig_txt = "\n".join("- %s（图片文件名 %s）" % (f["caption"], os.path.basename(f["path"]))
                        for f in figs) or "（无）"
    ref_txt = "\n".join(rl) or "（无可用文献，参考文献节可留待作者补充）"
    ctx = ("题目：%s\n\n问询结论：\n%s\n\n实验方案：%s\n\n真实实验结果（唯一允许引用的数字来源）：\n%s\n\n"
           "结果分析（可复用其表述）：\n%s\n\n个人画像：\n%s\n\n"
           "可用插图（正文必须按编号引用，如「如图1所示」，并在引用处插入一行 ![](图片文件名)）：\n%s\n\n"
           "可引用文献（用 [编号] 引用，**不得编造清单之外的参考文献**；参考文献节只列这些条目）：\n%s"
           % (topic,
              "\n".join("Q:%s A:%s" % (x["q"][:60], x["a"][:100]) for x in qa[:6]),
              json.dumps(plan, ensure_ascii=False)[:1200],
              json.dumps(res.get("aggregate") or {}, ensure_ascii=False)[:1800],
              analysis[:1500], _profile_md() or "（无）", fig_txt, ref_txt))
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
                        "清单里没有的文献一律不许出现）。输出 Markdown。"
                        % (ctx, ask, inst), system=sysp,
                        skill=["evidence-first", "refs-traceable", "discipline-routing"],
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
    p = _write_out("paper_draft.md", md)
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
                        system="你是期刊/会议盲审专家，直接给评审意见，输出 Markdown。", skill="adversarial-review",
                        max_tokens=1500)
            m = re.search(r"(?:总评分|评分)[^\d]{0,6}(\d+(?:\.\d+)?)", reply)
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
                                       for r in reviews))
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
                      skill="adversarial-review")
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
    _write_out("paper_round%d.md" % (meta.get("round", 1)), new_md)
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


def _md_to_docx(md, docx_path):
    """优先进程内转换；python-docx 不可用时用 venv 子进程兜底。"""
    try:
        from docx import Document  # noqa: F401
        builder = None
    except Exception:
        builder = os.path.join(_HERE, "_docx_build.py")
        with open(builder, "w", encoding="utf-8") as f:
            f.write(_DOCX_BUILDER)
    if builder:
        md_tmp = os.path.join(_OUT_DIR, "_docx_src.md")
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


def _run_final(by, opts, cache):
    md = cache.get("paper_md") or ""
    if not md:
        return {"status": "fail", "error": "没有终稿可导出"}
    # —— 内置门禁（artifact-hygiene）：交付前确定性清理正文污染 ——
    md, hyg_stat = builtin.sanitize_md(md)
    # —— 资产补齐：缺图注则补入实验节，参考文献节替换为真实条目 ——
    figs = cache.get("figures") or []
    rl = cache.get("refs") or []
    tbl = papertpl.main_table(cache.get("results"))
    md = papertpl.normalize(md, figs, rl, tbl)
    md, hyg2 = builtin.sanitize_md(md)
    cache["paper_md"] = md
    cache["sanitize_stat"] = hyg_stat
    p_md = _write_out("paper_final.md", md)
    # —— 期刊版式导出（A4/页边距/字体/编号/图表/参考文献）——
    docx_path = ""
    fmt = {}
    try:
        docx_path = os.path.join(_OUT_DIR, "paper_final.docx")
        lang = (opts.get("lang") or "zh").strip().lower()
        _, stats = papertpl.build(md, docx_path, cache.get("results"), figs, rl, lang=lang)
        fmt = papertpl.check(docx_path, md, figs, rl)
        cache["format_report"] = fmt
        cache["format_stats"] = stats
        _write_out("format_report.json", json.dumps(fmt, ensure_ascii=False, indent=1))
    except Exception as e:
        docx_path = ""
        cache["docx_error"] = str(e)[:200]
    # —— 内置门禁：卫生 + 数字溯源 + 引用可溯源 + 图表可溯源（写进报告，供「我的论文」与工作台查看）——
    gate = builtin.gate_report(md, cache.get("results") or {}, refs=rl, figures=figs)
    cache["gate_report"] = gate
    _write_out("gate_report.json", json.dumps(gate, ensure_ascii=False, indent=1))
    cache["final_outputs"] = {"md": p_md, "docx": docx_path}
    hyg, num = gate["hygiene"], gate["numbers"]
    rf, fg = gate.get("refs") or {}, gate.get("figures") or {}
    f_ok = (fmt.get("ok") if fmt else False)
    note = "终稿已导出：%s%s｜卫生：%s｜数字溯源：%s｜引用：%s｜图表：%s｜期刊版式：%s" % (
        os.path.basename(p_md), (" + " + os.path.basename(docx_path)) if docx_path else "",
        hyg["note"], num["note"], rf.get("note", ""), fg.get("note", ""),
        ("✅ %d 图 / %d 表 / %d 条参考文献" % ((fmt.get("stats") or {}).get("pictures", 0),
                                            (fmt.get("stats") or {}).get("tables", 0),
                                            (fmt.get("stats") or {}).get("refs", 0)))
        if f_ok else ("⚠ " + "；".join((fmt.get("issues") or [])[:2]) if fmt else "未生成"))
    return {"status": "ok", "note": note,
            "detail": "字数：%d；评审轮次：%d；清理：去栅栏 %d / 去回显 %d / 合并重复标题 %d；"
                      "版式自检：图 %d / 表 %d / 参考文献 %d 条"
            % (len(md), len(cache.get("review_history") or []),
               hyg_stat.get("removed_fences", 0), hyg_stat.get("removed_echoes", 0),
               hyg_stat.get("dedup_titles", 0),
               (fmt.get("stats") or {}).get("pictures", 0),
               (fmt.get("stats") or {}).get("tables", 0),
               (fmt.get("stats") or {}).get("refs", 0)),
            "gate": gate, "format": fmt}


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
            _write_out("paper_dedup.md", md)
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
    title = (cache.get("refined_topic") or cache.get("topic") or "未命名论文").strip()
    r = wb.mp_add(by, {"title": title, "ptype": "期刊论文", "status": "writing"})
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
    """opts: {topic, only:[...], force:bool, max_rounds:int, inherit_qa:[...], inherit_claims:[...]}
    review→revise 循环：未达标则 revise 后再次 review，直到达标或轮次上限；
    达标/达上限后：查重改写 → 终稿导出（Word）→ 存入「我的论文」。"""
    opts = opts or {}
    only = [x for x in (opts.get("only") or []) if x in _RUNNERS]
    force = bool(opts.get("force"))
    max_rounds = int(opts.get("max_rounds") or REVIEW_MAX_ROUNDS)
    prev = _u(by)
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
    results = {}
    try:
        _planned = only or [x for x in _STAGE_ORDER
                            if force or (stages.get(x) or {}).get("status") != "ok"]
        runlog.begin("论文全流程",
                     title=cache.get("refined_topic") or cache.get("topic") or new_topic or "",
                     total=len(_planned))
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

    # 落盘
    outs = {}
    for k in ("paper_draft.md", "paper_dedup.md", "paper_final.md", "paper_final.docx"):
        p = os.path.join(_OUT_DIR, k)
        if os.path.isfile(p):
            outs[k] = p
    data = {"stages": stages, "cache": _slim(cache), "topic": cache.get("refined_topic")
            or cache.get("topic") or "", "round": cache.get("round") or 0,
            "scores": [(h["meta"].get("avg")) for h in (cache.get("review_history") or [])],
            "outputs": outs, "done": bool((cache.get("meta_review") or {}).get("pass")),
            "ts": _now()}
    _set_user(by, data)
    try:
        dep = (stages.get("deposit") or {})
        runlog.end(ok=(dep.get("status") == "ok"), note=dep.get("note") or "论文全流程结束",
                   outputs={k: os.path.basename(v) for k, v in outs.items()})
    except Exception:
        pass
    return {"ok": True, "stages": state(by)["stages"], "topic": data["topic"],
            "round": data["round"], "scores": data["scores"], "outputs": outs,
            "done": data["done"], "report_md": report_md(state(by))}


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
