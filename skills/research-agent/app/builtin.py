# -*- coding: utf-8 -*-
"""builtin —— 破晓「内置思考方向」（Built-in Skills，不可关闭）。

方法论来源（两部分）：
A) superpowers（obra/superpowers）的 agentic skills framework，按研究/论文场景改写：
brainstorming → 选题问询；writing-plans → 无占位实验方案；test-driven-development → 先立判据后做实验（证据优先）；
systematic-debugging → 根因优先；verification-before-completion → 交付前验证；writing-skills → 技能编写规范；
另加 对抗式盲审纪律、产物卫生 两项。
B) 同济博一《我的 Codex 论文辅助全流程》（六步工作流）：
补 文献可溯源（refs-traceable）、图表可溯源（figure-integrity）、学科分流（discipline-routing）三项铁律，
并把「六步工作流 / 外部 Skill 清单 / AI 边界与硬红线」一并登记进平台（WORKFLOW / EXTERNAL_SKILLS / BOUNDARIES）。

五条落地机制（缺一不可）：
1) 注入：每个 AI 环节的 system prompt 前置该环节对应的内置技能（`prefix()`）；
2) 校验：确定性检查器（`check_*`）不看 AI 脸色，直接扫描产物（占位符/数字溯源/正文污染/文献编号/图文件）；
3) 展示：UI「内置技能」页只读展示铁律、清单、红旗与合理化反驳，以及六步工作流、外部 Skill 清单、AI 边界；
4) 前置：工作流用 WORKFLOW 显式登记「AI 做什么 / 人做什么 / 关键要求」，禁止跳过前置环节；
5) 留痕：每条技能与限制都可在页面上回查，不依赖模型自觉。
"""
import json
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = (os.environ.get("POXIAO_DATA_DIR") or os.path.abspath(os.path.join(_HERE, "..", "data")))  # 云沙箱部署时指向项目外持久目录，避免每次发布覆盖运行数据
_OUT_DIR = os.path.join(_DATA_DIR, "paperflow")

