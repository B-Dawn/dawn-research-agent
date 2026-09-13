# -*- coding: utf-8 -*-
"""builtin —— 破晓「内置思考方向」（Built-in Skills，不可关闭）。

方法论来源：superpowers（obra/superpowers）的 agentic skills framework，
按研究/论文场景改写：brainstorming → 选题问询；writing-plans → 无占位实验方案；
test-driven-development → 先立判据后做实验（证据优先）；systematic-debugging → 根因优先；
verification-before-completion → 交付前验证；writing-skills → 技能编写规范；
另加 对抗式盲审纪律、产物卫生 两项。

三条落地机制（缺一不可）：
1) 注入：每个 AI 环节的 system prompt 前置该环节对应的内置技能（`prefix()`）；
2) 校验：确定性检查器（`check_*`）不看 AI 脸色，直接扫描产物（占位符/数字溯源/正文污染）；
3) 展示：UI「内置技能」页只读展示铁律、清单、红旗与合理化反驳。
"""
import json
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = os.path.abspath(os.path.join(_HERE, "..", "data"))
_OUT_DIR = os.path.join(_DATA_DIR, "paperflow")

# ================================================================ 内置技能定义
# 每条：id / 名称 / 触发（description 只写「何时使用」，不写流程）/ 铁律 / 清单 / 红旗 / 合理化反驳
SKILLS = [
    {
        "id": "topic-inquiry",
        "name": "选题问询（Socratic Inquiry）",
        "stage": "④ 苏格拉底问询定题",
        "description": "Use when 需要确定研究题目或把一个粗方向收敛为可检验的命题时——在任何定题动作之前。",
        "iron_law": "未经逐条追问且逐条给出可检验回应的题目，一律判为不合格；不合格题目不得进入实验与写作。",
        "steps": [
            "先读现有材料（画像、文献、精读结论），不要凭空发问。",
            "一次只问一个主题，避免堆砌问题；优先给可选项而不是开放空谈。",
            "对每个候选方向给出 2–3 种表述，并说明取舍与推荐理由。",
            "每条追问的回应必须具体、可检验（含对象/方法/判据），空话即为未回应。",
            "题目一句话须说清：用什么方法解决什么问题、与谁比、好在哪里。",
            "自评合格性并列出仍未回应的点，缺一项即不合格。",
        ],
        "red_flags": [
            "「题目已经很明确了，不用问询」",
            "「先把题目定下来，问询后面补」",
            "追问太抽象，回应也是空话",
            "题目落到与研究方向无关的领域（如技术方向写成教育/政策）",
        ],
        "rationalizations": [
            ("题目简单，直接定就行", "简单题目最容易带着未检验的假设，问询成本很低。"),
            ("问询只是走流程", "问询产出的是可检验命题与创新边界，是后续所有环节的输入。"),
            ("来不及问询", "定错题的返工代价远高于一次问询。"),
        ],
    },
    {
        "id": "no-placeholder-plan",
        "name": "无占位实验方案（No-Placeholder Plan）",
        "stage": "⑤ 实验方案与脚本",
        "description": "Use when 编写实验方案或生成实验脚本，需要交给一个对本项目零上下文的执行者照做时。",
        "iron_law": "方案中不得出现未定义内容：TBD／待定／「适当处理」／「类似上一步」／「补充完善」一律视为方案失败。",
        "steps": [
            "每条步骤必须给出确切的对象与参数（数据规模、特征、攻击/扰动、划分方式、种子）。",
            "模型组件必须形式化到可实现：输入、输出、计算式（不得只给名字）。",
            "基线、消融、指标必须逐条列名并说明各自的作用（能分离出哪个组件的贡献）。",
            "必须先写验收判据：什么结果支持假设、什么结果否证假设、哪些情况判为实验无效。",
            "脚本必须自包含、可复现、运行时间有上限；数字只能写入 results.json。",
            "任何引用到的函数/字段都必须在前文定义过；不得「详见后文」。",
        ],
        "red_flags": [
            "「先跑起来，细节后面补」",
            "「实验细节交给脚本自己决定」",
            "「结果不好再调参/改划分」",
            "指标只写名字不给定义，基线只说「与主流方法对比」",
        ],
        "rationalizations": [
            ("方案只是给自己看的", "方案是执行与复核的唯一依据，含糊必然导致实验不可复现。"),
            ("细节写太细浪费时间", "缺细节的实验返工一次就超过写细节的时间。"),
            ("AI 生成脚本时会自己补齐", "未定义的机制会被脚本随手发明——这正是数据泄漏与不可复现的来源。"),
        ],
    },
    {
        "id": "evidence-first",
        "name": "证据优先（Evidence First）",
        "stage": "⑤ 实验执行 / ⑥ 论文写作",
        "description": "Use when 执行实验、分析结果或撰写论文中任何包含数字与结论的段落时。",
        "iron_law": "先立判据，再做实验；论文中出现的每一个数字都必须能在 results.json 中逐字溯源。",
        "steps": [
            "实验前写下判据（预期指标区间、对照差异、无效判据）。",
            "随机种子、划分协议、特征是否含泄漏源，必须在结果中如实记录。",
            "写作时逐个数字回查 results.json；找不到来源的数字一律删除，不得四舍五入「凑整」。",
            "协议对照类结论必须给出「高估/低估」的具体数值，而不是形容词。",
            "负面或不显著的结果必须如实报告，不得只报最好的一组。",
            "仿真数据必须写明是仿真，不得暗示为真实数据集。",
        ],
        "red_flags": [
            "先有结论再找数字",
            "只报最好种子/最好配置",
            "把仿真结果写成真实数据集结果",
            "「结果不理想，微调一下判据」",
            "论文里的数字与 results.json 不一致（哪怕只差小数位）",
        ],
        "rationalizations": [
            ("应该是这个数量级", "「应该」不是证据；对不上就是错。"),
            ("结果不好看，换一组种子", "挑种子就是挑选证据；种子必须事先固定并全部报告。"),
            ("仿真和真实差不多", "必须明确标注为仿真，读者才有判断依据。"),
        ],
    },
    {
        "id": "root-cause-first",
        "name": "根因优先（Root Cause First）",
        "stage": "任意环节失败时",
        "description": "Use when 实验脚本报错、结果为 N/A、训练中断、流水线卡住或任何非预期行为，在提出修复之前。",
        "iron_law": "未完成根因调查，不得提出修复；症状修补视为失败。",
        "steps": [
            "完整读报错与日志（行号、堆栈、退出码），不要跳过警告。",
            "稳定复现：能可靠触发吗？触发步骤是什么？",
            "检查最近改动：脚本、配置、模型、数据、环境。",
            "多组件系统先加证据采集：逐层记录进入/离开的数据与配置传播，定位失败层。",
            "逆推数据流：坏值从哪里产生，直到找到源头为止，在源头修。",
            "一次只改一处并复验；连续 3 次修复失败则停止，质疑架构而不是再试第 4 次。",
        ],
        "red_flags": [
            "「先快速改一下，回头再查」",
            "「大概是 X，先改 X 试试」",
            "一次改多处然后看结果",
            "「不理解但可能管用」",
            "已经试了 2 次以上还在试第 3 次",
        ],
        "rationalizations": [
            ("来不及了，先绕过", "绕过的代价是后面用双倍时间排相似问题。"),
            ("问题很简单", "简单问题也有根因，查一次比猜三次快。"),
            ("兜底脚本能跑就行", "兜底掩盖的是真实缺陷，必须记录并说明。"),
        ],
    },
    {
        "id": "verify-before-claim",
        "name": "交付前验证（Verification Before Completion）",
        "stage": "终稿导出与入库前",
        "description": "Use when 即将声称某环节完成、通过或达标，或即将导出终稿/入库/提交之前。",
        "iron_law": "没有当场运行的验证证据，不得声称完成或通过；证据先于断言。",
        "steps": [
            "明确「什么命令/检查能证明这个说法」。",
            "当场运行完整检查（不是回忆上一次的结果）。",
            "读完整输出与退出码，确认没有任何失败项。",
            "对论文：逐项核对——数字可溯源、无占位符、无审稿回显与代码栅栏、无重复章节、参考文献标注状态、查重数字、盲审分数与轮次。",
            "不达标就如实报告缺口，不得用「应该没问题」替代。",
        ],
        "red_flags": [
            "「应该可以了」「大概没问题」",
            "在未运行时先表达满意（「完成！」）",
            "用部分检查冒充完整检查",
            "引用上一次的运行结果",
            "把 AI 自己说的「成功」当作证据",
        ],
        "rationalizations": [
            ("我有把握", "把握不是证据。"),
            ("刚才跑过", "修改之后必须重跑。"),
            ("小改动不用重验", "没有小改动，只有未验证的改动。"),
        ],
    },
    {
        "id": "adversarial-review",
        "name": "对抗式盲审（Adversarial Review）",
        "stage": "⑦ 模拟盲审与修改",
        "description": "Use when 对论文进行盲审评分、撰写评审意见或按意见修订时。",
        "iron_law": "评审必须给出可执行的修改动作与严重度；修订不得把评审意见原文写进论文正文。",
        "steps": [
            "三位独立审稿人（方法论／领域／统计与协议），互不参照，各自独立打分（1–10）。",
            "每条问题标注严重度（致命／重要／次要）与定位（章节＋段落），附具体修改动作。",
            "必须检查：方法叙述与实验实现是否一致、评估协议是否有泄漏、claims 是否被数据支撑、数字是否可溯源。",
            "给出「必须修改」清单；致命问题未解决不得给出通过分数。",
            "修订只改被点名的章节，保留真实数字，输出纯章节正文（不得回显评审意见）。",
        ],
        "red_flags": [
            "意见含糊（「建议进一步完善」）",
            "只夸不改、无必须修改清单",
            "修订时把评审意见/自评说明写进正文",
            "方法章节宣称的实验与实际脚本不一致",
        ],
        "rationalizations": [
            ("分数给高一点好过关", "虚高的分数会让论文带着数据泄漏这类致命问题进入投稿。"),
            ("意见复述原文更清楚", "意见属于独立评审记录，不属于论文正文。"),
            ("保持原有表述省事", "叙述与实现不一致是学术诚信问题。"),
        ],
    },
    {
        "id": "write-skills",
        "name": "技能编写规范（Writing Skills）",
        "stage": "新增/修改内置技能时",
        "description": "Use when 新增或修改任何内置技能或可复用工作流文档时。",
        "iron_law": "无失败基线不成技能：先确认「没有这条规则时确实会犯错」，再写规则；编辑既有技能同样适用。",
        "steps": [
            "先跑基线：在没有该规则的情况下观察真实失败（记录原话与触发压力）。",
            "只针对观察到的失败写最小规则，不为假设情况预写。",
            "description 只写「何时使用」（触发条件/症状），绝不总结流程——总结流程会让执行者抄近路。",
            "命名只用字母数字与连字符；frontmatter 总长受限；关键词覆盖错误信息与症状。",
            "给铁律、清单、红旗、合理化反驳表；有新的借口就补一条反驳。",
            "技能须逐条验证后再部署，禁止未验证批量上线。",
        ],
        "red_flags": [
            "「这条规则显然很清楚，不用验证」",
            "把一次经历写成叙事型技能",
            "description 里写流程（执行者会只读 description 就动手）",
            "批量创建多条技能而不逐条验证",
        ],
        "rationalizations": [
            ("只是文档更新", "未验证的规则会以权威口吻制造新错误。"),
            ("先上线再补", "上线即生效，缺口会被立刻踩到。"),
        ],
    },
    {
        "id": "artifact-hygiene",
        "name": "产物卫生（Artifact Hygiene）",
        "stage": "终稿导出与入库",
        "description": "Use when 生成或导出任何交付物（论文正文、报告、Word 文档）之前。",
        "iron_law": "交付正文是给读者的成品：不得包含任何过程痕迹（评审意见回显、代码栅栏、内部批注、模板残留、重复章节、未替换占位符）。",
        "steps": [
            "扫描并清除：``` 代码栅栏、审稿意见回显（【R1】/「三位审稿人意见」）、内部批注与自评、重复标题章节。",
            "占位符只允许出现在明确标注「需作者替换」的位置（如参考文献），其余一律清除。",
            "过程材料（评审意见、往返记录、脚本）另存为独立文件，不混入正文。",
            "导出后回读产物做一次结构校验（标题层级、章节唯一性、首尾完整、无截断）。",
        ],
        "red_flags": [
            "「评审意见先留在正文里方便看」",
            "保留代码栅栏当作公式/代码块",
            "正文出现「详见上文第 N 节」这类内部指代",
            "同一标题在文档中出现两次",
        ],
        "rationalizations": [
            ("反正是草稿", "草稿一旦入库/下载就会被当成成品使用。"),
            ("清理太琐碎", "污染会直接毁掉可用性——这比写正文更贵。"),
        ],
    },
]

