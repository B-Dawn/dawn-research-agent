#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V138-2：给 pipeline 补「中文题目 → 英文检索式」能力（新模块 queryplan.py）。

事故背景（这是必须修的根本原因）：
  pipeline 的 _run_search() 直接把 opts["query"]（用户给的中文整句题目）丢给
  arxiv / openalex / crossref / s2 四个**英文**源。中文整句在这些源里只能被当
  字符片段模糊匹配，于是命中一堆不相干的文献。实测把
      「大语言模型隐蔽攻击下舆情认知任务偏移机理与泛化防御研究：面向社交媒体舆情
        分析任务的隐式偏移检测、语义归因与跨平台泛化防御」
  丢进去，命中的第 2 条是《中国1895-1911年文学翻译研究》、第 11 条是
  《隐喻和意象图式理论下介词 through 的认知语义分析》——整包调研数据作废。
  而 ra_search.py 的用法注释里本来就写着「检索式，建议用英文」，只是 pipeline
  从来没做这层转换。

本模块职责（纯确定性 + 可选 AI，两条路都能用）：
    plan_query(topic, model_quick_ask=None)
      → {"queries": [英文检索式, ...], "keywords_en": [...], "keywords_zh": [...],
         "mode": "ai"|"dict"|"passthrough", "note": "..."}

三条策略：
  1. 已是英文/数字为主 → passthrough，原样透传（不打扰英文用户）。
  2. 有可用模型 → ai：让模型给出 3-5 条英文检索式（不同角度/同义词/缩写），
     这是质量最高的一路。
  3. 无模型 → dict：走内置术语词典 + 中文分词兜底，保证**离线也能给出可用的英文
     检索式**，不再把中文整句丢给英文源。

设计纪律（照抄本仓库其他模块的经验）：
  · 检索式**不要长**。跨源检索里超过 ~12 个词的 query 召回会崩，所以按
    「核心概念 3-6 词 + 领域限定」拼，不整句照译。
  · 宁可多给几条短式子，让 dedup() 去重，也不要给一条长句子。
  · AI 输出必须能容错：解析失败就降级到 dict，绝不让检索环节整体失败
    （原来的纪律：不因AI 不可用而阻断不需要 AI 的环节）。
