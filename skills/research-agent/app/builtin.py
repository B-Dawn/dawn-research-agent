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
         "stage": "（平台外环节，建议用前端类 Skill 产出 HTML）",
         "skills": []},
        {"no": 6, "name": "每日 / 每周论文追踪",
         "ai": "按固定方向定向检索，产出日报/周报（值得关注的论文、脉络、可深化方向）。",
         "human": "设定方向与频率；方向变了就改配置。",
         "key": "这件事必须自动化、持续跑；省的不是时间，是意志力。",
         "stage": "文献追踪（pipeline.track / 定时任务）",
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
            "meta_principles": [
                "证据先于断言：一切结论必须可溯源到真实产物。",
                "系统优于随意：先立判据与流程，再动手。",
                "简单优先：不为用不到的场景预先设计（YAGNI）。",
                "禁止占位：任何未定义内容都是失败，不是待办。",
                "留痕可回查：每个环节的输入、判据、产物都要能事后复查。",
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
# 正文残留物：模型把「引用编号清单」当正文写出来，或整行只剩一串引用编号
_JUNK_TEXT = re.compile(r"参考文献引用编号|引用编号\]|\[编号\]|待补充参考文献")
_JUNK_LINE = re.compile(r"^\s*(?:\[\d{1,3}\]\s*)+$", re.M)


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
    junk = sorted({m.group(0).strip() for m in _JUNK_TEXT.finditer(text)})
    n_junk_line = len(_JUNK_LINE.findall(text))
    if n_junk_line:
        junk.append("纯引用编号行 ×%d" % n_junk_line)
    titles = [ln.strip() for ln in text.splitlines() if ln.startswith("## ")]
    dup = sorted({t for t in titles if titles.count(t) > 1})
    bad = fences + echoes + len(todos) + len(junk) + len(dup)
    return {"ok": bad == 0, "skill": "artifact-hygiene", "fences": fences,
            "review_echoes": echoes, "todos": sorted(set(todos) | set(junk)), "dup_titles": dup[:10],
            "note": "正文污染：栅栏 %d、评审回显 %d、待办/残留 %d、重复标题 %d" % (
                fences, echoes, len(set(todos) | set(junk)), len(dup))
                    if bad else "正文干净"}


# ---------------------------------------------------------------- 文献可溯源（refs-traceable）
_CITE = re.compile(r"\[(\d{1,3}(?:\s*[-,，、]\s*\d{1,3})*)\]")
_REF_LINE = re.compile(r"^\s*\[(\d{1,3})\]", re.M)
_REF_SEC = re.compile(r"\n#{1,3}\s*(参考文献|References)\s*\n", re.I)
_IMG_REF = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")


def _cite_ids(text):
    out = set()
    for m in _CITE.finditer(text or ""):
        for part in re.split(r"[-,，、]", m.group(1)):
            part = part.strip()
            if part.isdigit():
                out.add(int(part))
    return out


def check_refs(paper_md, refs):
    """文献可溯源（refs-traceable）：正文引用编号必须来自真实参考文献清单，且清单条目须带可核验链接。"""
    text = paper_md or ""
    refs = [r if isinstance(r, str) else (r.get("text") or "") for r in (refs or [])]
    # 参考文献节自身不算"正文引用"
    body = _REF_SEC.split(text)[0] if _REF_SEC.search(text) else text
    ref_ids = {int(m.group(1)) for m in _REF_LINE.finditer("\n".join(refs))}
    cited = _cite_ids(body)
    unsourced = sorted(cited - ref_ids)
    orphan = sorted(ref_ids - cited)
    no_link = [r for r in refs if not re.search(r"https?://|doi\.org|10\.\d{4,9}/", r)]
    problems = []
    if not refs:
        problems.append("参考文献清单为空（需先做文献调研并入库）")
    if unsourced:
        problems.append("正文引用编号不在清单内：%s" % "、".join(str(i) for i in unsourced[:10]))
    if no_link:
        problems.append("%d 条参考文献没有可核验链接/DOI" % len(no_link))
    return {"ok": not problems, "skill": "refs-traceable",
            "refs": len(refs), "cited": len(cited), "unsourced": unsourced[:20],
            "orphan": orphan[:10], "no_link": len(no_link),
            "note": "；".join(problems) if problems else
                    "引用可溯源：正文引用 %d 处，清单 %d 条，全部可核验" % (len(cited), len(refs))}


def check_figures(paper_md, figures):
    """图表可溯源（figure-integrity）：正文引用的每个图文件都必须由脚本产出并真实存在。"""
    text = paper_md or ""
    figs = figures or []
    have = set()
    for f in figs:
        p = f.get("path") if isinstance(f, dict) else str(f or "")
        if p:
            have.add(os.path.basename(p).replace("\\", "/"))
    used = {os.path.basename(u).split("?")[0] for u in _IMG_REF.findall(text)}
    missing = sorted(u for u in used if u and u not in have)
    problems = []
    if not figs:
        problems.append("图目录为空（论文必须由真实结果出图）")
    if missing:
        problems.append("正文引用了不存在的图文件：%s" % "、".join(missing[:8]))
    if figs and not used:
        problems.append("有图但正文未按编号引用")
    return {"ok": not problems, "skill": "figure-integrity",
            "figures": len(figs), "referenced": len(used), "missing": missing[:10],
            "note": "；".join(problems) if problems else
                    "图表可溯源：%d 张脚本出图，正文引用 %d 处，文件全部存在" % (len(figs), len(used))}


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
        if _JUNK_TEXT.search(st):          # 「参考文献引用编号]」这类残留
            continue
        if _JUNK_LINE.match(st):           # 整行只剩一串引用编号
            continue
        lines.append(ln)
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
    out = re.sub(r"\n{3,}", "\n\n", out).strip() + "\n"
    stat = {"removed_fences": len(_FENCE.findall(md)), "removed_echoes": len(_REVIEW_ECHO.findall(md)),
            "removed_junk": stat_junk,
            "dedup_titles": len(secs) - len(order), "before": len(md), "after": len(out)}
    return out, stat


def gate_report(paper_md, results, refs=None, figures=None):
    """终稿总门禁：五项检查合并（卫生 / 数字溯源 / 占位符 / 引用可溯源 / 图表可溯源）。"""
    return {"hygiene": check_hygiene(paper_md), "numbers": check_numbers(paper_md, results),
            "plan": check_plan(paper_md),
            "refs": check_refs(paper_md, refs), "figures": check_figures(paper_md, figures)}


def gate_ok(gate):
    """门禁是否全通过（缺项视为未通过）。"""
    g = gate or {}
    return all(bool((g.get(k) or {}).get("ok")) for k in ("hygiene", "numbers", "plan", "refs", "figures"))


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