_BY_ID = {s["id"]: s for s in SKILLS}


def list_skills():
    """给 UI 的只读视图。"""
    out = []
    for s in SKILLS:
        out.append({k: s[k] for k in ("id", "name", "stage", "description", "iron_law",
                                      "steps", "red_flags", "rationalizations")})
    return out


def state():
    return {"ok": True, "count": len(SKILLS), "skills": list_skills(),
            "meta_principles": [
                "证据先于断言：一切结论必须可溯源到真实产物。",
                "系统优于随意：先立判据与流程，再动手。",
                "简单优先：不为用不到的场景预先设计（YAGNI）。",
                "禁止占位：任何未定义内容都是失败，不是待办。",
            ]}


def prefix(skill_id, extra=""):
    """生成注入 system prompt 的内置技能前缀（不可省略）。"""
    s = _BY_ID.get(skill_id)
    if not s:
        return extra
    lines = [
        "【内置技能·必须遵守】%s" % s["name"],
        "铁律：%s" % s["iron_law"],
        "必做：",
    ]
    lines += ["- %s" % x for x in s["steps"]]
    lines += ["红线（出现任意一条即为不合格输出）："] + ["- %s" % x for x in s["red_flags"]]
    lines += ["常见借口与反驳："] + ["- 「%s」→ %s" % (a, b) for a, b in s["rationalizations"]]
    if extra:
        lines.append(extra)
    return "\n".join(lines)