# ================================================================ 内置技能定义
# 每条：id / 名称 / 触发（description 只写「何时使用」，不写流程）/ 铁律 / 清单 / 红旗 / 合理化反驳
SKILLS = [
    {
        "id": "topic-inquiry",
        "name": "选题问询（Socratic Inquiry）",
        "stage": "④ 苏格拉底问询定题",
        "description": "Use when 需要确定研究题目或把一个粗方向收敛为可检验的命题时——在任何定题动作之前。",
        "iron_law": "未经逐条追问且逐条给出可检验回应的题目，一律判为不合格；一个 idea 至少要扛过 7 轮追问才允许进入实验与写作。",
        "steps": [
            "问询之前先投喂：把最相关的 10–20 篇论文放进文献库并精读，让 AI 吃透本方向的写法与结构后再对话。",
            "先读现有材料（画像、文献、精读结论），不要凭空发问。",
            "一次只问一个主题，避免堆砌问题；优先给可选项而不是开放空谈。",
            "对每个候选方向给出 2–3 种表述，并说明取舍与推荐理由。",
            "四类必答问题：最小命题（要审稿人相信什么）、创新点取舍（只留一个留哪个）、操作性定义（这个概念在本论文里指什么）、gap 归类（工具缺口/证据缺口/理解缺口）。",
            "每条追问的回应必须具体、可检验（含对象/方法/判据），空话即为未回应。",
            "反复追问到说不清的地方都被补齐，通常需要 7–8 轮；被问住的地方就是审稿人会问的地方。",
            "题目一句话须说清：用什么方法解决什么问题、与谁比、好在哪里。",
            "自评合格性并列出仍未回应的点，缺一项即不合格。",
        ],
        "red_flags": [
            "「题目已经很明确了，不用问询」",
            "「先把题目定下来，问询后面补」",
            "追问太抽象，回应也是空话",
            "题目落到与研究方向无关的领域（如技术方向写成教育/政策）",
            "只问一轮就定题（未扛过 7 轮追问）",
            "没有精读本方向论文就直接让 AI 出 idea",
        ],
        "rationalizations": [
            ("题目简单，直接定就行", "简单题目最容易带着未检验的假设，问询成本很低。"),
            ("问询只是走流程", "问询产出的是可检验命题与创新边界，是后续所有环节的输入。"),
            ("来不及问询", "定错题的返工代价远高于一次问询。"),
            ("问过一轮了", "一轮只能暴露表层问题，创新边界通常在第三轮之后才被问出来。"),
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
    {
        "id": "refs-traceable",
        "name": "文献可溯源（Traceable References）",
        "stage": "① 文献管理 / ⑥ 论文写作",
        "description": "Use when 需要引用文献、生成参考文献节或做文献综述时——在任何写入引用之前。",
        "iron_law": "正文中出现的每一条引用，都必须来自真实检索结果或本地文献库，且可当场点开核验；模型凭记忆写出的文献一律删除。",
        "steps": [
            "文献只能有三个来源：检索脚本的真实返回、文献调研站（Undermind/Elicit/Consensus）的导出、本地文献库（Zotero 等）的条目。",
            "不要让模型直接去网页抓文献：反爬下拿不到全量、只会点 PDF 按钮，效率极低且容易漏检。",
            "每条入库文献必须落盘「标题 + 年份 + venue + 链接（DOI/arXiv）」，缺链接的不进引用池。",
            "写作时只用给定的可引用清单，用 [编号] 引用；清单之外的一律不得出现。",
            "参考文献节必须由清单确定性装配（脚本生成），不得由模型自由撰写。",
            "交付前核验：正文引用编号 ⊆ 清单编号，且清单中每条都能打开。",
        ],
        "red_flags": [
            "引用编号在清单里找不到对应条目",
            "参考文献条目没有链接/DOI，无法核验",
            "「这篇应该是 XX 年发表的」——凭印象写文献",
            "把模型生成的参考文献节直接采用",
            "同一篇文献在两个编号下重复列出",
        ],
        "rationalizations": [
            ("模型说的应该是真的", "「应该是」不是证据；文献必须能当场点开。"),
            ("少写几条参考文献不影响", "无参考文献的论文不可用，且编造引用是学术不端。"),
            ("先写上，投稿前再核对", "核对成本极高，且一旦漏检就变成撤稿风险。"),
        ],
    },
    {
        "id": "figure-integrity",
        "name": "图表可溯源（Figure Integrity）",
        "stage": "④ 科研绘图 / ⑥ 论文写作",
        "description": "Use when 为论文准备任何插图或数据图时，尤其是考虑用图像生成模型出图之前。",
        "iron_law": "进论文的每一张图都必须由真实数据经脚本渲染得到（可重跑、可溯源）；生成模型产出的整图绝对不能进论文，只能作构图参考。",
        "steps": [
            "数据图一律由结果文件（results.json）驱动脚本渲染（本平台用 matplotlib，300dpi），脚本与数据同时归档。",
            "每张图必须有编号与图题；正文用编号引用，并在引用处放图片文件引用。",
            "生成模型只能用于「想清楚怎么画」——风格、构图、图标元素参考；最终必须用矢量/绘图脚本重排一遍。",
            "流程图/架构图用矢量工具或绘图代码重绘，不使用像素级生成结果。",
            "交付前核验：正文引用的每个图片文件都真实存在，且能在图目录里找到。",
        ],
        "red_flags": [
            "把生成模型的整张 workflow 图直接插进论文",
            "正文引用了不存在的图片文件",
            "图没有编号/图题，或图题与图内容不符",
            "图里的数字与 results.json 对不上",
            "只有图没有生成脚本，无法复现",
        ],
        "rationalizations": [
            ("这张生成图很好看，直接用了", "没有数据能追溯到这张图，这是科研诚信问题，不是美观问题。"),
            ("先放上去占位", "占位图会被当成终稿图交付出去。"),
            ("重绘太麻烦", "重绘一次的成本，远低于被质疑图像造假的代价。"),
        ],
    },
    {
        "id": "discipline-routing",
        "name": "学科分流（Discipline Routing）",
        "stage": "③ 论文写作",
        "description": "Use when 选择写作规范、章节结构、实验范式或工具链时——在动笔之前。",
        "iron_law": "不同学科的写作方法与证据标准差别极大，禁止用一套模板打天下；先确定学科类别，再选对应的规范与工具链。",
        "steps": [
            "先判定学科类别：自然科学/医学/材料、计算机/AI、人文/社科，三类的证据链与结构完全不同。",
            "自然科学类：重实验链路与结果表述规范，图表与统计报告要完整。",
            "计算机/AI 类：重 baseline 选择、实验设计、评估指标、泄漏排查与引用格式。",
            "人文/社科类：重理论框架、论证逻辑、综述组织与母语表达。",
            "选定类别后，把该类的写作规范写成显式约束再交给模型，不靠模型自己猜。",
        ],
        "red_flags": [
            "用自然科学的结构写计算机论文（或反之）",
            "AI 方向的论文没有 baseline 与指标定义",
            "学科与期刊格式不匹配",
            "模板套用到完全不相关的领域",
        ],
        "rationalizations": [
            ("模板都差不多", "学科差异是最大的差异，套错模板会直接导致方法章节不成立。"),
            ("先写出来再改", "结构错了就是重写，不是修改。"),
        ],
    },
]

_BY_ID = {s["id"]: s for s in SKILLS}


# ================================================================ 六步工作流（同济博一 Codex 论文辅助全流程）
# 每步：序号 / 名称 / AI 做什么 / 人做什么 / 关键要求（铁律） / 平台对应环节 / 挂载的内置技能
WORKFLOW = {
    "source": "同济博一《我的 Codex 论文辅助全流程》（Bilibili BV1cV3b67Ehs，2026-07-30）",
    "thesis": "用 AI 写论文，重要的不是某个工具，而是一整套可留痕、可回查的工作流。",
    "steps": [
        {"no": 1, "name": "真实可追踪的文献管理",
         "ai": "读本地文献库、生成脉络综述与单篇速览；不得自行去网页抓文献。",
         "human": "在专业文献调研站做深度检索，挑中的论文存入本地文献库。",
         "key": "文献必须真实、可当场点开核验，不能出现任何学术不端问题。",
         "stage": "文献调研（pipeline）",
         "skills": ["refs-traceable"]},
        {"no": 2, "name": "苏格拉底式问答打磨 idea 与架构",
         "ai": "像审稿人一样反复追问：最小命题、创新点取舍、操作性定义、gap 归类。",
         "human": "逐条给出可检验的回应，直到说不清的地方都被补齐。",
         "key": "先精读 10–20 篇本方向论文再问询；一个 idea 至少扛过 7 轮追问。",
         "stage": "苏格拉底问询（paperflow.socratic）",
         "skills": ["topic-inquiry"]},
        {"no": 3, "name": "按不同学科选 Skill 与写作规范",
         "ai": "按已判定的学科类别，套用该类别的结构、证据标准与表达规范。",
         "human": "先判定学科类别，再决定规范与工具链。",
         "key": "不同学科学术写作方法差别极大，禁止一套模板打天下。",
         "stage": "论文初稿生成（paperflow.paper_gen）",
         "skills": ["discipline-routing", "evidence-first"]},
        {"no": 4, "name": "AI 辅助科研绘图与数据分析",
         "ai": "由真实结果驱动脚本出图（matplotlib/300dpi）、生成结果表并做分析。",
         "human": "确认图与数字可溯源；生成模型只用于构图参考，最终必须重排。",
         "key": "没有数据能追溯的图绝不能进论文，这是科研诚信问题。",
         "stage": "实验执行/结果分析/图表（paperflow.exp_run → assets）",
         "skills": ["figure-integrity", "evidence-first"]},
        {"no": 5, "name": "论文展示：PPT 与演讲稿",
         "ai": "用前端类能力直接产出 HTML 演示，而不是套 PPT 模板。",
         "human": "定汇报口径、删冗余、补设计感。",
         "key": "展示材料与论文数据一致，不得出现论文中没有的结论。",
         "stage": "工作台 Skill：HTML 汇报幻灯（workbench.html_slides）",
         "skills": []},
        {"no": 6, "name": "每日 / 每周论文追踪",
         "ai": "按固定方向定向检索，产出日报/周报（值得关注的论文、脉络、可深化方向）。",
         "human": "设定方向与频率；方向变了就改配置。",
         "key": "这件事必须自动化、持续跑；省的不是时间，是意志力。",
         "stage": "工作台 Skill：每日论文雷达（workbench.daily_radar）+ 周期定时任务",
         "skills": ["refs-traceable"]},
    ],
    "final_note": "走完这套流程，一篇论文八九不离十能有个像样的样子——但论文还是要自己写。",
}

# ================================================================ 外部 Skill 清单（视频提炼，按用途分组）
# app 字段：是否与破晓平台能力重叠（已内置 → 平台用自身实现替代；参考 → 供用户自选安装）
EXTERNAL_SKILLS = {
    "install_philosophy": "别全装。一条主线 + 一两把小刀，其余先不装——能力有重叠，同时挂着会让模型同时听几套流程，反而不知道从哪一步进。",
    "groups": [
        {"name": "综合能力最强的 5 个（只装这 5 个也够用）", "items": [
            {"name": "nature-skills", "note": "作者认为综合能力最强，内含 15 个子 Skill，覆盖找观点→文献调研→写作→科研绘图全流程", "for": "想写 Nature 级别论文", "app": "reference"},
            {"name": "scientific-agent-skills", "note": "功能强大的工具包，含科学数据库、Python 科学包、数据分析与可视化", "for": "自然科学，尤其生物医学/化学", "app": "overlap"},
            {"name": "academic-research-skills-codex", "note": "作者自己最喜欢用，像审稿人一样做苏格拉底式问答", "for": "Idea 提炼 + 论文架构改进", "app": "overlap"},
            {"name": "codex-autoresearch", "note": "反复帮你跑实验、调参、改数据分析、跑脚本", "for": "计算机 / 人工智能", "app": "overlap"},
            {"name": "codex-claude-academic-skills", "note": "对中文用户友好", "for": "中文论文、偏人文方向", "app": "overlap"},
        ]},
        {"name": "按学科分流（写作环节）", "items": [
            {"name": "scientific-agent-skills / nature-skills", "note": "数据、实验链路、结果表述规范", "for": "自然科学/医学/生命科学/材料", "app": "reference"},
            {"name": "Auto-claude-code-research-in-sleep（ARIS）/ AI-Research-SKILLs", "note": "baseline 选择、实验设计、评估指标、LaTeX 与引用格式", "for": "计算机/AI/机器学习", "app": "overlap"},
            {"name": "academic-research-skills-codex / codex-claude-academic-skills / social-science-paper-writing-skill", "note": "理论框架、论证逻辑、综述组织、中文表达", "for": "人文/社科", "app": "overlap"},
        ]},
        {"name": "文献检索与整理", "items": [
            {"name": "Undermind", "note": "作者最常用：深度检索，边反问边收紧边界，返回可点开的论文链接", "for": "文献调研主力", "app": "reference"},
            {"name": "Elicit / Consensus", "note": "结构化摘要，快速看领域共识与分歧、证据结论聚合", "for": "快速浏览", "app": "reference"},
            {"name": "Connected Papers / ResearchRabbit / Litmaps", "note": "引文网络可视化，找文献与作者之间的关联", "for": "顺藤摸瓜找文献", "app": "reference"},
            {"name": "Zotero（+ 插件直连）", "note": "文献库；插件直连后可让 AI 读库、整理、总结、引用", "for": "文献库底座", "app": "overlap"},
        ]},
        {"name": "展示与绘图", "items": [
            {"name": "frontend-slides / frontend-design / impeccable", "note": "用 HTML 直接做演示；对齐、间距、收尾打磨", "for": "PPT 与演讲稿", "app": "reference"},
            {"name": "nature-skills 内科研绘图", "note": "Python 出图，已达可直接使用的精美度", "for": "论文插图", "app": "overlap"},
        ]},
        {"name": "周期任务（每日/每周追踪）", "items": [
            {"name": "Scheduled 周期任务", "note": "用对话方式创建定时任务，定期产出研究报告", "for": "每日/每周论文追踪", "app": "overlap"},
        ]},
    ],
}

# ================================================================ AI 边界与硬红线（限制）
BOUNDARIES = {
    "hard_lines": [
        "不让模型直接搜文献——反爬下拿不到全量、只能一篇篇点下载，效率极低；文献一律走「调研站 → 文献库 → 本地库」这条路。",
        "不让 AI 整图生成进论文——生成模型的整张图只能作构图参考，最终必须用矢量工具或绘图脚本重排。",
        "构思 idea 之前，先把最相关的 10–20 篇论文读透，再让 AI 参与对话。",
        "idea 至少要扛过 7–8 轮苏格拉底式追问，才允许动笔。",
    ],
    "boundaries": [
        "走完流程，论文八九不离十能有个像样的样子，但论文还是要自己写，不要太依赖。",
        "AI 最多只起辅助作用——创新性的想法、文字使用不当的地方，仍要自己去发现。",
        "论文必须自己看。只有自己多看论文，才能真正把知识汲取进来。",
    ],
    "anti_patterns": [
        "只讲单点（只教读论文或只做 PPT）——必须覆盖全流程。",
        "只列工具（堆一堆 Skill 不讲师门组合方式）——要说清每个阶段该用哪个。",
        "不讲风险（把 AI 当论文代笔）——最大的坑必须提前讲明。",
    ],
}


def list_skills():
    """给 UI 的只读视图。"""
    out = []
    for s in SKILLS:
        out.append({k: s[k] for k in ("id", "name", "stage", "description", "iron_law",
                                      "steps", "red_flags", "rationalizations")})
    return out


def state():
    return {"ok": True, "count": len(SKILLS), "skills": list_skills(),
            "workflow": WORKFLOW, "catalog": EXTERNAL_SKILLS, "boundaries": BOUNDARIES,
            "installed": [dict(v, id=k) for k, v in EXTERNAL_INSTALLED.items()],
            "meta_principles": [
                "证据先于断言：一切结论必须可溯源到真实产物。",
                "系统优于随意：先立判据与流程，再动手。",
                "简单优先：不为用不到的场景预先设计（YAGNI）。",
                "禁止占位：任何未定义内容都是失败，不是待办。",
                "留痕可回查：每个环节的输入、判据、产物都要能事后复查。",
            ]}


# ================================================================ 已装外部技能（内置进写作环节）
# 与上面的 EXTERNAL_SKILLS「推荐清单」不同：这里登记的是**已安装并注入流程**的外部技能。
# 注入方式：prefix(id) 先查内置思考方向（SKILLS），查不到再回落到本表——注入的是**蒸馏铁律**，
# 完整技能正文见各自 dir（~/.workbuddy/skills/<id>/SKILL.md）。
EXTERNAL_INSTALLED = {
    # ---------------------------------------------------------- 鸭博士进阶版（2026-10-14）
    # 来源：~/.workbuddy/skills/yaboshi（用户级元技能，name=鸭博士进阶版）
    #   基础 12 技能 = HKUSTDial/Supervisor-Skills（CC BY-NC-SA 4.0 非商业）
    #   第 13 个 = anti-defensive-writing（Adkid-Zephyr，MIT，叙事/修辞层）
    # 定位：**论文方法论层**（构思→骨架→写作→图表→润色→叙事→审查→返修）。
    # 不替代破晓的取数/版式/门禁管线——凡「数字/格式」一律以破晓门禁为准。
    # 挂载理由（来自 2026-10-07 两篇 IEEE Access 稿的实测缺陷）：
    #   摘要与结论自相矛盾、参考文献凑数且与主题无关、方法定义与公式凭空编造。
    #   这三类都不是版式问题，是**方法论缺失**，故把鸭博士的证据门控与§〇规则前置注入。
    "yaboshi": {
        "name": "鸭博士进阶版（科研论文全流程方法论）",
        "source": "~/.workbuddy/skills/yaboshi · 基础12=HKUSTDial/Supervisor-Skills(CC BY-NC-SA 4.0)"
                  " + anti-defensive-writing(MIT)",
        "dir": "~/.workbuddy/skills/yaboshi",
        "stage": "⑥ 论文写作 / ⑧ 盲审 / 润色",
        "installed": "2026-10-14",
        "iron_law": "证据门控 + 修辞与事实分离：每条实质断言（数字、方法定义、公式、引用）都必须能溯源到"
                    " results.json、实验代码或本地文献库，找不到出处就不写；"
                    "**修辞层**可优化表达与叙事顺序，**事实层**一律如实披露——"
                    "不得删除/淡化/隐瞒与核心结论相悖的结果，不得数据后重定义问题（HARKing）。",
        "steps": [
            "§〇 冲突消解（最重要）：修辞层可用 anti-defensive-writing 讲清优势；事实层一律如实披露。"
            "对 Negative Result / 主动报告自相矛盾结果的稿件（如 CORAL 校准反而加剧迁移损失），"
            "「不说输」「不提炼不利结果」**不适用**，只采纳修辞层建议。",
            "单一贡献叙事：全篇只围绕一个可检验的核心贡献，按「背景 → 缺口 → 方法 → 证据 → 结论」一条线组织；"
            "Introduction 用四段式，摘要 180–250 词给问题、方法、关键数字与结论。",
            "内部一致性（本次重点）：写完必须逐条核对 摘要 ↔ 正文 ↔ 表格 ↔ 图 ↔ 结论 五处的同一指标，"
            "数字与结论方向必须一一对得上；摘要说有效而结论说无效这类互斥断言属于**阻断级**缺陷。",
            "参考文献相关性（本次重点）：每条引用必须**支撑正文的具体断言**且与主题直接相关；"
            "不相关的条目宁缺勿滥——凑数引用会被审稿人一眼识破，且构成学术不端风险。",
            "方法定义与公式不得编造：提到某方法（如 CORAL）必须写对其全称与原始含义，"
            "公式必须来自实验代码或已发表原文，禁止凭印象拼凑。",
            "语言纯净：英文稿全文不得出现中文字符（含 Index Terms 与正文夹入的中文词组）；"
            "不得残留 Markdown 锚点 [x](#y)、LaTeX 定界符 $ / $$、# 标题标记。",
            "顺序约束：叙事优化（5b）必须在润色（5）之后、投稿前审查（6）之前，且事实已冻结时执行；"
            "结构未稳或数据未定稿时不要跑 5b。",
        ],
        "red_flags": [
            "摘要与结论对同一方法给出互斥判断（一处说有效、一处说无效）",
            "为凑引用数量把不相关文献塞进参考文献表（如舆情论文引「商务日语教学」「介词认知语义」）",
            "凭印象写错方法全称或编造公式（把 CORAL 说成 Calibration of Uncalibrated Deep Learning Models）",
            "用修辞手段淡化/删除与核心结论相悖的实验结果",
            "英文正文里夹入中文词组（performance of舆情认知任务 models）",
            "事实未冻结就做叙事优化，拿修辞掩盖尚未想清楚的问题",
        ],
        "rationalizations": [
            ("多引几篇显得文献调研充分", "不相关引用会被审稿人一眼识破，且构成学术不端风险；宁缺勿滥。"),
            ("摘要往好里写、结论里再承认局限就行", "摘要与结论互斥是阻断级缺陷，审稿人最先对这两处。"),
            ("方法定义差不多就行", "写错方法全称/公式等于暴露没读过原文，直接损害可信度。"),
            ("不利结果先不写，等返修再说", "隐瞒相悖结果是 HARKing；如实披露反而能成为方法论贡献。"),
        ],
    },

    "ml-paper-writing": {
        "name": "ML 论文写作（ml-paper-writing）",
        "source": "Orchestra-Research/AI-Research-SKILLs · 20-ml-paper-writing/ml-paper-writing（MIT）",
        "dir": "~/.workbuddy/skills/ml-paper-writing",
        "stage": "⑥ 论文写作",
        "installed": "2026-09-18",
        "iron_law": "引文零幻觉 + 单一贡献：正文每条引用都必须来自系统给定的可引用清单（本地文献库），"
                    "清单外一律不写；全篇围绕一个可检验的核心贡献，按「背景→缺口→方法→证据→结论」一条线组织。",
        "steps": [
            "标题/摘要先定：一句话说清「用什么方法解决什么问题、与谁比、好在哪里」；摘要 180–250 词给问题、方法、关键数字与结论。",
            "单一贡献叙事：全篇只围绕一个核心贡献；Introduction 用「背景 → 缺口 → 我们的做法 → 贡献清单」四段式。",
            "审稿人优先：方法与实验必须可复现（数据/划分/种子/指标定义齐全），主表列出全部基线/消融，不只报最好一组。",
            "图表自明：图题表题 + 坐标轴标签与单位 + 图例齐备，正文按编号引用（如「如图1所示」），表格用三线表。",
            "写作风格：主动语态、短句、具体数字；删掉 novel / first-ever / 显著提升 这类无据宣称。",
            "数字可溯源：正文出现的每个指标数字都必须能在 results.json 找到来源；引用只用系统给定的可引用清单。",
        ],
        "red_flags": [
            "凭记忆编造参考文献 / DOI（AI 引文错误率极高）",
            "正文引用编号不在可引用清单内",
            "主表只报最好一组结果、隐瞒不显著结果",
            "Abstract 里出现正文没有的结论或数字",
            "用 novel / state-of-the-art 等形容词替代具体对比",
        ],
        "rationalizations": [
            ("引用看起来对就行", "编造引文会被 desk reject 甚至撤稿，风险远大于省下的核对时间。"),
            ("论文写得越全越好", "审稿人只读摘要、图表与结论；面面俱到反而稀释唯一贡献。"),
            ("先写上数字，回头再核", "数字必须在写作时就来自 results.json，事后核对成本极高。"),
        ],
    },

    # ---------------------------------------------------------- 投稿前审核流水线（2026-10-06）
    # 来源：~/.workbuddy/skills/review-driven-paper-revision（agent_created，本机自建）
    # 主skill 调度三路子 skill 构成完整流水线；破晓的 review 环节一次只能注入一条，
    # 故拆为「主控铁律 + 三路审核细则」四条，用 review-audit 前缀挂载。
    "review-audit": {
        "name": "投稿前审核流水线（review-driven-paper-revision）",
        "source": "本机自建 review-driven-paper-revision · 2026-10-06 蒸馏",
        "dir": "~/.workbuddy/skills/review-driven-paper-revision",
        "stage": "⑧ 盲审",
        "installed": "2026-10-06",
        "iron_law": "审核意见是线索不是判决：每条必须回原文/原始数据抽查复核后才可采纳；"
                    "编辑只改表述不动数字（数值由实验决定），改完必须证明数值零漂移。",
        "steps": [
            "每条意见必须带定位（章节号 / 表号 / 图号 / 引用原句），不接受「建议加强实验」这类无法执行的措辞。",
            "单独排查两类高危问题：① 过度声称——是否把「某档位/某模式成立」写成普遍结论，须逐档复算；"
            "② 内部一致性——摘要 vs 正文 vs 表格 vs 图，数字是否一一对得上。",
            "三路审核互不依赖、并行进行：模拟同行评审（Major/Minor 分级）／引文核验（逐条真伪 + 撤稿筛查）／"
            "统计报告审查（实验单元、重复数、不确定性、多重比较、图注口径）。",
            "审稿人称某数字「无出处」时，先 grep 全文确认确实没有支撑，再改；"
            "同时读实验代码核实审稿人对方法的推断是否成立。",
            "若某核心主张被指为「由构造决定」而非测量，先找已落盘的中间产物复用已训练模型补实验，"
            "复用前必须做管线自检（重算已知场景并与记录值逐位比对，吻合才继续），"
            "口径漂移会让新数字与全文不可比。",
            "收紧过度声称时给具体改法：绝对否定加范围限定 + 补定位对照段；无出处的普遍前提换成"
            "「本文假设的」；子集结论展开为具体档位；等价性断言改为「不可分辨 + 不主张等价」；"
            "定义性论证标明 structural / by construction；制度建议加「motivate, but cannot establish」。",
            "改完跑零漂移守卫：提取两份文件全部数值 token 比对，"
            "「消失的数值」必须为空或全部是故意修正的，「新增的数值」应全部可解释——"
            "原有数值无故消失或改变即属越权，立即回滚重改。",
        ],
        "red_flags": [
            "照抄审稿人的措辞当结论（他说「不显著」就直接写不显著，没自己复算）",
            "不抽查复核就批量采纳审核意见（意见是线索，采纳前必须验证）",
            "为了让主张更好看而改动数值（编辑无权改数字，只能改表述）",
            "给出「建议加强实验」这类无定位、不可执行的意见",
            "只改口径不补实验却不主动告知作者这会削弱主张强度",
            "补实验时重训模型（引入随机性，新结果与论文其他数字不同源）",
        ],
        "rationalizations": [
            ("审稿人说得有道理，直接照改", "本次实测抽查 5 处 5 处属实，但仍有整份报告认错文件的情况；不抽查就改，等于把幻觉写进论文。"),
            ("数字改小一点更稳妥", "数值由实验决定。改数字就是伪造，且一旦原文与结果文件对不上，整篇的可信度归零。"),
            ("意见太多，先改最明显的几条", "漏改的那条可能正是审稿人的 blocking 项；且部分意见互相依赖，只改一半会自相矛盾。"),
        ],
    },
    "review-simulator": {
        "name": "模拟同行评审（nature-reviewer）",
        "source": "本机自建 nature-reviewer · 2026-10-06 蒸馏",
        "dir": "~/.workbuddy/skills/nature-reviewer",
        "stage": "⑧ 盲审",
        "installed": "2026-10-06",
        "iron_law": "只依据稿件事实与本地来源评审，不编造缺陷也不奉承；每条实质意见须有稳定 ID、"
                    "可核查的 claim_pointer 与 evidence_pointer，找不到位置就标注缺失而不是编一个。",
        "steps": [
            "按 originality / scientific importance / interdisciplinary readership / "
            "technical soundness / readability 五轴评审，技术关注点分类法只作覆盖清单，不替代五轴。",
            "每条实质意见分Major / Minor；仅当「该问题不解决则中心论点无法成立」才标 Blocking，Minor 一律不阻断。",
            "不设问题配额：某级别若没有有据的缺陷就明说没有，不为凑数编造。",
            "先冻结每份独立报告再横向比较，重复或分歧是独立评审的证据，不得为制造多样性而抹平。",
            "措辞专业但保持锐利：严重度来自对论点的影响，不来自敌意用词。",
        ],
        "red_flags": [
            "编造稿件里不存在的缺陷以显得评审细致",
            "找不到位置却给出看似精确的定位",
            "把所有意见都标成 blocking（等于没分级）",
            "为凑满问题数量而发明问题",
        ],
        "rationalizations": [
            ("多提问题显得认真", "无据的问题会被作者逐条驳回，反而降低这份评审的可信度；宁可少而准。"),
        ],
    },
    "review-citation-check": {
        "name": "引文核验（nature-academic-search）",
        "source": "本机自建 nature-academic-search · 2026-10-06 蒸馏",
        "dir": "~/.workbuddy/skills/nature-academic-search",
        "stage": "⑧ 盲审",
        "installed": "2026-10-06",
        "iron_law": "引文零幻觉：正文每条引用都必须真实存在且支撑所引断言；"
                    "无法核实的引用一律标为待核验，绝不凭印象补全作者、刊名、年份、页码或 DOI。",
        "steps": [
            "逐条核验：作者、题名、刊名/会议、年份、卷期页、DOI 是否存在且互相一致。",
            "核验引用与断言的对应关系——文献真实存在不等于支撑该句，二者都要查。",
            "做撤稿与更正筛查（retracted / corrected / expression of concern），"
            "IEEE 明确会因引用撤稿论文而退稿。",
            "查孤儿引用：只列不引（正文从未引用）与只引不列（引用编号在文献表里不存在）都要点名。",
            "缺失字段如实标为待核验或请作者补充可信材料，不填占位值。",
        ],
        "red_flags": [
            "凭记忆补全参考文献的作者、刊名、年份、页码或 DOI",
            "文献真实存在就默认它支撑所引断言（不查对应关系）",
            "跳过撤稿筛查",
            "文献表里出现正文从未引用的条目（孤儿）而不清理",
        ],
        "rationalizations": [
            ("这条引用看起来很合理", "AI 编造 DOI 的比例极高，且编造的引用几乎无法被作者自查发现，必须逐条核。"),
            ("撤稿筛查太麻烦，跳过", "引用撤稿论文是明确的退稿级风险，成本远低于撤稿本身。"),
        ],
    },
    "review-statistics": {
        "name": "统计报告审查（nature-statistics）",
        "source": "本机自建 nature-statistics · 2026-10-06 蒸馏",
        "dir": "~/.workbuddy/skills/nature-statistics",
        "stage": "⑧ 盲审",
        "installed": "2026-10-06",
        "iron_law": "独立实验单元就是 n：不得把格、视野、重复读数、谱、模型轮次或技术复现"
                    "当作独立样本；优先报效应量、不确定区间、样本量与精确检验定义，而非只报显著性。",
        "steps": [
            "先分离三件事：测了什么、分析的单位是什么、声称的推断是什么。",
            "明确 n 与重复层级：独立实验单元 / 生物重复 / 技术重复 / 重复测量 / 格或子样本 / 汇总值，逐一分开。",
            "把每条结果主张映射到分析：比较或模型、检验族、假设、校正策略、效应估计、不确定度、精确 p 值口径。",
            "检查常见失效模式：嵌套数据、多重比较、格级测量、交互断言、相关与回归、离群点、小样本、只谈显著性。",
            "核对报告完整性：方法与结果是否给出足够信息让人复现；缺信息标 AUTHOR_INPUT_NEEDED，不编造样本量、"
            "检验、软件版本、校正规则、排除规则、随机化与盲法。",
            "与具体期刊/研究类型的指南冲突时，以更具体的来源为准并注明用了哪个来源。",
        ],
        "red_flags": [
            "把格/子样本/技术重复当作独立样本量报 n",
            "只报 p 值不报效应量与不确定区间",
            "多重比较不做校正也不声明",
            "编造样本量、检验方法、软件版本或排除规则",
            "图注里的统计口径与正文表述不一致",
        ],
        "rationalizations": [
            ("格子很多，样本量当然也大", "格内样本通常高度相关，当成独立样本会严重高估统计功效，这是最常见的隐性造假。"),
            ("p < 0.05 就够了", "不报效应量的话，读者无法判断这个差异在实践中是否重要，也无法评估不确定性。"),
        ],
    },
}


def prefix(skill_id, extra=""):
    """生成注入 system prompt 的技能前缀：先查内置思考方向，再回落到已装外部技能。"""
    s = _BY_ID.get(skill_id)
    if s:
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
    e = EXTERNAL_INSTALLED.get(skill_id)
    if not e:
        return extra
    lines = [
        "【外部技能·已内置】%s　来源：%s" % (e["name"], e["source"]),
        "铁律：%s" % e["iron_law"],
        "必做：",
    ]
    lines += ["- %s" % x for x in e["steps"]]
    lines += ["红线（出现任意一条即为不合格输出）："] + ["- %s" % x for x in e["red_flags"]]
    lines += ["常见借口与反驳："] + ["- 「%s」→ %s" % (a, b) for a, b in e["rationalizations"]]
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
# 正文残留物：模型把「引用编号清单」当正文写出来，或整行只剩一串引用编号
_JUNK_TEXT = re.compile(r"参考文献引用编号|引用编号\]|\[编号\]|待补充参考文献")
_JUNK_LINE = re.compile(r"^\s*(?:\[\d{1,3}\]\s*)+$", re.M)
# 头部块混入正文：模型把「题目 / English Title」这类版式标记当成正文段落写进 Abstract 等位置
_HEADER_JUNK = re.compile(r"^\s*#{1,4}\s*(论文题目|English\s+Title|标题|Title)\s*[:：]?.*$", re.I | re.M)
# 版式占位符（终稿交付物里出现即为不合格）：作者/单位未填
_PLACEHOLDER_AUTHOR = re.compile(r"作者姓名\s*[（(]\s*请填写\s*[）)]|[（(]\s*单位\s*[,，]\s*城市\s+邮编\s*[）)]")
# Abstract 段内的中文字符（中英摘要混排 → 交付物第一页即出错）
# v1.15.1 修订：原正则硬要求 `\n# Abstract\n` 这种 Markdown 标题式写法。
# 实测 IEEE Access 稿 p004 的摘要是「Abstract—」后**同一行**直接写正文、且压根没有
# Markdown 标题行 → 正则匹配不到 → 返回 0 → check_hygiene 谎报「正文干净」，
# 而 format_report 却如实抓到「英文摘要段混入中文 196 字」。门禁与版式自检结论打架。
# 现改为「先定位 Abstract 标记，再截断到下一个章节标记」，不依赖 Markdown 标题。
_EN_ABS_START = re.compile(r"(?:^|\n)\s*(?:#{1,3}\s*)?(?:Abstract|ABSTRACT)\s*(?:—|–|-|:)?\s*")
# 截断标记：**真正的正文章节**才截断。
# 注意不能「见 `##` 就停」——英文 IEEE 稿里常残留 `## 中文摘要` / `## 关键词` / `## 英文题目`
# 这类中文前置节（实测 t1791294475373 的终稿就是如此），若一见 ## 就截断，
# 摘要区会停在空的 `## Abstract` 上，中文污染反而被完整跳过。
_EN_ABS_END = re.compile(
    r"\n\s*(?:#{1,3}\s*)?"
    r"(?:\d{1,2}\.?\s+[A-Za-z]"          # 1 Introduction / 2. Related Work
    r"|[IVX]{1,5}\.\s+[A-Za-z]"          # I. INTRODUCTION
    r"|INTRODUCTION\b"
    r"|Index\s+Terms\s*(?:—|:|–)"
    r"|Keywords?\s*(?:—|:|–))", re.I)


def _abstract_cjk(text):
    """英文摘要段内的中文字符数（>15 视为中英混排污染）。

    多策略定位摘要区：不要求 Markdown 标题，兼容 IEEE 的 `Abstract—` 同行写法。
    """
    t = text or ""
    m = _EN_ABS_START.search(t)
    if not m:
        return 0
    seg = t[m.end():]
    m_end = _EN_ABS_END.search(seg)
    if m_end:
        seg = seg[:m_end.start()]
    # 摘要区过长说明截断失败（正文被整段算进来），限制在 4000 字符内避免误判
    return len(re.findall(r"[\u4e00-\u9fff]", seg[:4000]))


def check_plan(text):
    """实验方案/脚本的占位符扫描（no-placeholder-plan）。"""
    hits = sorted({m.group(0) for m in _PLACEHOLDER.finditer(text or "")})
    return {"ok": not hits, "skill": "no-placeholder-plan", "hits": hits[:20],
            "note": "方案含 %d 类占位/含糊表述" % len(hits) if hits else "无占位符"}


def check_numbers(paper_md, results):
    """数字溯源（evidence-first）：论文中的指标数字必须能在 results.json 找到。

    口径（v1.14.1 修订，修正早期版本的大面积误报）：
      · 池子取自**整个 results.json 的全深度**（含 per_seed 与所有分组/嵌套），
        不再只看 aggregate —— 早期只扫 aggregate，导致论文里合法的逐 seed/分组
        数字被误判为"无来源"（实测单篇误报 56 个），门禁因此形同噪声；
      · 小数 ↔ 百分数双向互认（0.9258 与 92.58 等价），允许 1–5 位四舍五入；
      · 过滤 nan / inf，避免空组（如 single_variable_auc=nan）污染比对；
      · 只核查**小数**（整数与年份误命中率过高）；只有 1 位小数的粗值（如 0.5）不判。
    """
    if not results:
        return {"ok": False, "skill": "evidence-first", "note": "缺少 results.json，无法核对数字"}
    pool = set()

    def _add(f):
        try:
            f = float(f)
        except Exception:
            return
        if f != f or f in (float("inf"), float("-inf")):      # nan / inf 不参与比对
            return
        for r in (1, 2, 3, 4, 5):
            pool.add(round(f, r))              # 允许合理四舍五入的写法
            pool.add(round(f / 100.0, r))      # 允许百分数写法（92.58 → 0.9258）

    def _walk(v):
        if isinstance(v, dict):
            for x in v.values():
                _walk(x)
        elif isinstance(v, (list, tuple, set)):
            for x in v:
                _walk(x)
        elif isinstance(v, bool):
            return
        elif isinstance(v, (int, float)):
            _add(v)
        elif isinstance(v, str):
            for m in re.findall(r"-?\d+(?:\.\d+)?", v):
                _add(m)

    _walk(results)                             # 全深度，不只 aggregate
    # V140 修订：核查范围排除**参考文献节**。
    #   原因：`_REF_SEC` 在 check_refs 里已用来切正文，但 check_numbers 原来
    #   直接扫全文，把文献标识符当成实验数字判为「无来源」。实测误报 8 个：
    #     10.1007/ 10.1145/ 10.1145/3548606.3560418  (DOI)
    #     2211.09527 / 2311.17035 / 2511.21752 / 2012.07421  (arXiv 编号)
    #     1.565  (aclanthology 编号)
    #   这些不是实验数据，且 IEEE Access 规范**要求**参考文献带 DOI/链接——
    #   为过门禁删链接是本末倒置。正确做法是把文献节排除出实验数字核查范围。
    #   注意：DOI/arXiv 仍会被 check_refs 的链接/DOI 规则单独校验，两处职责不重叠。
    text = paper_md or ""
    text = _REF_SEC.split(text)[0] if _REF_SEC.search(text) else text
    # 协议/标准号不是实验数字：IEEE 802.11 / 802.15.4、RFC 编号等（实测把正文里
    # 的「IEEE 802.11」当编造数字误报，导致一篇干净稿被 numbers 门禁拦下）。
    text = re.sub(r"\b802\.\d+(?:\.\d+)?\b", " ", text)
    text = re.sub(r"\bRFC\s*\d+\b", " ", text, flags=re.I)
    text = re.sub(r"\bCVE-\d{4}-\d{4,}\b", " ", text, flags=re.I)
    nums = re.findall(r"\d+\.\d+", text)
    suspicious = []
    for raw in nums:
        try:
            f = float(raw)
        except Exception:
            continue
        if len(raw.split(".")[-1]) < 2:        # 只有 1 位小数的粗值（年份、约数）不判
            continue
        cands = {round(f, r) for r in (1, 2, 3, 4, 5)}
        if cands & pool:
            continue
        suspicious.append(raw)
    uniq = sorted(set(suspicious), key=lambda x: float(x))
    return {"ok": not uniq, "skill": "evidence-first", "total_numbers": len(nums),
            "pool_size": len(pool), "unsourced": uniq[:25],
            "note": ("发现 %d 个在 results.json 全深度中查不到来源的数字（疑似编造或结果未落盘）"
                     % len(uniq)) if uniq
                    else "论文数字均可溯源（可比对值 %d 个）" % len(pool)}


def check_hygiene(paper_md):
    """产物卫生（artifact-hygiene）：正文不得含过程痕迹、版式标记混入、中英摘要混排、未填占位符。"""
    text = paper_md or ""
    fences = len(_FENCE.findall(text))
    echoes = len(_REVIEW_ECHO.findall(text))
    todos = sorted({m.group(0) for m in _FAKE_TODO.finditer(text)})
    junk = sorted({m.group(0).strip() for m in _JUNK_TEXT.finditer(text)})
    n_junk_line = len(_JUNK_LINE.findall(text))
    if n_junk_line:
        junk.append("纯引用编号行 ×%d" % n_junk_line)
    headers = sorted({m.group(0).strip() for m in _HEADER_JUNK.finditer(text)})
    author_ph = sorted({m.group(0) for m in _PLACEHOLDER_AUTHOR.finditer(text)})
    cjk_en = _abstract_cjk(text)
    # v1.15.1：英文正文里夹入中文词组（实测 p004 出现 `performance of舆情认知任务 models`）。
    # 口径：整行以拉丁字母为主（≥20 个且占比 >50%）却含连续 ≥2 个汉字 → 记为混排行。
    # 只在累计 >2 行时报，避免个别语种混合条目（如中英双写刊名）造成噪声。
    en_cjk = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if len(s) < 20:
            continue
        n_lat = len(re.findall(r"[A-Za-z]", s))
        if n_lat >= 20 and n_lat > len(s) * 0.5 and re.search(r"[\u4e00-\u9fff]{2,}", s):
            en_cjk.append(s[:80])
    titles = [ln.strip() for ln in text.splitlines() if ln.startswith("## ")]
    dup = sorted({t for t in titles if titles.count(t) > 1})
    bad = (fences + echoes + len(todos) + len(junk) + len(dup)
           + len(headers) + len(author_ph) + (1 if cjk_en > 15 else 0)
           + (1 if len(en_cjk) > 2 else 0))
    probs = []
    if fences:
        probs.append("代码栅栏 %d" % fences)
    if echoes:
        probs.append("评审回显 %d" % echoes)
    if todos or junk:
        probs.append("待办/残留 %d" % len(set(todos) | set(junk)))
    if dup:
        probs.append("重复标题 %d" % len(dup))
    if headers:
        probs.append("版式标记混入正文 %d 处（%s）" % (len(headers), "、".join(headers[:3])))
    if author_ph:
        probs.append("作者/单位占位符未填 %d 处" % len(author_ph))
    if cjk_en > 15:
        probs.append("英文摘要段混入中文 %d 字（中英混排）" % cjk_en)
    if len(en_cjk) > 2:
        probs.append("英文正文夹入中文词组 %d 行（如「%s」）" % (len(en_cjk), en_cjk[0][:50]))
    return {"ok": bad == 0, "skill": "artifact-hygiene", "fences": fences,
            "review_echoes": echoes, "todos": sorted(set(todos) | set(junk)), "dup_titles": dup[:10],
            "headers": headers[:8], "author_placeholders": author_ph[:4], "en_abstract_cjk": cjk_en,
            "en_line_cjk": len(en_cjk), "en_line_samples": en_cjk[:3],
            "note": "正文污染：" + "；".join(probs) if probs else "正文干净"}


# ---------------------------------------------------------------- 文献可溯源（refs-traceable）
_CITE = re.compile(r"\[(\d{1,3}(?:\s*[-,，、]\s*\d{1,3})*)\]")
_REF_LINE = re.compile(r"^\s*\[(\d{1,3})\]", re.M)
# v1.15.1 修订：`#{1,3}\s*` 是**必选**（1~3 个 #），IEEE 稿的 `REFERENCES` 是纯大写、
# 无 Markdown 标记的行标题 → 匹配不到 → check_numbers 没能排除文献节 →
# 27 个 DOI/编号数字（10.11834、2026.143216 等）被当成「编造的实验数字」误报，
# 而 IEEE Access 规范本身**要求**参考文献带 DOI。现在把 # 改为可选，并兼容行尾无换行。
_REF_SEC = re.compile(r"\n\s*(?:#{1,3}\s*)?(?:参考文献|References)\s*(?=\n|$)", re.I)
_IMG_REF = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")
# Markdown 锚点链接 `Figure [1](#fig1)` —— 交付的纯文本稿里必须剥成 `Figure 1`
_MD_ANCHOR = re.compile(r"\[([^\]]*)\]\(#[^)\s]*\)")
# 正文按编号的图引用：Fig. 1 / Figure 2 / 图 3（IEEE 正文不用 Markdown 图片语法）
_FIG_REF_NUM = re.compile(r"(?:Fig(?:ure)?\.?\s*|图\s*)(\d{1,2})\b", re.I)


def _cite_ids(text):
    out = set()
    for m in _CITE.finditer(text or ""):
        for part in re.split(r"[-,，、]", m.group(1)):
            part = part.strip()
            if part.isdigit():
                out.add(int(part))
    return out


# ---------------------------------------------------------------- 主题相关性（v1.15.1 新增）
# 背景：IEEE Access 稿 p004 的 20 条参考文献里混进了「翻译意识形态与话语（1895-1911 文学翻译）」
# 「大语言模型在商务日语教学中的应用」「介词 through 的认知语义分析」「现代思辨哲学研究」等
# 与「LLM 注入 + 舆情认知」毫不相干的条目——纯为凑数从文献库抓取。
# 这是审稿人一眼就能识破的硬伤，且构成学术不端风险；原 check_refs 只查「有没有引」，
# 完全不查「引得对不对」，故新增本项。
_EN_STOP = {
    "this", "that", "these", "those", "with", "from", "have", "has", "been", "which", "their",
    "there", "about", "into", "based", "using", "study", "research", "paper", "approach",
    "method", "methods", "novel", "analysis", "model", "models", "learning", "network",
    "networks", "data", "dataset", "datasets", "system", "systems", "framework", "result",
    "results", "proposed", "performance", "evaluation", "experiment", "experiments", "work",
    "works", "review", "survey", "toward", "towards", "under", "over", "between", "through",
    "while", "however", "therefore", "moreover", "further", "furthermore", "also", "only",
    "some", "any", "all", "such", "both", "each", "other", "than", "then", "when", "where",
    "what", "how", "why", "for", "and", "the", "was", "were", "are", "not", "but", "can",
    "may", "our", "its", "does", "did", "show", "shows", "shown",
}


def _topic_terms(topic, extra=""):
    """主题实词（英文单词 + 中文 2-gram），用于参考文献相关性判定。

    只取题目会太窄：相关文献常常不含题目原词（方法名 CORAL、数据集 WILDS/PHEME、
    「domain adaptation」「adversarial」这些同领域术语都不在题目里），
    实测 12 条确实相关的引用里有 9 条被误判为不相关。故把**摘要区与结论区**也并入词源。
    """
    src = (topic or "") + " " + (extra or "")
    terms = set()
    for w in re.findall(r"[A-Za-z][A-Za-z\-]{3,}", src):
        w = w.lower().strip("-")
        if w and w not in _EN_STOP:
            terms.add(w)
            # 连字符复合词（task-shift / generalization-oriented）拆开也各收一份，
            # 否则 "domain generalization" 匹配不上 "generalization-oriented"
            for part in w.split("-"):
                if len(part) >= 4 and part not in _EN_STOP:
                    terms.add(part)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", src):
        for i in range(len(seg) - 1):
            terms.add(seg[i:i + 2])
    return terms


def _ref_offtopic(refs, terms):
    """返回与主题无任何实词重合的参考文献序号（1-based）。中英文条目分别用各自的词表比对。"""
    if not terms:
        return []
    zh_terms = {t for t in terms if re.search(r"[\u4e00-\u9fff]", t)}
    en_terms = terms - zh_terms
    off = []
    for i, r in enumerate(refs, 1):
        s = r or ""
        if not s.strip():
            continue
        n_zh = len(re.findall(r"[\u4e00-\u9fff]", s))
        is_zh = n_zh > len(s) * 0.15
        pool = zh_terms if is_zh else en_terms
        if not pool:
            # 词表无法判定该语种。**英文稿却引了中文条目**本身就是不相关信号
            # （IEEE 英文稿不应引「商务日语教学」「介词认知语义」这类中文文献）。
            # 反向（中文稿引英文文献）属正常，不判。
            if is_zh and not zh_terms:
                off.append(i)
            continue
        low = s.lower()
        if not any(t in low for t in pool):
            off.append(i)
    return off


def check_refs(paper_md, refs, topic=""):
    """文献可溯源（refs-traceable）：正文引用编号必须来自真实参考文献清单，且清单条目须带可核验链接。

    v1.15.1 新增**主题相关性**（topic 为论文题目）：与主题无任何实词重合的条目会被标为
    「疑似不相关」，超过 1/3（或 >3 条）即判不通过。
    """
    text = paper_md or ""
    refs = [r if isinstance(r, str) else (r.get("text") or "") for r in (refs or [])]
    # 参考文献节自身不算"正文引用"
    body = _REF_SEC.split(text)[0] if _REF_SEC.search(text) else text
    ref_ids = {int(m.group(1)) for m in _REF_LINE.finditer("\n".join(refs))}
    cited = _cite_ids(body)
    unsourced = sorted(cited - ref_ids)
    orphan = sorted(ref_ids - cited)
    no_link = [r for r in refs if not re.search(r"https?://|doi\.org|10\.\d{4,9}/", r)]
    # 主题词源 = 题目 + 摘要区 + 结论区（只取题目太窄，见 _topic_terms 注释）
    _extra = ""
    _ma = _EN_ABS_START.search(text)
    if _ma:
        _seg = text[_ma.end():]
        _me = _EN_ABS_END.search(_seg)
        _extra += (_seg[:_me.start()] if _me else _seg)[:3000]
    _mc = _CONC_START.search(text)
    if _mc:
        _extra += " " + text[_mc.end():][:3000]
    offtopic = _ref_offtopic(refs, _topic_terms(topic, _extra))
    problems = []
    if not refs:
        problems.append("参考文献清单为空（需先做文献调研并入库）")
    if unsourced:
        problems.append("正文引用编号不在清单内：%s" % "、".join(str(i) for i in unsourced[:10]))
    if no_link:
        problems.append("%d 条参考文献没有可核验链接/DOI" % len(no_link))
    # 「只列不引」：清单里未被正文引用的条目超过 1/3（或 >2 条）即报——期刊编辑会挑
    if orphan and len(orphan) > max(2, len(ref_ids) // 3):
        problems.append("清单有 %d 条参考文献未在正文引用（只列不引）" % len(orphan))
    note = "；".join(problems) if problems else \
        "引用可溯源：正文引用 %d 处，清单 %d 条，全部可核验且无只列不引" % (len(cited), len(refs))
    # 「引得对不对」只作**提示、不阻断**：相关性本质需要语义理解，词项重合只是线索。
    # 实测同一算法在「12 条全相关」的稿上误报 9 条，在「20 条凑数」的稿上能抓到十几条——
    # 当判决会误杀合格稿，当线索能提醒人工核对。遵循鸭博士「审核意见是线索不是判决」。
    if offtopic and len(offtopic) > max(3, len(refs) // 3):
        note += "（提示：第 %s 条与主题无实词重合，建议人工核对是否为凑数引用）" \
                % "、".join(str(i) for i in offtopic[:12])
    return {"ok": not problems, "skill": "refs-traceable",
            "refs": len(refs), "cited": len(cited), "unsourced": unsourced[:20],
            "orphan": orphan[:10], "no_link": len(no_link), "offtopic": offtopic[:15],
            "note": note}


def check_figures(paper_md, figures):
    """图表可溯源（figure-integrity）：正文引用的每个图文件都必须由脚本产出并真实存在。

    v1.15.1 修订（来自 IEEE Access 稿 p004 的实测）：
      · 正文写的是 `Figure [1](#fig1)` 这类 **Markdown 锚点**，原 `_IMG_REF` 会把锚点里的
        `#` 抓出来当文件名 → missing 报成 `["#"]`，既没抓到真问题又制造噪声。
        现先剥离锚点再匹配图片引用；
      · IEEE 正文的图引用是 `Fig. 1` / `Figure 2` 而非 Markdown 图片语法，原逻辑**完全看不见**，
        于是「参考文献里写 Figure 1、实际一张图都没有」这种硬伤被漏过。
        现用 `_FIG_REF_NUM` 抽取正文图号，与真实出图数量对账。
    """
    text = _MD_ANCHOR.sub(r"\1", paper_md or "")
    figs = figures or []
    have = set()
    for f in figs:
        p = f.get("path") if isinstance(f, dict) else str(f or "")
        if p:
            have.add(os.path.basename(p).replace("\\", "/"))
    used = {os.path.basename(u).split("?")[0] for u in _IMG_REF.findall(text)}
    missing = sorted(u for u in used if u and u not in have)
    # 正文按编号引用的图号（Fig. N / Figure N / 图 N）
    body = _REF_SEC.split(text)[0] if _REF_SEC.search(text) else text
    nums = sorted({int(n) for n in _FIG_REF_NUM.findall(body) if n.isdigit()})
    problems = []
    if not figs:
        problems.append("图目录为空（论文必须由真实结果出图）")
        if nums:
            problems.append("正文引用了 Fig. %s，但没有任何脚本产出的图"
                            % "、Fig. ".join(str(n) for n in nums[:6]))
    if missing:
        problems.append("正文引用了不存在的图文件：%s" % "、".join(missing[:8]))
    if figs and not used and not nums:
        problems.append("有图但正文未按编号引用")
    if figs and nums and max(nums) > len(figs):
        problems.append("正文引用到 Fig. %d，但实际只产出 %d 张图（图号与出图数量对不上）"
                        % (max(nums), len(figs)))
    return {"ok": not problems, "skill": "figure-integrity",
            "figures": len(figs), "referenced": len(used), "missing": missing[:10],
            "cited_numbers": nums[:10],
            "note": "；".join(problems) if problems else
                    "图表可溯源：%d 张脚本出图，正文引用 %d 处，文件全部存在" % (len(figs), len(used))}


# v1.15.1：英文稿里的中文前置节残留（中文摘要 / 关键词 / 英文题目）。
# 实测 t1791294475373 终稿结构为：
#   ## Abstract（内容为空）→ ## 中文摘要（中文）→ ## 关键词（中文）→ ## 英文题目 → ## 1 Introduction
# 写作环节按中英双版式生成，导出英文稿时中文节没被剥掉，最终印在 IEEE 稿第一页。
_CJK_FRONT_SEC = re.compile(
    r"\n#{1,4}\s*(?:中文摘要|中文关键词|关键词|英文题目|英文标题|English\s+Title|论文题目)\s*\n"
    r".*?(?=\n#{1,4}\s|\Z)", re.S | re.I)


def strip_cjk_front(md, lang="zh"):
    """英文稿剥离中文前置节；中文稿原样返回（中文摘要/关键词对中文期刊是必需的）。"""
    if str(lang or "zh").lower().startswith("en"):
        return _CJK_FRONT_SEC.sub("\n", md or "")
    return md or ""


def sanitize_md(md):
    """确定性清理：去栅栏、去评审回显段、按标题归一去重（保留正文更长者），并消除空壳重复标题。"""
    if not md:
        return md, {}
    raw_lines = md.split("\n")
    lines = []
    n_strip = 0          # 被剥离的版式标记/占位符行数
    i = 0
    while i < len(raw_lines):
        ln = raw_lines[i]
        st = ln.strip()
        if st.startswith("```"):
            i += 1
            continue
        if _REVIEW_ECHO.search(st):
            i += 1
            continue
        if st.startswith("修改后的章节正文"):
            i += 1
            continue
        if _JUNK_TEXT.search(st):          # 「参考文献引用编号]」这类残留
            i += 1
            continue
        if _JUNK_LINE.match(st):           # 整行只剩一串引用编号
            i += 1
            continue
        mh = _HEADER_JUNK.match(st)
        if mh:
            n_strip += 1
            # 「English Title」行后常紧跟一行英文题目（无标点、无中文）→ 一并剥离
            if (re.search(r"english\s+title|title\s*$", mh.group(0), re.I)
                    and i + 1 < len(raw_lines)):
                nxt = raw_lines[i + 1].strip()
                if (nxt and not nxt.startswith("#") and re.search(r"[A-Za-z]", nxt)
                        and not re.search(r"[\u4e00-\u9fff]", nxt) and len(nxt) <= 250
                        and not nxt.endswith((".", "。", ";", "；"))):
                    i += 2
                    continue
            i += 1
            continue
        if _PLACEHOLDER_AUTHOR.search(st):   # 未填的作者/单位占位符
            n_strip += 1
            i += 1
            continue
        lines.append(ln)
        i += 1
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    stat_junk = len(_JUNK_TEXT.findall(md)) + len(_JUNK_LINE.findall(md))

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
    # v1.15.1：交付物不得残留 Markdown 锚点与 LaTeX 定界符。
    #   实测 IEEE 稿 p004 正文出现 `Figure [1](#fig1)`（锚点）与
    #   `$$ TF-IDF(t,d)=... $$`、`$TF(t,d)$`（LaTeX 定界符）——
    #   导出 Word 后这些源码标记会原样印在纸面上。
    out = re.sub(r"\[([^\]]*)\]\(#[^)\s]*\)", r"\1", out)      # [1](#fig1) → 1
    out = re.sub(r"\$\$(.+?)\$\$", r"\1", out, flags=re.S)     # $$…$$ → …
    out = re.sub(r"\$([^$\n]{1,120})\$", r"\1", out)           # $x$ → x
    out = re.sub(r"\n{3,}", "\n\n", out).strip() + "\n"
    stat = {"removed_fences": len(_FENCE.findall(md)), "removed_echoes": len(_REVIEW_ECHO.findall(md)),
            "removed_junk": stat_junk, "removed_headers": n_strip,
            "dedup_titles": len(secs) - len(order), "before": len(md), "after": len(out)}
    return out, stat


# ---------------------------------------------------------------- 断言自洽（v1.15.1 新增）
# 背景：IEEE Access 稿 p004 的摘要写「CORAL ... shows significant effectiveness in
# mitigating task boundary shift」（有效），同一篇的结论却写「we have shown that
# statistical calibration alone is insufficient to mitigate the impact of task boundary
# shift」（无效）。摘要与结论对同一方法给出互斥判断，是审稿人最先对的两处，属阻断级缺陷。
# 六项门禁原样都覆盖不到这类**语义层**问题（卫生查格式、数字查来源、引用查有无）。
# 判定口径：摘要出现正面断言句、结论出现负面断言句，且两句**共享至少一个内容实词**
# （避免「摘要说方法好 / 结论说仍有局限」这类正常搭配被误判）。
_POS_CLAIM = re.compile(
    r"\b(effective(?:ly|ness)?|significant(?:ly)?|mitigat\w+|alleviat\w+|improv\w+"
    r"|outperform\w+|superior|achieves?\s+(?:higher|better|superior)|beneficial"
    r"|reduc\w+\s+(?:the\s+)?(?:loss|impact|shift|error))\b", re.I)
_NEG_CLAIM = re.compile(
    r"\b(insufficient|inadequate|ineffective|fails?|failed|did\s+not|does\s+not"
    r"|cannot|unable\s+to|worsen\w+|exacerbat\w+|aggravat\w+|degrad\w+"
    r"|no\s+significant|worse\s+than|marginally|limited\s+effect|does\s+not\s+(?:help|mitigate|alleviate))\b",
    re.I)
_CONC_START = re.compile(
    r"(?:^|\n)\s*(?:#{1,3}\s*)?(?:[IVX]{1,5}\.?\s*)?(?:\d{1,2}\.?\s*)?"
    r"(?:CONCLUSION|Conclusion|结论|总结与展望)\b")


def _content_words(s):
    """句子里的英文内容实词（去停用词、长度 ≥5），用于判断两句是否在谈同一件事。"""
    return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]{4,}", s or "")
            if w.lower() not in _EN_STOP}


def _polar_sentences(seg):
    pos, neg = [], []
    for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", seg or "")):
        s = s.strip()
        if len(s) < 20:
            continue
        if _POS_CLAIM.search(s):
            pos.append(s)
        if _NEG_CLAIM.search(s):
            neg.append(s)
    return pos, neg


def check_claim_conflict(paper_md):
    """断言自洽（claim-consistency）：摘要与结论不得对同一对象给出互斥判断。"""
    text = paper_md or ""
    if not text:
        return {"ok": True, "skill": "claim-consistency", "conflicts": [], "note": "无正文"}
    # 摘要区（复用 v1.15.1 的多策略定位）
    abs_seg = ""
    m = _EN_ABS_START.search(text)
    if m:
        seg = text[m.end():]
        e = _EN_ABS_END.search(seg)
        abs_seg = (seg[:e.start()] if e else seg)[:3000]
    # 结论区
    conc_seg = ""
    m2 = _CONC_START.search(text)
    if m2:
        conc_seg = text[m2.end():][:5000]
    if not abs_seg or not conc_seg:
        return {"ok": True, "skill": "claim-consistency", "conflicts": [],
                "note": "未定位到摘要或结论区，跳过自洽检查"}
    abs_pos, abs_neg = _polar_sentences(abs_seg)
    con_pos, con_neg = _polar_sentences(conc_seg)
    conflicts = []

    def _match(a_list, b_list, a_side, b_side):
        for a in a_list:
            wa = _content_words(a)
            if not wa:
                continue
            for b in b_list:
                if wa & _content_words(b):
                    conflicts.append({"abstract": a[:220], "conclusion": b[:220],
                                      "direction": "%s→%s" % (a_side, b_side)})
                    return

    _match(abs_pos, con_neg, "摘要称有效", "结论称无效")
    _match(abs_neg, con_pos, "摘要称无效", "结论称有效")
    return {"ok": not conflicts, "skill": "claim-consistency", "conflicts": conflicts[:3],
            "note": ("摘要与结论对同一对象给出互斥判断：%s ↔ %s"
                     % (conflicts[0]["abstract"][:90], conflicts[0]["conclusion"][:90]))
            if conflicts else "摘要与结论断言一致"}


def check_degenerate(results):
    """结果有效性（evidence-first）：识别「跑完但无区分力」的退化结果。

    背景（v1.14.1 新增，来自三角度盲审的实测证据）：曾出现实验真实主指标
    accuracy≈0.49（等于二分类随机猜测），而论文正文却报告 0.92 的对比表——
    说明模型在缺少可用分组数据时**编造**了结果表，这正是「证据先于断言」红线的
    彻底失效。本检查在进入写作前把这类结果显式拦住（报 warn 并写进报告），
    避免"论文只能靠编造数字填表"。
    """
    if not results:
        return {"ok": False, "skill": "evidence-first", "note": "无 results.json，无法判断结果有效性"}
    agg = results.get("aggregate") or results

    # aggregate 的指标键有**三种**合法形态，只认第一种会漏判（2026-10-14 连踩两次）：
    #   ① 扁平    {"Accuracy": 0.83, "F1": 0.64}
    #   ② 分组    {"full": {"Accuracy": {"mean":..}}, "lr": {...}}
    #   ③ 复合键  {"rf_all_columns_accuracy": {"mean":..}, "lr_all_columns_accuracy": {...}}
    #   数据集驱动兜底脚本产出形态③（模型名_指标名），旧逻辑报「未识别到标准指标」
    #   → 把明明有结果（RF 0.9509）的实验判成「无区分力」并阻断写作。
    _METRIC_PAT = (("Accuracy", ("accuracy", "acc")),
                   ("F1", ("macro_f1", "micro_f1", "weighted_f1", "f1")),
                   ("Precision", ("macro_precision", "precision")),
                   ("Recall", ("macro_recall", "recall")),
                   ("ROC-AUC", ("roc_auc", "roc-auc", "auc")))
    # 差值/离散类键不是「水平指标」，量级完全不同（如 leakage_gap_accuracy=0.049），
    # 混进来会把退化判定带偏，也会挤占主指标位次。
    _SKIP_TOK = ("gap", "delta", "diff", "inflation", "lift", "improvement",
                 "std", "var", "_se", "seed", "runtime")
    _PRIMARY = ("full", "ours", "proposed", "main", "primary")
    # 同一指标有多个配置时，**盯诚实的那个**：剔除标识符/修正协议的配置优先，
    # 含标识符（泄漏）的配置排最后——否则守门看的是虚高的 0.9997 而不是真实的 0.9509。
    _HONEST = ("without", "clean", "corrected", "debiased", "no_leak", "no_id")
    _LEAKY = ("all_columns", "leaky", "with_id", "with_identifier")

    def _scan(d, prefix=""):
        """扫一层字典，按**键名含指标词**收集 [(指标名, 完整键名, 值)]。"""
        out = []
        for k, v in (d or {}).items():
            kl = str(k).lower()
            if any(t in kl for t in _SKIP_TOK):
                continue
            mean = v.get("mean") if isinstance(v, dict) else v
            try:
                f = float(mean)
            except Exception:
                continue
            if f != f:                              # nan
                continue
            for label, toks in _METRIC_PAT:
                if any(kl == t or kl.endswith("_" + t) or kl.endswith(t)
                       or ("_" + t + "_") in kl for t in toks):
                    out.append((label, "%s%s" % (prefix, k), f))
                    break
        return out

    flat = _scan(agg)
    nested = []
    for k, sub in (agg or {}).items():
        if isinstance(sub, dict):
            nested += _scan(sub, prefix="%s." % k)

    def _rank(key):
        kl = str(key).lower()
        if any(t in kl for t in _HONEST):
            return 0
        if any(t in kl for t in _PRIMARY):
            return 1
        if any(t in kl for t in _LEAKY):
            return 2
        return 3

    def _pref(items):
        return sorted(items, key=lambda x: _rank(x[1]))

    ordered = _pref(flat) + _pref(nested)
    seen, vals = set(), []
    for label, _k, v in ordered:
        if label not in seen:
            seen.add(label)
            vals.append((label, v))
    probs = []
    if not vals:
        probs.append("未在 aggregate 中识别到标准指标（accuracy/f1/precision/recall/auc），"
                     "无法判断结果有效性（已兼容 扁平 / 按模型分组 / 模型名_指标名 三种键形态）")
    degenerate = [(k, v) for k, v in vals if 0.45 <= v <= 0.55]
    if degenerate:
        probs.append("主指标接近随机猜测（%s）：实验无区分力，结果不可用于支撑任何结论"
                     % "、".join("%s=%.3f" % (k, v) for k, v in degenerate))
    elif ordered and all(0.45 <= v <= 0.55 for _l, _k, v in ordered):
        # 主指标位次挑中的那个恰好正常、但**所有候选**都在随机区间时也要拦
        probs.append("全部候选主指标都落在 0.45–0.55（%s）：实验无区分力，结果不可用于支撑任何结论"
                     % "、".join("%s=%.3f" % (k, v) for _l, k, v in ordered[:4]))
    if vals and all(v == 0 for _, v in vals):
        probs.append("所有指标为 0（实验脚本可能未真正训练/评估）")
    return {"ok": not probs, "skill": "evidence-first",
            "metrics": {k: round(v, 4) for k, v in vals[:8]},
            "note": "；".join(probs) if probs else
                    "结果有效：" + "、".join("%s=%.3f" % (k, v) for k, v in vals[:4])}


def gate_report(paper_md, results, refs=None, figures=None, topic=""):
    """终稿总门禁：七项检查合并。

    v1.15.0 的六项：卫生 / 数字溯源 / 占位符 / 引用可溯源 / 图表可溯源 / 结果有效性。
    v1.15.1 新增第七项 **断言自洽**（claim-consistency），并把论文题目传给 check_refs
    以启用主题相关性判定——两项都是 2026-10-07 两篇 IEEE Access 稿暴露出的盲区：
    六项全查「格式与来源」，没人查「语义是否自洽、引用是否相关」。
    """
    return {"hygiene": check_hygiene(paper_md), "numbers": check_numbers(paper_md, results),
            "plan": check_plan(paper_md), "degenerate": check_degenerate(results),
            "refs": check_refs(paper_md, refs, topic=topic),
            "figures": check_figures(paper_md, figures),
            "conflict": check_claim_conflict(paper_md)}


# 门禁七项（缺项视为未通过）
GATE_KEYS = ("hygiene", "numbers", "plan", "refs", "figures", "degenerate", "conflict")


def gate_ok(gate):
    """门禁是否全通过（缺项视为未通过）。"""
    g = gate or {}
    return all(bool((g.get(k) or {}).get("ok")) for k in GATE_KEYS)


def gate_blockers(gate):
    """返回未通过的门禁项 key 列表（供最终环节阻断与前端展示）。"""
    g = gate or {}
    return [k for k in GATE_KEYS if not bool((g.get(k) or {}).get("ok"))]


# ---------------------------------------------------------------- 前置门槛（六步工作流的进入条件）
PREREAD_MIN = 10          # 构思 idea 前至少读透的文献篇数（视频建议 10–20 篇）
SOCRATIC_MIN_ROUNDS = 7   # idea 至少扛过的苏格拉底追问轮数（视频经验值 7–8 轮）


def check_preread(n_refs, n_rounds):
    """进入 idea/写作之前的前置门槛：文献池 ≥10 篇、问询 ≥7 轮。"""
    probs = []
    if (n_refs or 0) < PREREAD_MIN:
        probs.append("文献池仅 %d 篇（< %d）：构思 idea 前先把最相关的 10–20 篇读透，再让 AI 参与对话"
                     % (n_refs or 0, PREREAD_MIN))
    if (n_rounds or 0) < SOCRATIC_MIN_ROUNDS:
        probs.append("问询轮次 %d（< %d）：被问住的地方，正好是审稿人后面要问的地方"
                     % (n_rounds or 0, SOCRATIC_MIN_ROUNDS))
    return {"ok": not probs, "skill": "topic-inquiry", "refs": n_refs or 0, "rounds": n_rounds or 0,
            "min_refs": PREREAD_MIN, "min_rounds": SOCRATIC_MIN_ROUNDS,
            "note": "；".join(probs) if probs else
                    "前置门槛满足：文献 %d 篇、问询 %d 轮" % (n_refs or 0, n_rounds or 0)}


# ---------------------------------------------------------------- 产物一致性（防串档）
def _norm_title(s):
    """题目归一化：去空白与标点、统一小写，便于比较（不改变语义）。"""
    s = re.sub(r"[\s\u3000]+", "", s or "")
    s = re.sub(r"[《》〈〉“”\"'`，。、；：！？,.;:!?\-—_/\\()（）\[\]【】<>]", "", s)
    return s.lower()


def _title_overlap(a, b):
    """题目重合度：字符 bigram 交集 / 较短者 bigram 数（0–1）。"""
    A, B = _norm_title(a), _norm_title(b)
    if not A or not B:
        return 0.0
    if A in B or B in A:
        return 1.0
    ga = {A[i:i + 2] for i in range(len(A) - 1)} or {A}
    gb = {B[i:i + 2] for i in range(len(B) - 1)} or {B}
    return len(ga & gb) / float(max(1, min(len(ga), len(gb))))


def _h1(md):
    m = re.search(r"^\s*#\s*(.+?)\s*$", md or "", re.M)
    return m.group(1).strip() if m else ""


def check_consistency(draft_md, final_md, draft_mtime=0, final_mtime=0):
    """产物一致性：终稿必须**由本次初稿产出**，防止历史扁平产物串档。

    背景（v1.14.3，来自真实产物实测）：`data/paperflow/` 扁平目录时代留下的
    `paper_final.md`，在按论文隔离后与本次运行的初稿／实验并存 —— 结果是
    「用 A 论文的 results.json 去核 B 论文的数字」，并可能把**另一篇论文**的
    Word 终稿交付给用户。两个确定性信号即可识别：

      ① 题目倒挂：终稿一级标题 ≠ 初稿一级标题（归一化后重合度过低）；
      ② 时间倒挂：终稿 mtime 早于初稿 mtime（终稿不可能是本次产出）。

    两者都不看模型脸色，也不需要 AI 参与判断。
    """
    dt, ft = _h1(draft_md), _h1(final_md)
    base = {"skill": "artifact-hygiene", "draft_title": dt, "final_title": ft}
    if not final_md:
        return dict(base, ok=True, applicable=False, title_match=True,
                    time_inverted=False, overlap=None,
                    note="只有初稿、尚无终稿，跳过产物一致性检查")
    if not draft_md:
        return dict(base, ok=True, applicable=False, title_match=True,
                    time_inverted=False, overlap=None,
                    note="只有终稿、无初稿，跳过产物一致性检查")
    ov = _title_overlap(dt, ft)
    title_ok = ov >= 0.34
    inverted = bool(draft_mtime and final_mtime and final_mtime < draft_mtime)
    probs = []
    if not title_ok:
        probs.append("终稿与初稿不是同一篇（题目重合度 %.2f）——终稿：%s；初稿：%s"
                     % (ov, ft[:60] or "（无）", dt[:60] or "（无）"))
    if inverted:
        probs.append("时间倒挂：终稿文件早于初稿文件（疑似历史扁平产物被迁入本任务目录）")
    return dict(base, ok=not probs, applicable=True, title_match=title_ok,
                time_inverted=inverted, overlap=round(ov, 3),
                note="；".join(probs) if probs else
                     "产物一致：终稿与初稿同题，且终稿不早于初稿")