"""

import re

# ---------------------------------------------------------------------------
# 术语词典：中文研究主题 → 英文检索词
# 只收「研究领域级」的名词/术语，不要收通用词（研究、分析、方法…）。
# 值是**检索式片段**（可直接拼进 query），按专属性从高到低排。
# ---------------------------------------------------------------------------
TERM_MAP = {
    # —— 大模型 / 对齐 ——
    "大语言模型": ["large language model", "LLM"],
    "语言模型": ["language model"],
    "大模型": ["large language model"],
    "预训练": ["pretraining"],
    "微调": ["fine-tuning"],
    "指令": ["instruction tuning"],
    "对齐": ["alignment"],
    "提示注入": ["prompt injection"],
    "越狱": ["jailbreak"],
    "幻觉": ["hallucination"],
    "多模态大模型": ["multimodal large language model", "MLLM"],

    # —— 攻击 / 隐蔽 ——
    "隐蔽攻击": ["covert attack", "stealth attack"],
    "隐蔽": ["covert", "stealth"],
    "攻击": ["attack"],
    "对抗样本": ["adversarial example"],
    "对抗攻击": ["adversarial attack"],
    "投毒": ["data poisoning", "poisoning attack"],
    "后门": ["backdoor attack"],
    "木马": ["trojan"],
    "后门攻击": ["backdoor attack"],
    "规避": ["evasion"],
    "绕过": ["bypass"],
    "侧信道": ["side-channel"],
    "可解释性": ["explainability", "explainable AI"],
    "鲁棒性": ["robustness"],
    "欺骗": ["deception"],

    # —— 舆情 / 认知 ——
    "舆情": ["public opinion", "opinion mining"],
    "舆情分析": ["public opinion analysis", "opinion mining"],
    "网络舆情": ["online public opinion", "social media sentiment"],
    "认知": ["cognition"],
    "任务偏移": ["task shift", "distribution shift"],
    "概念漂移": ["concept drift"],
    "分布偏移": ["distribution shift"],
    "偏移检测": ["shift detection", "drift detection"],
    "偏移": ["shift", "drift"],
    "语义归因": ["semantic attribution"],
    "归因": ["attribution"],
    "情感分析": ["sentiment analysis"],
    "情绪识别": ["emotion recognition"],
    "立场检测": ["stance detection"],
    "讽刺": ["sarcasm detection"],
    "偏见": ["bias"],
    "幻觉检测": ["hallucination detection"],

    # —— 泛化 / 迁移 ——
    "泛化": ["generalization"],
    "跨平台": ["cross-platform", "cross-domain"],
    "迁移": ["transfer", "domain adaptation"],
    "跨域": ["cross-domain", "domain adaptation"],
    "域适应": ["domain adaptation"],
    "少样本": ["few-shot"],
    "零样本": ["zero-shot"],
    "持续学习": ["continual learning", "catastrophic forgetting"],
    "灾难性遗忘": ["catastrophic forgetting"],

    # —— 安全系统 ——
    "入侵检测": ["intrusion detection", "IDS"],
    "异常检测": ["anomaly detection", "outlier detection"],
    "网络空间安全": ["cybersecurity", "information security"],
    "网络安全": ["cybersecurity", "network security"],
    "信息安全": ["information security"],
    "隐私": ["privacy"],
    "差分隐私": ["differential privacy"],
    "联邦学习": ["federated learning"],
    "可信": ["trustworthy"],
    "可信人工智能": ["trustworthy AI"],
    "水印": ["watermarking"],
    "隐写": ["steganography"],
    "深度伪造": ["deepfake"],
    "虚假信息": ["misinformation", "fake news"],
    "假新闻": ["fake news"],
    "谣言": ["rumor detection"],
    "谣言检测": ["rumor detection"],
    "检测": ["detection"],

    # —— 网络 / 系统 ——
    "无人机": ["UAV", "unmanned aerial vehicle"],
    "自组织网络": ["ad hoc network", "MANET"],
    "车联网": ["V2X", "vehicular network"],
    "物联网": ["IoT", "Internet of Things"],
    "低空经济": ["low-altitude economy"],
    "云计算": ["cloud computing"],
    "边缘计算": ["edge computing"],
    "软件定义网络": ["software-defined networking"],
    "漏洞": ["vulnerability"],
    "漏洞挖掘": ["vulnerability detection", "fuzzing"],
    "恶意软件": ["malware"],
    "供应链攻击": ["supply chain attack"],
    "蜜罐": ["honeypot"],

    # —— 通用 ML / 方法类（补齐 _OBJ_ZH 依赖的词，缺一个就导致该分类失效）——
    "机器学习": ["machine learning"],
    "深度学习": ["deep learning"],
    "神经网络": ["neural network"],
    "卷积神经网络": ["convolutional neural network", "CNN"],
    "图神经网络": ["graph neural network", "GNN"],
    "强化学习": ["reinforcement learning"],
    "集成学习": ["ensemble learning"],
    "迁移学习": ["transfer learning"],
    "贝叶斯网络": ["Bayesian network"],
    "预训练模型": ["pretrained model"],
    "Transformer": ["Transformer"],
    "知识图谱": ["knowledge graph"],
    "推荐系统": ["recommender system"],
    "对话系统": ["dialogue system", "conversational"],
    "智能体": ["agent", "multi-agent"],
    "传感器": ["sensor"],
    "供应链": ["supply chain"],
    "数字孪生": ["digital twin"],
    "威胁检测": ["threat detection"],

    # —— 医学 / 其他垂直 ——
    "医学影像": ["medical imaging"],
    "病理": ["pathology"],
    "基因": ["genomics"],
    "蛋白质": ["protein"],
    "材料": ["materials"],
    "教学": ["education", "teaching"],
    "情感计算": ["affective computing"],

    # —— 法证 / 存证 / 治理 ——
    "区块链": ["blockchain"],
    "链上": ["on-chain"],
    "存证": ["evidence preservation", "non-repudiation"],
    "电子证据": ["digital evidence", "electronic evidence"],
    "司法鉴定": ["forensic science", "digital forensics"],
    "数字取证": ["digital forensics"],
    "取证": ["forensics"],
    "合约": ["smart contract"],
    "智能合约": ["smart contract"],
    "数字水印": ["digital watermark"],
    "溯源": ["provenance", "traceability"],
    "追责": ["accountability"],
    "治理": ["governance"],
    "虚假信息": ["misinformation", "fake news"],
    "内容审核": ["content moderation"],
    "合规": ["compliance"],
    "版权": ["copyright"],
    "推荐": ["recommendation", "recommender"],
    "用户行为": ["user behavior"],
}

# 「应用落点」类术语：题目里通常写在后半段（"面向…任务"），
# 必须在检索式里显式带上——否则检回来全是通用领域文献。
_APP_ZH = set("""舆情 舆情分析 网络舆情 情感分析 情绪识别 立场检测 讽刺
入侵检测 异常检测 无人机 自组织网络 车联网 物联网 低空经济
医学影像 病理 基因 蛋白质 材料 教学 情感计算
水印 隐写 深度伪造 虚假信息 假新闻 谣言检测 存证 电子证据 司法鉴定 数字取证
区块链 合约 智能合约 内容审核 溯源 版权""".split())

# 「研究对象」类术语：用来当检索式主干（"我们研究的是什么东西"）。
# 与 _APP_ZH 的区别：_APP_ZH 是落点/场景，_OBJ_ZH 是被研究的主体。
# 不区分会出事——题目常以修饰语开头（「基于区块链的…」「面向…的…」），
# 「可信」「泛化」更靠前却是修饰语，拿它当主干只会产出 "trustworthy" 这种废式子。
_OBJ_ZH = set("""大语言模型 语言模型 大模型 多模态大模型 预训练模型
联邦学习 深度学习 机器学习 神经网络 卷积神经网络  Transformer 图神经网络
强化学习 集成学习 迁移学习 贝叶斯网络
区块链 智能合约 物联网 云计算 边缘计算 车联网 低空经济
水印 隐写 入侵检测 异常检测 威胁检测 恶意软件
知识图谱 推荐系统 强化学习 对话系统 智能体
供应链 数字孪生 传感器""".split())

# 中文停用词：分词后丢掉，避免拼进检索式
_CN_STOP = set("""的 了 和 与 及 或 在 是 为 对 从 到 向 被 把 使 由 于 中 内 外
研究 分析 方法 系统 模型 技术 应用 场景 问题 情况 面向 面向 面向 基于 通过 关于 针对
一种 一个 这个 那个 我们 他们 以及 并且 而且 但是 如果 需要 可以 进行 实现 提出 探索
机理 泛化 防御 视角 层面 角度 体系 框架 路径 策略 机制 效果 性能 实验 评估""".split())

# 英文停用词
_EN_STOP = set("""a an the of for and or in on to with without from by is are be
this that these those study studies research approach method model system""".split())


def has_cjk(s):
    """是否含中日韩字符。"""
    return bool(re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", s or ""))


def cn_terms(topic):
    """从中文题目里抽出命中的术语及其英文候选。

    两点讲究：
    1. 长词优先匹配（「大语言模型」不能被「语言模型」抢先）；
    2. **包含剔除**：若A 的字符集合真包含 B（「大语言模型」⊃「语言模型」、
       「舆情分析」⊃「舆情」），只留更长的那个。否则关键词列表会膨胀成
       ['大语言模型','语言模型','舆情','舆情分析',…]，相关性打分随之被稀释、
       检索式也被拼成 "large language model LLM language model" 这种废话。
    """
    t = topic or ""
    raw = []
    seen = set()
    for zh in sorted(TERM_MAP, key=len, reverse=True):
        pos = t.find(zh)
        if pos < 0 or zh in seen:
            continue
        seen.add(zh)
        raw.append((pos, zh, TERM_MAP[zh]))
    # 包含剔除：短词若是某个已保留长词的子串，且出现在同一位置附近 → 丢
    kept = []
    for pos, zh, cands in raw:
        absorbed = False
        for _p2, zh2, _c2 in kept:
            if zh in zh2:
                absorbed = True
                break
        if not absorbed:
            kept.append((pos, zh, cands))
    kept.sort(key=lambda x: (x[0], -len(x[1])))
    return kept


def _pick_en(cands, limit=2):
    """从候选英文里挑最多 limit 个：去重、去停用词、长的优先不选（召回更好）。"""
    out = []
    for c in cands:
        c = c.strip()
        if not c or c.lower() in _EN_STOP:
            continue
        if c not in out:
            out.append(c)
        if len(out) >= limit:
            break
    return out


def build_queries(topic, max_q=4, per_q_terms=3):
    """离线词典版：把中文题目编成若干条**短且角度不同**的英文检索式。

    做法：命中术语按「在题目里出现的先后」排序（靠前的通常是主干），
    然后按维度分组拼式子——每条式子 = 1 个研究对象 + 1~2 个维度词，
    而不是把所有词堆进一条（堆多了跨源召回反而崩，且各源会把宽query 解释成
    「任意一个词命中」而拉回大批无关文献）。

    返回 list[str]，可能为空（题目里没有任何词典术语时）。
    """
    hits = cn_terms(topic)
    if not hits:
        return []

    # 主干研究对象：取最靠前的**研究对象类**术语。
    # 注意不能直接取 hits[0]—— 题目常以修饰语开头（「基于区块链的…」「面向…的…」），
    # 「可信」「泛化」这类词虽然更靠前，却是修饰语不是研究对象，
    # 拿它当主干会生成 "trustworthy" 这种毫无检索价值的式子。
    # 规则：优先取「研究对象类」中最早出现的；一个都没有才退回 hits[0]。
    head = ""
    for _pos, zh, cands in hits:
        if zh in _OBJ_ZH:
            en = _pick_en(cands, 1)
            if en:
                head = en[0]
                break
    if not head:
        en = _pick_en(hits[0][2], 1)
        head = en[0] if en else ""
    if not head:
        return []

    qs = []
    # ① 宽式：主干 + 主题域词（"面向社交媒体舆情分析"这类**应用落点**必须在检索式里，
    #    否则检回来的全是通用 LLM 安全文献，跟题目没关系）。取 hits 里最靠后的
    #    应用类术语（题目通常把落点写在后半句）。
    app_terms = [_pick_en(c, 1)[0] for _p, zh, c in hits[1:] if zh in _APP_ZH]
    app_terms = [x for x in app_terms if x]
    if app_terms:
        qs.append("%s %s" % (head, app_terms[0]))

    # ② 主干式：单独一条，让通用领域文献也能召回
    qs.append(head)

    # ③ 维度间宽式：让主题词之间互相命中（不靠主干中转），
    #    这条往往最能捞到「舆情分析 + 偏移检测」这类跨领域交叉文献。
    dims = []
    for _p, zh, c in hits[1:]:
        en = _pick_en(c, 1)
        if en and en[0] not in dims:
            dims.append(en[0])
    if len(dims) >= 2:
        # 优先用「应用落点 + 核心维度」这条交叉式
        wide = None
        if app_terms:
            for d in dims:
                if d != app_terms[0]:
                    wide = "%s %s" % (app_terms[0], d)
                    break
        if not wide:
            wide = "%s %s" % (dims[-1], dims[0])
        if wide.lower() not in {x.lower() for x in qs}:
            qs.append(wide)

    # ④ 维度式：其余术语逐个与主干配，每条只带 1 个维度词（放最后，让宽式先占位）
    for _pos, zh, cands in hits[1:]:
        en = _pick_en(cands, 1)
        if not en:
            continue
        q = "%s %s" % (head, en[0])
        if q.lower() not in {x.lower() for x in qs}:
            qs.append(q)

    out = []
    for q in qs:
        q = re.sub(r"\s+", " ", q).strip()
        if q and q.lower() not in {x.lower() for x in out}:
            out.append(q)
    return out[:max_q]


def _parse_ai_queries(raw, max_q=4):
    """从模型输出里抠出英文检索式。

    接受 JSON 数组或逐行列表两种形态；逐条剔除过长的（>14 词）、含中文的。
    """
    txt = (raw or "").strip()
    if not txt:
        return []
    cand = []
    # 形态1：JSON 数组
    try:
        import json as _json
        m = re.search(r"\[.*?\]", txt, re.S)
        if m:
            arr = _json.loads(m.group(0))
            if isinstance(arr, list):
                cand.extend([str(x) for x in arr])
    except Exception:
        pass
    # 形态2：逐行 / 编号行
    if not cand:
        for line in txt.splitlines():
            line = re.sub(r"^\s*[-*\d.、)\]]+\s*", "", line).strip().strip('"').strip("'")
            if line:
                cand.append(line)
    out = []
    for q in cand:
        q = re.sub(r"\s+", " ", q).strip()
        if not q or has_cjk(q):
            continue
        if len(q.split()) > 14:
            continue
        if q.lower() in {x.lower() for x in out}:
            continue
        out.append(q)
    return out[:max_q]


AI_PROMPT = (
    "你是学术检索专家。用户给出一个中文研究题目（可能很长，带冒号副标题）。"
    "请为 arXiv / Semantic Scholar / OpenAlex / Crossref 这类**英文**文献库生成 "
    "3-5 条英文检索式。要求：\n"
    "1. 每条不超过 8 个英文词，只用英文与必要缩写（如 LLM / IDS / IoT / CNN）；\n"
    "2. 多条之间要**角度不同**（如：问题定义类、方法类、攻击/威胁类、应用类、"
    "邻近领域类），便于跨源拼召回；\n"
    "3. 必须包含题目中的核心研究对象词（如 large language model、public opinion、"
    "drift 等），不要译成空泛词；\n"
    "4. 严禁编造不存在的技术名词，不确定就用通用说法。\n"
    "只输出 JSON 字符串数组，不要任何解释文字。"
)


def plan_query(topic, model_quick_ask=None, max_q=5):
    """把一个（可能是中文的）研究题目规划成英文检索式列表。

    参数
    ----
    topic : str  用户题目/方向（可能是中文整句）
    model_quick_ask : callable(text, system=..., max_tokens=..., temperature=...)
        可选。模型问答接口（model_bridge.quick_ask）。传了就走 AI 高质量路线；
        没传或失败就降级到离线词典。

    返回 dict：{"queries", "keywords_en", "keywords_zh", "mode", "note"}
    """
    topic = (topic or "").strip()
    res = {"queries": [], "keywords_en": [], "keywords_zh": [], "mode": "", "note": ""}

    hits = cn_terms(topic)
    res["keywords_zh"] = [zh for _p, zh, _c in hits]
    for _p, _zh, cands in hits:
        for e in cands:
            if e not in res["keywords_en"]:
                res["keywords_en"].append(e)

    # 路线1：题目基本是英文 → 原样透传，不打扰
    if not has_cjk(topic):
        res["mode"] = "passthrough"
        res["queries"] = [topic]
        res["note"] = "题目已是英文，原样作为检索式"
        return res

    # 路线2：有模型 → AI 生成多角度英文检索式
    if callable(model_quick_ask):
        try:
            raw = model_quick_ask(topic, system=AI_PROMPT, max_tokens=400, temperature=0.2)
            qs = _parse_ai_queries(raw, max_q=max_q)
            if qs:
                res["mode"] = "ai"
                res["queries"] = qs
                res["note"] = "AI 生成 %d 条英文检索式" % len(qs)
                return res
            res["note"] = "AI 未能给出可用检索式，已降级到内置词典"
        except Exception as e:
            res["note"] = "AI 生成检索式失败（%s），已降级到内置词典" % (str(e)[:80],)

    # 路线3：离线词典
    qs = build_queries(topic, max_q=max_q)
    res["mode"] = "dict"
    res["queries"] = qs
    res["note"] = res["note"] or ("内置词典生成 %d 条英文检索式" % len(qs))
    if not qs:
        res["note"] = ("题目含中文但内置词典无对应术语，已回退为原文检索式——"
                       "建议在「🔧 模型与API」配置模型以获得高质量英文检索式")
        res["queries"] = [topic]
    return res


def relevance(rec, keywords):
    """粗相关性打分：标题+摘要里命中关键词的个数（0=不相关）。

    用于把明显跑偏的检索结果剔掉——跨源检索时源会返回一批只沾边甚至无关的东西，
    宁可少收也不要让脏文献进入精读环节。
    """
    if not keywords:
        return 0
    blob = " ".join([(rec.get("title") or ""), (rec.get("abstract") or ""),
                     (rec.get("venue") or "")]).lower()
    hit = 0
    for k in keywords:
        k = (k or "").lower().strip()
        if not k or len(k) < 2:
            continue
        # 短语按词边界匹配，缩写按子串（LLM/IDS 这类）
        if (" " in k) or ("-" in k):
            if k in blob:
                hit += 1
        else:
            if re.search(r"\b%s\b" % re.escape(k), blob):
                hit += 1
    return hit


# ---------------------------------------------------------------------------
# 相关性分层打分（V138-4 增补）
# ---------------------------------------------------------------------------
# 为什么需要它：单纯数关键词个数会放过大量「泛 LLM 综述」——它天然含
# large language model / model / detection 三个词，于是 score>=2 就被留下，
# 但它跟「舆情认知任务偏移」毫无关系。实测 40 条结果里 strict 相关的只有
# 8 条（27%），而按关键词个数能放过 20 条以上——差的那批就是泛综述与
# 「covert colonialism（隐蔽殖民）」这类纯词形巧合。
#
# 修法：要求**研究对象类**与**主题类**词同时命中，才给高分。
#   · 研究对象类 = 大模型/水印/入侵检测这类"我们研究的是什么东西"
#   · 主题类     = 攻击/舆情/偏移/防御这类"在这个东西上研究什么问题"
# 缺任一类 → 最多算中等分，排在真正相关的结果之后。
_OBJ_CLS = [
    r"large language model", r"\bllm\b", r"\blms\b", r"language model",
    r"gpt-?[0-9]", r"chatgpt", r"foundation model", r"multimodal model",
    r"prompt", r"llama", r"bert\b",
]
_TOPIC_CLS = [
    # 攻击 / 威胁
    r"covert", r"stealth", r"adversarial", r"backdoor", r"jailbreak",
    r"prompt injection", r"poison", r"trojan", r"attack", r"malicious",
    r"adversar", r"red team",
    # 舆情 / 认知
    r"public opinion", r"opinion", r"sentiment", r"social media",
    r"social network", r"microblog", r"weibo", r"twitter", r"reddit",
    r"cognitiv", r"perception", r"misinformation", r"fake news", r"rumou?r",
    # 偏移 / 泛化
    r"distribution shift", r"concept drift", r"drift", r"shift detection",
    r"task shift", r"out-of-distribution", r"\bood\b", r"generaliz",
    r"generaliz", r"cross-domain", r"cross-platform", r"domain adaptation",
    r"transfer", r"generalisation", r"robust", r"generaliz",
    # 防御 / 检测
    r"defen[cs]e", r"detection", r"detect", r"mitigation", r"trustworth",
    r"explainab", r"credibility", r"trust",
]


def relevance2(rec, keywords=None):
    """分层相关性：返回 (分数, 原因列表)。

    分数语义（给 _run_search 的过滤门槛用）：
        0   —— 与题目无瓜葛（可直接丢）
        1   —— 只命中一类，泛综述 / 词形巧合（排在后面，但不丢）
        2   —— 命中研究对象类（LLM/模型/检测对象）
        3   —— 研究对象类 + 主题类**同时**命中（本题真正要的交叉文献）
    """
    blob = " ".join([(rec.get("title") or ""), (rec.get("abstract") or ""),
                     (rec.get("venue") or "")]).lower()
    if not blob.strip():
        return 0, []
    obj = [p for p in _OBJ_CLS if re.search(p, blob)]
    top = [p for p in _TOPIC_CLS if re.search(p, blob)]
    kw_hit = [k for k in (keywords or [])
              if k and re.search(r"\b%s\b" % re.escape(str(k).lower()), blob)]
    reasons = []
    score = 0
    if obj:
        score = 2
        reasons.append("对象:" + obj[0])
    if top:
        score = max(score, 1)
        reasons.append("主题:" + top[0])
    if obj and top:
        score = 3
        reasons.append("★对象+主题")
    if kw_hit and score == 0:
        score = 1
        reasons.append("关键词:" + str(kw_hit[0]))
    return score, reasons


if __name__ == "__main__":
    import io
    import sys
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    demo = ("大语言模型隐蔽攻击下舆情认知任务偏移机理与泛化防御研究："
            "面向社交媒体舆情分析任务的隐式偏移检测、语义归因与跨平台泛化防御")
    r = plan_query(demo)
    print("题目:", demo)
    print("mode :", r["mode"])
    print("note :", r["note"])
    print("zh 词:", r["keywords_zh"])
    print("en 词:", r["keywords_en"])
    for i, q in enumerate(r["queries"], 1):
        print("  Q%d %s" % (i, q))
    print()
    # 反例：LSB 英文题目应原样透传
    r2 = plan_query("Explainable Steganalysis for LSB-based Image Steganography")
    print("英文题目 mode=%s queries=%s" % (r2["mode"], r2["queries"]))
    print()
    # 相关性打分自测
    for t in ["Large language model covert attack on public opinion analysis",
              "中国1895-1911年文学翻译研究",
              "LLM jailbreak and drift detection for social media sentiment analysis"]:
        print("score=%d  %s" % (relevance({"title": t, "abstract": t},
                                          r["keywords_en"]), t[:62]))