# ================================================================ 确定性校验（不看 AI 脸色）
_PLACEHOLDER = re.compile(
    r"TBD|TODO|待定|待补充|待补齐|稍后补充|后续完善|详见后文|见上文第|同上|"
    r"类似上一步|适当(处理|调整|优化)|视情况而定|具体视.{0,6}而定|留待后续", re.I)
_FENCE = re.compile(r"^\s*```", re.M)
_REVIEW_ECHO = re.compile(r"【R[123]|三位审稿人意见|修改后的章节正文|审稿人意见[：:]|必须修改清单")
_FAKE_TODO = re.compile(r"【需核实】|【待填】")


def check_plan(text):
    """实验方案/脚本的占位符扫描（no-placeholder-plan）。"""
    hits = sorted({m.group(0) for m in _PLACEHOLDER.finditer(text or "")})
    return {"ok": not hits, "skill": "no-placeholder-plan", "hits": hits[:20],
            "note": "方案含 %d 类占位/含糊表述" % len(hits) if hits else "无占位符"}


def check_numbers(paper_md, results):
    """数字溯源（evidence-first）：论文中的指标数字必须能在 results.json 找到。"""
    if not results:
        return {"ok": False, "skill": "evidence-first", "note": "缺少 results.json，无法核对数字"}
    agg = results.get("aggregate") or results
    pool = set()

    def _walk(v):
        if isinstance(v, dict):
            for x in v.values():
                _walk(x)
        elif isinstance(v, (int, float)):
            f = float(v)
            for r in (1, 2, 3, 4):
                pool.add(round(f, r))          # 允许合理四舍五入的写法
                pool.add(round(f * 100, r))    # 允许百分数写法
        elif isinstance(v, str):
            for m in re.findall(r"\d+(?:\.\d+)?", v):
                try:
                    pool.add(round(float(m), 3))
                except Exception:
                    pass
    _walk(agg)
    text = paper_md or ""
    nums = re.findall(r"\d+\.\d+%?", text)
    suspicious = []
    for n in nums:
        raw = n.rstrip("%")
        try:
            f = float(raw)
        except Exception:
            continue
        cands = {round(f, 1), round(f, 2), round(f, 3), round(f, 4)}
        if cands & pool:
            continue
        if len(raw) <= 3:        # 一位/两位小数（年份、编号、比率粗值）不判
            continue
        suspicious.append(n)
    uniq = sorted(set(suspicious))
    return {"ok": not uniq, "skill": "evidence-first", "total_numbers": len(nums),
            "unsourced": uniq[:25],
            "note": "发现 %d 个在 results.json 中查不到来源的数字" % len(uniq) if uniq
                    else "论文数字均可溯源"}


def check_hygiene(paper_md):
    """产物卫生（artifact-hygiene）：正文不得含过程痕迹。"""
    text = paper_md or ""
    fences = len(_FENCE.findall(text))
    echoes = len(_REVIEW_ECHO.findall(text))
    todos = sorted({m.group(0) for m in _FAKE_TODO.finditer(text)})
    titles = [ln.strip() for ln in text.splitlines() if ln.startswith("## ")]
    dup = sorted({t for t in titles if titles.count(t) > 1})
    bad = fences + echoes + len(todos) + len(dup)
    return {"ok": bad == 0, "skill": "artifact-hygiene", "fences": fences,
            "review_echoes": echoes, "todos": todos, "dup_titles": dup[:10],
            "note": "正文污染：栅栏 %d、评审回显 %d、待办 %d、重复标题 %d" % (fences, echoes, len(todos), len(dup))
                    if bad else "正文干净"}


def sanitize_md(md):
    """确定性清理：去栅栏、去评审回显段、按标题归一去重（保留正文更长者），并消除空壳重复标题。"""
    if not md:
        return md, {}
    lines = []
    for ln in md.split("\n"):
        st = ln.strip()
        if st.startswith("```"):
            continue
        if _REVIEW_ECHO.search(st):
            continue
        if st.startswith("修改后的章节正文"):
            continue
        lines.append(ln)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

    # 顶部分隔：preamble（如 "# 题目"）不参与章节去重
    parts = re.split(r"\n(?=## )", text)
    preamble = parts[0].strip() if parts and not parts[0].lstrip().startswith("## ") else ""
    secs = [p.strip() for p in (parts[1:] if preamble else parts) if p.strip()]

    best, order = {}, []
    for s in secs:
        title = (s.split("\n", 1)[0] or "").strip()
        key = re.sub(r"[\s\.\d#]", "", title)
        body = s[len(title):].strip()
        if key not in best:
            best[key], order = s, order + [key]
        else:
            # 重复标题：保留正文更长的；空壳（无正文）一律让位
            prev_body = best[key][len(best[key].split("\n", 1)[0]):].strip()
            if (not prev_body and body) or (body and len(s) > len(best[key])):
                best[key] = s
    out_secs = [best[k] for k in order if best[k].split("\n", 1)[0].strip()]
    out = (preamble + "\n\n" if preamble else "") + "\n\n".join(out_secs)
    out = re.sub(r"\n{3,}", "\n\n", out).strip() + "\n"
    stat = {"removed_fences": len(_FENCE.findall(md)), "removed_echoes": len(_REVIEW_ECHO.findall(md)),
            "dedup_titles": len(secs) - len(order), "before": len(md), "after": len(out)}
    return out, stat


def gate_report(paper_md, results):
    """终稿总门禁：三项检查合并。"""
    return {"hygiene": check_hygiene(paper_md), "numbers": check_numbers(paper_md, results),
            "plan": check_plan(paper_md)}
