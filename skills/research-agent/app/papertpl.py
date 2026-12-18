# -*- coding: utf-8 -*-
"""papertpl —— 论文模板：版式化导出 + 自动图表 + 真实参考文献 + 格式自检。

两套内置模板（由 lang / template 选择）：

  · zh   —— 中文期刊/学报：A4，页边距上2.5/下2.5/左3.0/右2.5cm；标题黑体小二居中、
            摘要关键词楷体五号、正文宋体五号、一级标题黑体小四；GB/T 7714 方括号著录。

  · lncs —— Springer LNCS（splnproc1703.docm / llncs.cls）：**A4 单栏**，正文宽 12.2cm，
            页边距左右 4.4cm、上下 5.2cm；全文 Times New Roman；正文 10pt、单倍行距、
            首行缩进 0.4cm；标题 14pt 粗体居中、作者 10pt、单位 9pt；摘要与关键词 9pt 且
            左右各缩进 1cm；一级标题 12pt 粗体、二级 10pt 粗体；图注/表注 9pt 居中
            （Fig. N / Table N）；参考文献 9pt、Springer 编号制
            （`1. Author: Title. In: Venue (Year).`）。

模板依据（2026-09-18 用户提供的两份投稿文件，解包于 `_tpl_src/`）：
  · LaTeX_submission_package.zip → llncs.cls（\\textwidth=12.2cm、\\textheight=19.3cm、
    \\oddsidemargin=63pt）、splncs04.bst（编号制）、paper.tex
  · Word_Template.zip → splnproc1703.docm（页面设置与 styles.xml 实测：A4 11906×16838 twips、
    页边距 l/r 2494 twips≈4.4cm、t/b 2948 twips≈5.2cm；docDefaults Times New Roman 10pt；
    papertitle sz28=14pt 粗、heading1 sz24=12pt 粗、abstract/keywords/figurecaption/
    tablecaption/referenceitem sz18=9pt）

对外：
  figures(results, out_dir, lang)                    → [{"path":…, "caption":"图1 …"}] (PNG)
  refs(by, limit, style)                             → ["[1] …"]                    (真实条目)
  build(md, out_path, results, fig_list, ref_list, lang, template) → 版式化 docx
  check(docx_path, md, fig_list, ref_list, template) → 格式自检报告
  ensure_assets(md, figs, refs)                      → 保证正文含图注占位与参考文献节
"""
import json
import os
import re

# ---------------------------------------------------------------- 模板档案
_SPEC_ZH = {
    "title": ("黑体", 18), "author": ("楷体", 12), "affil": ("宋体", 10.5),
    "abs_label": ("黑体", 10.5), "abs": ("楷体", 10.5), "kw": ("楷体", 10.5),
    "h1": ("黑体", 12), "h2": ("黑体", 10.5), "h3": ("宋体", 10.5),
    "body": ("宋体", 10.5), "caption": ("宋体", 9), "ref": ("宋体", 9),
    "en": ("Times New Roman", 10.5), "en_small": ("Times New Roman", 9),
}
# LNCS：全文 Times New Roman（docDefaults 实测 ascii/eastAsia/hAnsi 三处都是 TNR）
_SPEC_LNCS = {
    "title": ("Times New Roman", 14), "author": ("Times New Roman", 10),
    "affil": ("Times New Roman", 9),
    "abs_label": ("Times New Roman", 9), "abs": ("Times New Roman", 9),
    "kw": ("Times New Roman", 9),
    "h1": ("Times New Roman", 12), "h2": ("Times New Roman", 10), "h3": ("Times New Roman", 10),
    "body": ("Times New Roman", 10), "caption": ("Times New Roman", 9),
    "ref": ("Times New Roman", 9),
    "en": ("Times New Roman", 10), "en_small": ("Times New Roman", 9),
}

# IEEE Access（Access-Template-2024.docx 实测，2026-10-06）：
#   页面 576×783 pt = 20.32×27.62 cm（既不是 US Letter 也不是 A4，务必别按常识填）
#   页边距 上 64 / 下 52 / 左 37 / 右 37 pt；页眉 18pt、页脚 32pt
#   全文 Times New Roman（docDefaults ascii/eastAsia/hAnsi 三处都是 TNR）
#   样式实测 sz：Paper Title 11 粗 / AU 10 粗 / PI 7.5 / IT 10 粗 /
#                 Abstract 10 两端对齐 / PARA 10 两端对齐 / H1 9 粗 / H3 9 /
#                 Table Title 8 居中 / Fig·Table Caption 7 粗 / footnote text 8
#   表题用「TABLE I」罗马数字全大写单独成段；参考文献编号制 [1]
_SPEC_IEEE = {
    "title": ("Times New Roman", 11), "author": ("Times New Roman", 10),
    "affil": ("Times New Roman", 7.5),
    "abs_label": ("Times New Roman", 10), "abs": ("Times New Roman", 10),
    "kw": ("Times New Roman", 10),
    "h1": ("Times New Roman", 9), "h2": ("Times New Roman", 9), "h3": ("Times New Roman", 9),
    "body": ("Times New Roman", 10), "caption": ("Times New Roman", 7),
    "ref": ("Times New Roman", 8),
    "en": ("Times New Roman", 10), "en_small": ("Times New Roman", 8),
}

# Elsevier 通用投稿版式（elsarticle 单栏评审稿 / Computers & Security 等）
#   实测口径：A4（21×29.7cm）；页边距四周 2.5cm；全文 Times New Roman；
#   正文 12pt、1.5 倍行距（评审稿要求）、段落不首行缩进；
#   标题 14pt 粗、作者 11pt、单位 9pt 斜；一级标题 12pt 粗、二级 11pt 粗、三级 10pt 斜；
#   摘要/关键词 10pt；图注表注 9pt（Fig. N / Table N）；参考文献 10pt 编号制 [1]
_SPEC_ELSEVIER = {
    "title": ("Times New Roman", 14), "author": ("Times New Roman", 11),
    "affil": ("Times New Roman", 9),
    "abs_label": ("Times New Roman", 11), "abs": ("Times New Roman", 10),
    "kw": ("Times New Roman", 10),
    "h1": ("Times New Roman", 12), "h2": ("Times New Roman", 11), "h3": ("Times New Roman", 10),
    "body": ("Times New Roman", 12), "caption": ("Times New Roman", 9),
    "ref": ("Times New Roman", 10),
    "en": ("Times New Roman", 12), "en_small": ("Times New Roman", 10),
}

TPL = {
    "zh": {
        "key": "zh", "lang": "zh", "name": "中文期刊/学报",
        "page": {"w": 21.0, "h": 29.7, "mt": 2.5, "mb": 2.5, "ml": 3.0, "mr": 2.5},
        "spec": _SPEC_ZH,
        "line_spacing": 1.25,
        "body_indent_cm": None,          # None → 首行缩进 2 字符（Pt(size*2)）
        "abs_indent_cm": 0.0,
        "fig_w_cm": 14.0, "fig_size": (6.4, 3.0), "fig_font": 9,
        "fig_prefix": "图", "tbl_prefix": "表",
        "fig_cap_re": r"^图\s*\d+", "tbl_cap_re": r"^表\s*\d+",
        "ref_head": "参考文献", "ref_style": "gb",
        "abstract_label": "摘要：", "keywords_label": "关键词：",
        "table_style": "grid",
        "sections": ["引言", "相关工作", "方法", "实验", "结论"],
        "ph_author": "作者姓名（请填写）", "ph_affil": "（单位，城市 邮编）",
        "ph_sec": "（本节内容待补充）", "ph_refs": "（参考文献待作者补充：文献库为空）",
        "label": ("期刊论文通用版式（中文期刊/学报）：A4，页边距上2.5/下2.5/左3.0/右2.5cm；"
                  "标题黑体小二居中；作者楷体小四；单位宋体五号；摘要与关键词楷体五号；"
                  "正文宋体五号、首行缩进2字符、行距1.25；一级标题黑体小四、二级黑体五号；"
                  "图表居中并带「图N/表N」题注；参考文献宋体五号、悬挂缩进。"),
    },
    "lncs": {
        "key": "lncs", "lang": "en", "name": "Springer LNCS（splnproc1703 / llncs.cls）",
        "page": {"w": 21.0, "h": 29.7, "mt": 5.2, "mb": 5.2, "ml": 4.4, "mr": 4.4},
        "spec": _SPEC_LNCS,
        "line_spacing": 1.0,
        "body_indent_cm": 0.4,
        "abs_indent_cm": 1.0,
        "fig_w_cm": 9.2, "fig_size": (4.9, 2.6), "fig_font": 8,
        "fig_prefix": "Fig. ", "tbl_prefix": "Table ",
        "fig_cap_re": r"^Fig\.?\s*\d+", "tbl_cap_re": r"^Table\s*\d+",
        "ref_head": "References", "ref_style": "springer",
        "abstract_label": "Abstract. ", "keywords_label": "Keywords: ",
        "table_style": "three_line",
        "sections": ["Introduction", "Related Work", "Method", "Experiments", "Conclusion"],
        "ph_author": "Author Name (to be filled)", "ph_affil": "(Affiliation, City, Country)",
        "ph_sec": "(section content to be completed)",
        "ph_refs": "(references to be added by the author: literature library is empty)",
        "label": ("Springer LNCS 版式（splnproc1703 / llncs.cls）：A4 单栏、正文宽 12.2cm；"
                  "页边距左右 4.4cm、上下 5.2cm；全文 Times New Roman；正文 10pt、单倍行距、"
                  "首行缩进 0.4cm；标题 14pt 粗体居中、作者 10pt、单位 9pt；摘要与关键词 9pt、"
                  "左右各缩进 1cm；一级标题 12pt 粗体、二级 10pt 粗体；图注/表注 9pt 居中"
                  "（Fig. N / Table N）；参考文献 9pt、Springer 编号制"
                  "（1. Author: Title. In: Venue (Year).）。"),
    },
    "ieee": {
        "key": "ieee", "lang": "en", "name": "IEEE Access（Access-Template-2024）",
        # 实测：576×783 pt。20.32×27.62 cm。不是 Letter、不是 A4。
        "page": {"w": 20.32, "h": 27.62, "mt": 2.26, "mb": 1.83, "ml": 1.31, "mr": 1.31},
        "spec": _SPEC_IEEE,
        "line_spacing": 1.0,
        "body_indent_cm": None,          # Access 正文首行不缩进（PARA 样式实测无 indent）
        "abs_indent_cm": 0.0,
        # 正文宽 = 20.32 - 1.31×2 = 17.70 cm，图按栏宽 80% 给
        "fig_w_cm": 14.2, "fig_size": (6.4, 3.0), "fig_font": 7,
        "fig_prefix": "Fig. ", "tbl_prefix": "TABLE ",
        "fig_cap_re": r"^Fig\.?\s*\d+", "tbl_cap_re": r"^TABLE\s+[IVX]+",
        "ref_head": "REFERENCES", "ref_style": "ieee",
        # Access 用「Abstract—」（破折号直接接正文）与「Index Terms—」
        "abstract_label": "Abstract—", "keywords_label": "Index Terms—",
        "table_style": "three_line",
        "sections": ["Introduction", "Related Work", "Method", "Experiments", "Conclusion"],
        "ph_author": "Author Name (to be filled)", "ph_affil": "(Affiliation, City, Country)",
        "ph_sec": "(section content to be completed)",
        "ph_refs": "(references to be added by the author: literature library is empty)",
        "label": ("IEEE Access 版式（Access-Template-2024.docx 实测）：页面 20.32×27.62cm"
                  "（576×783pt，既非 Letter 亦非 A4）；页边距上 2.26 / 下 1.83 / 左右 1.31cm；"
                  "全文 Times New Roman；标题 11pt 粗体、作者 10pt 粗体、单位 7.5pt；"
                  "摘要与 Index Terms 10pt（Abstract— / Index Terms—）；正文 10pt 单倍行距；"
                  "一级标题 9pt 粗体；表题「TABLE I」罗马数字 8pt 居中；"
                  "图表题注 7pt；脚注 8pt；参考文献 8pt、编号制。"),
    },
    "elsevier": {
        "key": "elsevier", "lang": "en",
        "name": "Elsevier 单栏投稿版式（elsarticle / Computers & Security）",
        "page": {"w": 21.0, "h": 29.7, "mt": 2.5, "mb": 2.5, "ml": 2.5, "mr": 2.5},
        "spec": _SPEC_ELSEVIER,
        "line_spacing": 1.5,               # 评审稿要求 1.5 倍行距（便于审稿人批注）
        "body_indent_cm": 0.0,             # elsarticle 正文段不首行缩进
        "abs_indent_cm": 0.0,
        # 正文宽 = 21 - 2.5×2 = 16.0cm，图按 94% 给
        "fig_w_cm": 15.0, "fig_size": (6.4, 3.0), "fig_font": 9,
        "fig_prefix": "Fig. ", "tbl_prefix": "Table ",
        "fig_cap_re": r"^Fig\.?\s*\d+", "tbl_cap_re": r"^Table\s*\d+",
        "ref_head": "References", "ref_style": "elsevier",
        # Elsevier 用独立成行的 "Abstract" 与 "Keywords:"（不是 Access 的破折号同行写法）
        "abstract_label": "Abstract ", "keywords_label": "Keywords: ",
        "table_style": "three_line",
        "sec_sep": ". ",                   # 章节编号写作「1. Introduction」
        "sections": ["Introduction", "Related Work", "Method", "Experiments", "Conclusion"],
        "ph_author": "Author Name (to be filled)", "ph_affil": "(Affiliation, City, Country)",
        "ph_sec": "(section content to be completed)",
        "ph_refs": "(references to be added by the author: literature library is empty)",
        "label": ("Elsevier 单栏投稿版式（elsarticle 评审稿 / Computers & Security 等）："
                  "A4 21×29.7cm，页边距四周 2.5cm；全文 Times New Roman；"
                  "标题 14pt 粗体、作者 11pt、单位 9pt；摘要与关键词 10pt（Abstract / Keywords:）；"
                  "正文 12pt、1.5 倍行距、段不首行缩进；一级标题 12pt 粗体、二级 11pt 粗体、"
                  "三级 10pt 斜体；章节编号为「1. Introduction」；图注/表注 9pt"
                  "（Fig. N / Table N）；参考文献 10pt、编号制 [1]（Elsevier 著录：题名不加引号）。"),
    },
}

# 兼容旧引用（默认值＝中文期刊模板）
PAGE_CM = TPL["zh"]["page"]
SPEC = TPL["zh"]["spec"]
LINE_SPACING = TPL["zh"]["line_spacing"]
SPEC_LABEL = TPL["zh"]["label"]

# doc→模板标记：写进 docx 核心属性，check() 可自动识别当初用的哪套模板
_TPL_TAG = "ra-template:"


def _resolve(lang=None, template=None):
    """选模板：显式 template 优先（zh/lncs/ieee/elsevier）；否则 lang=="en" → LNCS，其余 → 中文期刊。"""
    if template and str(template).strip().lower() in TPL:
        return TPL[str(template).strip().lower()]
    if lang and str(lang).strip().lower() == "en":
        return TPL["lncs"]
    return TPL["zh"]


# ---------------------------------------------------------------- 解析 Markdown
def _split_sections(md):
    """按 ## / ### 切分为 [(level, heading, body)]，并保留顶级前置块。"""
    lines = (md or "").split("\n")
    title, i = "", 0
    for i, ln in enumerate(lines):
        if ln.startswith("# "):
            title = ln[2:].strip()
            lines = lines[i + 1:]
            break
    secs, cur = [], None
    for ln in lines:
        m2 = re.match(r"^##\s+(.*)$", ln)
        m3 = re.match(r"^###\s+(.*)$", ln)
        if m2:
            if cur:
                secs.append(cur)
            cur = {"level": 1, "head": m2.group(1).strip(), "body": []}
        elif m3:
            if cur:
                secs.append(cur)
            cur = {"level": 2, "head": m3.group(1).strip(), "body": []}
        else:
            if cur is None:
                cur = {"level": 1, "head": "", "body": []}
            cur["body"].append(ln)
    if cur:
        secs.append(cur)
    for s in secs:
        s["text"] = "\n".join(s["body"]).strip()
    return title, secs


def _kw_from(text):
    """从一段文字里抽出「关键词/Keywords」行的值。"""
    m = re.search(r"\*{0,2}(?:关键词|Key\s*words)\*{0,2}\s*[:：]\s*([^\n]+)", text or "", re.I)
    return m.group(1).strip() if m else ""


def parse(md):
    """把论文 Markdown 解析为结构化字段。中英双语节名都识别。"""
    title, secs = _split_sections(md)
    out = {"title": title, "abstract_cn": "", "keywords": "", "abstract_en": "",
           "index_terms": "", "body": [], "refs": [], "figs": [], "tables": []}
    for s in secs:
        h, t = s["head"], s["text"]
        # 中文摘要
        if not out["abstract_cn"] and re.search(r"摘\s*要", h) and not re.match(r"^\s*Abstract", h, re.I):
            out["abstract_cn"] = re.sub(r"^\*{0,2}(?:关键词|Key\s*words).*$", "", t,
                                        flags=re.M | re.I).strip()
        # 英文摘要（## Abstract / ## 英文摘要）
        if re.search(r"^\s*(?:英文摘要|Abstract)", h, re.I):
            out["abstract_en"] = t
        if re.search(r"关键词|Key\s*words", h, re.I):
            out["keywords"] = _kw_from(t) or re.sub(r"\*{0,2}(?:关键词|Key\s*words)\*{0,2}[：:]\s*", "", t).strip().split("\n")[0]
        if re.search(r"Index\s*Terms", h, re.I):
            out["index_terms"] = t
        if re.search(r"参考文献|References|Bibliography", h, re.I):
            out["refs"] = [re.sub(r"^\[\d+\]\s*", "", x).strip()
                           for x in t.split("\n") if x.strip()][:60]
        out["body"].append(s)
    # 摘要块里夹带的关键词行（中/英）
    if not out["keywords"]:
        for blk in (out["abstract_cn"], out["abstract_en"]):
            kw = _kw_from(blk)
            if kw:
                out["keywords"] = kw
                break
    if out["abstract_cn"]:
        out["abstract_cn"] = re.sub(r"\s*\n\s*", " ", out["abstract_cn"]).strip()
    return out


# ---------------------------------------------------------------- 自动图表
def _num(x):
    try:
        return float(x)
    except Exception:
        return None


def _agg(results):
    return (results or {}).get("aggregate") or results or {}


# 图内文案（中/英）——图必须由脚本确定性产出，文案随模板语言切换
_FIG_TXT = {
    "zh": {
        "leaky": "泄漏协议 (leaky)", "corrected": "修正协议 (corrected)",
        "score": "指标值", "legend2": "各检测方法在两种评估协议下的 F1 对比",
        "f1": "F1", "inflation": "高估量（百分点）", "auc": "单特征 AUC（≥0.75 视为强泄漏嫌疑，标红）",
        "compare": "各模型配置与基线的主要指标对比",
        "t1": "图1 泄漏协议与修正协议下的检测性能对比（随机森林）",
        "t2": "图2 各检测方法在两种评估协议下的 F1 对比",
        "t3": "图3 泄漏协议相对修正协议的指标高估量",
        "t4": "图4 单特征泄漏审计（单变量预测力）",
        "t4c": "图4 单特征泄漏审计：各特征的单变量 AUC",
        "t5": "图1 各模型配置与基线的主要指标对比",
    },
    "en": {
        "leaky": "Leaky protocol", "corrected": "Corrected protocol",
        "score": "Score", "legend2": "F1 comparison across detectors under the two protocols",
        "f1": "F1", "inflation": "Inflation (percentage points)",
        "auc": "Univariate AUC (≥0.75 flagged as strong leakage)",
        "compare": "Main metrics across model configurations and baselines",
        "t1": "Fig. 1 Detection performance under the leaky vs. corrected protocol (Random Forest)",
        "t2": "Fig. 2 F1 across detectors under the two evaluation protocols",
        "t3": "Fig. 3 Metric inflation of the leaky protocol relative to the corrected protocol (percentage points)",
        "t4": "Fig. 4 Single-feature leakage audit (univariate predictive power)",
        "t4c": "Fig. 4 Single-feature leakage audit: univariate AUC per feature",
        "t5": "Fig. 1 Main metrics across model configurations and baselines",
    },
}


def figures(results, out_dir, lang="zh", template=None):
    """从 results.json 生成期刊可用的图（PNG，300dpi），返回 [{path, caption}]。

    图宽/字号随模板走：LNCS 单栏正文宽 12.2cm，图字号 8pt；
    中文期刊图宽上限 15cm，图字号 9pt。中文图内文字用雅黑/黑体兜底。
    """
    T = _resolve(lang, template)
    L = _FIG_TXT[T["lang"]]
    os.makedirs(out_dir, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: E402

    fs = T["fig_font"]
    fsz = T["fig_size"]
    plt.rcParams.update({
        "font.size": fs, "axes.linewidth": .8, "figure.dpi": 300, "savefig.bbox": "tight",
        # 中文字体：优先 Windows 常见字体，避免图中中文显示为方块（英文模式无此需求）
        "font.sans-serif": (["Microsoft YaHei", "SimHei", "SimSun", "DejaVu Sans"]
                            if T["lang"] == "zh" else ["DejaVu Serif", "DejaVu Sans"]),
        "axes.unicode_minus": False,
    })
    agg = _agg(results)
    figs, COMP = [], ("Accuracy", "Precision", "Recall", "F1", "ROC-AUC")

    def has_m(g):
        return isinstance(g, dict) and any(isinstance(v, dict) and "mean" in v for v in g.values())

    def m(group, key):
        """取 group[key] 的均值（兼容 {metric:{mean,std}} 与 {mean,std} 两种层级）。"""
        if not isinstance(group, dict):
            return _num(group)
        v = group.get(key)
        if isinstance(v, dict):
            v = v.get("mean")
        return _num(v)

    # ---------- 方案A：泄漏协议 vs 修正协议 ----------
    lr, cr = agg.get("leaky_rf"), agg.get("corrected_rf")
    if has_m(lr) and has_m(cr):
        comps = [c for c in COMP if c in cr]
        x = list(range(len(comps)))
        w = 0.38
        fig, ax = plt.subplots(figsize=fsz)
        ax.bar([i - w / 2 for i in x], [m(lr, c) or 0 for c in comps], w,
               label=L["leaky"], color="#c0392b")
        ax.bar([i + w / 2 for i in x], [m(cr, c) or 0 for c in comps], w,
               label=L["corrected"], color="#2471a3")
        ax.set_xticks(x); ax.set_xticklabels(comps)
        ax.set_ylim(0, 1.05); ax.set_ylabel(L["score"])
        ax.legend(frameon=False, fontsize=max(6, fs - 1))
        ax.set_title(L["t1"], fontsize=fs)
        p = os.path.join(out_dir, "fig1_protocol.png"); fig.savefig(p); plt.close(fig)
        figs.append({"path": p, "caption": L["t1"]})

        pair = [(mm.upper(), agg.get("leaky_" + mm), agg.get("corrected_" + mm))
                for mm in ("rf", "lr", "knn") if has_m(agg.get("corrected_" + mm))]
        if pair:
            fig, ax = plt.subplots(figsize=fsz)
            names = [n for n, _, _ in pair]
            x = list(range(len(names))); w = 0.38
            ax.bar([i - w / 2 for i in x], [m(l, "F1") or 0 for _, l, _ in pair], w,
                   label=L["leaky"], color="#e59866")
            ax.bar([i + w / 2 for i in x], [m(c, "F1") or 0 for _, _, c in pair], w,
                   label=L["corrected"], color="#5499c7")
            ax.set_xticks(x); ax.set_xticklabels(names)
            ax.set_ylim(0, 1.0); ax.set_ylabel(L["f1"])
            ax.legend(frameon=False, fontsize=max(6, fs - 1))
            ax.set_title(L["t2"], fontsize=fs)
            p = os.path.join(out_dir, "fig2_f1.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": L["t2"]})

        infl = agg.get("inflation")
        if has_m(infl):
            keys = [k for k in COMP if k in infl]
            vals = [(m(infl, k) or 0) * 100 for k in keys]
            fig, ax = plt.subplots(figsize=(fsz[0], fsz[1] * 0.87))
            ax.bar(keys, vals, color=["#c0392b" if v > 0 else "#2471a3" for v in vals])
            for i, v in enumerate(vals):
                ax.text(i, v + (0.03 if v >= 0 else -0.15), "%.2f" % v, ha="center", fontsize=max(6, fs - 1))
            ax.axhline(0, color="#7f8c8d", linewidth=.8)
            ax.set_ylabel(L["inflation"])
            ax.set_title(L["t3"], fontsize=fs)
            p = os.path.join(out_dir, "fig3_inflation.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": L["t3"]})

        univ = agg.get("univ_auc")
        if has_m(univ):
            items = sorted(((k, m(univ, k)) for k in univ if m(univ, k) is not None),
                           key=lambda kv: -(kv[1] or 0))[:10]
            ks = [k for k, _ in items][::-1]; vs = [v for _, v in items][::-1]
            fig, ax = plt.subplots(figsize=fsz)
            ax.barh(ks, vs, color=["#c0392b" if v >= 0.75 else "#7fb3d5" for v in vs])
            ax.axvline(0.5, color="#7f8c8d", linestyle="--", linewidth=.8)
            ax.set_xlim(0.4, 1.02)
            ax.set_xlabel(L["auc"], fontsize=max(6, fs - 1))
            ax.set_title(L["t4"], fontsize=fs)
            p = os.path.join(out_dir, "fig4_univ_auc.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": L["t4c"]})
        if figs:
            return _renumber_caps(figs)

    # ---------- 方案B：通用多配置/基线对比 ----------
    groups = [(k, g) for k, g in agg.items() if has_m(g) and "Accuracy" in g]
    if groups:
        comps = [c for c in COMP if all(c in g for _, g in groups)]
        if comps:
            fig, ax = plt.subplots(figsize=fsz)
            x = list(range(len(comps))); w = 0.8 / max(1, len(groups))
            for i, (gname, gv) in enumerate(groups):
                ax.bar([j - 0.4 + w / 2 + i * w for j in x], [m(gv, c) or 0 for c in comps],
                       w, label=gname)
            ax.set_xticks(x); ax.set_xticklabels(comps)
            ax.set_ylim(0, 1.05); ax.legend(frameon=False, fontsize=max(6, fs - 1))
            ax.set_title(L["t5"], fontsize=fs)
            p = os.path.join(out_dir, "fig1_compare.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": L["t5"]})

    # ---------- 方案C：复合键 aggregate（`模型名_指标名 → {mean,std}`）----------
    # 实测（2026-10-14，UAVIDS-2025 + 数据集驱动兜底脚本）：aggregate 是
    #   rf_all_columns_accuracy / rf_without_identifier_accuracy / lr_all_columns_accuracy …
    # 前两套方案都要求「值是嵌套指标字典」，对这种**扁平复合键**一律认不出
    # → assets 报「出图失败」，终稿零插图，版式自检必然挂「正文没有插图」。
    _MET_SUF = (("roc_auc", "ROC-AUC"), ("macro_f1", "F1"), ("micro_f1", "F1"),
                ("weighted_f1", "F1"), ("f1", "F1"), ("accuracy", "Accuracy"),
                ("precision", "Precision"), ("recall", "Recall"))
    _GAP_TOK = ("gap", "delta", "diff", "inflation", "lift")
    conf = {}
    for k, v in agg.items():
        kl = str(k).lower()
        if any(t in kl for t in _GAP_TOK):
            continue
        mean = _num(v.get("mean") if isinstance(v, dict) else v)
        if mean is None:
            continue
        for suf, lab in _MET_SUF:
            if kl.endswith("_" + suf):
                conf.setdefault(kl[: -(len(suf) + 1)] or "model", {})[lab] = mean
                break
            if kl == suf:
                conf.setdefault("model", {})[lab] = mean
                break
    if conf:
        _seen = []
        for c in conf.values():
            for mk in c:
                if mk not in _seen:
                    _seen.append(mk)
        mets = [x for x in COMP if x in _seen] or _seen[:4]
        names = list(conf)
        fig, ax = plt.subplots(figsize=fsz)
        x = list(range(len(mets)))
        w = 0.8 / max(1, len(names))
        for i, nm in enumerate(names):
            ax.bar([j - 0.4 + w / 2 + i * w for j in x],
                   [conf[nm].get(mk, 0) for mk in mets], w, label=nm)
        ax.set_xticks(x); ax.set_xticklabels(mets)
        ax.set_ylim(0, 1.05); ax.set_ylabel(L["score"])
        ax.legend(frameon=False, fontsize=max(6, fs - 1))
        ax.set_title(L["t5"], fontsize=fs)
        p = os.path.join(out_dir, "fig1_compare.png"); fig.savefig(p); plt.close(fig)
        figs.append({"path": p, "caption": L["t5"]})
        # 泄漏差/差值类单独一张（单位换算成百分点）
        gap = {}
        for k, v in agg.items():
            if any(t in str(k).lower() for t in _GAP_TOK):
                gv = _num(v.get("mean") if isinstance(v, dict) else v)
                if gv is not None:
                    gap[k] = gv
        if gap:
            ks, vs = list(gap), [gap[k] * 100 for k in gap]
            fig, ax = plt.subplots(figsize=(fsz[0], fsz[1] * 0.87))
            ax.bar(ks, vs, color="#c0392b")
            for i, v in enumerate(vs):
                ax.text(i, v + 0.4, "%.2f" % v, ha="center", fontsize=max(6, fs - 1))
            ax.set_ylabel(L["inflation"])
            ax.set_title(L["t3"], fontsize=fs)
            p = os.path.join(out_dir, "fig2_gap.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": L["t3"]})
    return _renumber_caps(figs)


# ---------------------------------------------------------------- 真实参考文献
def _springer_item(t, y, v, link, authors=""):
    """Springer/LNCS 编号制单条：`Author: Title. In: Venue, pp. X–Y (Year).`（无作者则从题名起）。"""
    core = (authors.strip() + ": " + t) if authors.strip() else t
    tail = ". In: " + (v or "Preprint")
    if y:
        tail += " (%s)" % y
    if link:
        tail += ". " + link
    elif not tail.endswith("."):
        tail += "."
    return core + tail


def _ieee_item(t, y, v, link, authors=""):
    """IEEE 编号制单条：`A. Author, "Title," Venue, vol. X, no. Y, pp. Z–W, Year. [link]`

    与 Springer 的区别：IEEE 用引号包标题、venue 后可接卷期页、结尾给年份 + 链接。
    文献库不落盘作者时退化为 `"Title," Venue, Year. [link]`（仍是合法IEEE 著录）。
    """
    quoted = '"%s,"' % t
    if authors.strip():
        body = "%s, %s" % (authors.strip(), quoted)
    else:
        body = quoted
    body += " " + (v or "Preprint")
    if y:
        body += ", %s" % y
    body += "."
    if link:
        body += " [%s]" % link
    return body


def _elsevier_item(t, y, v, link, authors=""):
    """Elsevier 编号制单条：`A. Author, Title, Venue, Year. [link]`

    与 IEEE 的关键区别：Elsevier 著录**标题不加引号**，卷期页写作 `Venue, Year`（不加 no./pp.）。
    文献库不落盘作者时退化为 `Title, Venue, Year.`（仍是合法 Elsevier 著录）。
    """
    if authors.strip():
        body = "%s, %s" % (authors.strip(), t)
    else:
        body = t
    body += ", " + (v or "Preprint")
    if y:
        body += ", %s" % y
    body += "."
    if link:
        body += " [%s]" % link
    return body


def _roman(n):
    """1→I, 2→II, 4→IV …（IEEE Access 表题用罗马数字，上限 20 够用）。"""
    vals = [(10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
    out = ""
    for v, s in vals:
        while n >= v:
            out += s
            n -= v
    return out or "I"


def _renumber_caps(figs):
    """图/表题注按产出顺序重编号（v1.15.4）。
    figures() 各分支复用固定文案（如 L["t3"] 固定写死「Fig. 3 …」），当只有部分分支
    命中时题注号与实际张数对不上（实测 2 张图题成 Fig. 1 / Fig. 3，check_figures 直接挂）。
    这里统一按列表顺序重写编号，中文「图N」、英文「Fig. N」、IEEE 表「TABLE N」都覆盖。"""
    for i, f in enumerate(figs or [], 1):
        c = f.get("caption") or ""
        c = re.sub(r"^Fig\.\s*\d+", lambda _m: "Fig. %d" % i, c, count=1)
        c = re.sub(r"^图\s*\d+", lambda _m: "图%d" % i, c, count=1)
        c = re.sub(r"^Table\s*\d+", lambda _m: "Table %d" % i, c, count=1)
        c = re.sub(r"^表\s*\d+", lambda _m: "表%d" % i, c, count=1)
        c = re.sub(r"^TABLE\s+[IVXLC]+", lambda _m: "TABLE %s" % _roman(i), c, count=1)
        f["caption"] = c
    return figs


# ---------------------------------------------------------------- 真实参考文献
def _gb_item(t, y, v, link):
    """GB/T 7714 单条（中文期刊沿用）：`题名［EB/OL］. venue, year. link`。"""
    tail = "［EB/OL］. " + (v or "预印本")
    if y:
        tail += ", %s" % y
    if link:
        tail += ". " + link
    return t + tail


def refs(by, limit=20, style="gb"):
    """从「文献库」与全流程调研记录生成真实参考文献。

    style: "gb" → GB/T 7714 方括号著录（中文期刊）；
           "springer" → Springer/LNCS 编号制（`1. Author: Title. In: Venue (Year).`）；
           "ieee" → IEEE 编号制（`[1] A. Author, "Title," Venue, Year. [link]`）；
           "elsevier" → Elsevier 编号制（`[1] A. Author, Title, Venue, Year. [link]`，题名不加引号）。
    注意：文献库目前**不落盘作者字段**（只有 title/year/venue/link/doi/source），
    因此 springer / ieee 风格在缺作者时退化为「Title. In: Venue (Year).」/「"Title," ...」；
    若日后入库带 `authors`，此处会自动带上作者。
    """
    import workbench as wb
    items, seen = [], set()

    def push(title, year, venue, link, source, doi="", authors=""):
        t = (title or "").strip()
        if not t or t.lower() in seen:
            return
        seen.add(t.lower())
        # 链接兜底：link 为空时用 doi 拼成可点开链接
        link = (link or "").strip()
        doi = (doi or "").strip()
        if not link and doi:
            link = doi if doi.lower().startswith(("http", "doi")) else "https://doi.org/" + doi.lstrip("doi:").lstrip(":")
        items.append((t, str(year or "").strip(), (venue or "").strip(), link,
                      (source or "").strip(), str(authors or "").strip()))

    try:
        for f in wb.rf_list(by):
            for p in (f.get("papers") or []):
                push(p.get("title"), p.get("year"), p.get("venue"), p.get("link"),
                     p.get("source"), p.get("doi"), p.get("authors") or p.get("author") or "")
    except Exception:
        pass
    try:
        import pipeline as pl
        for r in ((pl._u(by).get("cache") or {}).get("records") or []):
            push(r.get("title"), r.get("year"), r.get("venue"), r.get("link"),
                 r.get("source"), r.get("doi"), r.get("authors") or r.get("author") or "")
    except Exception:
        pass

    st = str(style or "").strip().lower()
    out = []
    for i, (t, y, v, link, _src, au) in enumerate(items[:limit], 1):
        if st == "springer":
            body = _springer_item(t, y, v, link, au)
        elif st == "ieee":
            body = _ieee_item(t, y, v, link, au)
        elif st == "elsevier":
            body = _elsevier_item(t, y, v, link, au)
        else:
            body = _gb_item(t, y, v, link)
        out.append("[%d] %s" % (i, body))
    return out


# ---------------------------------------------------------------- 资产补齐
def ensure_assets(md, figs, ref_list, lang="zh"):
    """保证正文含图表与参考文献：缺图注则按顺序补入「结果/实验」节末尾；参考文献节用真实条目替换占位。"""
    T = _resolve(lang)
    md = md or ""
    body_end = len(md)
    m = re.search(r"\n##\s*(参考文献|References|Bibliography)", md, re.I)
    if m:
        body_end = m.start()

    missing = [f for f in figs if f["caption"] not in md and
               os.path.basename(f["path"]) not in md]
    if missing:
        block = "\n\n" + "\n\n".join(
            "![](%s)\n\n%s" % (os.path.basename(f["path"]), f["caption"]) for f in missing)
        sec = re.search(r"\n#{2,3}\s*(?:\d[\.\s]*)?(实验|结果|Experiment|Result|Evaluation)[^\n]*\n",
                        md[:body_end], re.I)
        if sec:
            nxt = md.find("\n##", sec.end())
            pos = nxt if nxt != -1 else body_end
            md = md[:pos].rstrip() + block + "\n\n" + md[pos:].lstrip("\n")
        else:
            md = md[:body_end].rstrip() + block + "\n\n" + md[body_end:].lstrip("\n")

    if ref_list:
        head = "\n\n## %s\n\n" % T["ref_head"] + "\n".join(ref_list) + "\n"
        if m:
            after = md[m.end():]
            nxt = after.find("\n## ")
            rest = after[nxt:] if nxt != -1 else ""
            md = md[:m.start()].rstrip() + head + rest
        else:
            md = md.rstrip() + head
    return md


# ---------------------------------------------------------------- 版式化 DOCX
def _set_run(run, cn, size, bold=False, italic=False, en=None):
    from docx.oxml.ns import qn
    from docx.shared import Pt
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.name = en or cn
    rPr = run._element.get_or_add_rPr()
    rf = rPr.find(qn("w:rFonts"))
    if rf is None:
        from docx.oxml import OxmlElement
        rf = OxmlElement("w:rFonts")
        rPr.append(rf)
    rf.set(qn("w:eastAsia"), cn)
    rf.set(qn("w:ascii"), en or cn)
    rf.set(qn("w:hAnsi"), en or cn)


def _para(doc, text, kind="body", align=None, indent=True, spacing=None, T=None):
    """写一个段落。T 为模板档案（决定字体/字号/行距/缩进）。"""
    T = T or TPL["zh"]
    sp = SPEC if T["key"] == "zh" else T["spec"]
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt
    p = doc.add_paragraph()
    fmt = p.paragraph_format
    fmt.line_spacing = T["line_spacing"] if spacing is None else spacing
    fmt.space_before = 0
    fmt.space_after = 0
    if indent and kind in ("body", "abs", "kw", "ref"):
        fmt.first_line_indent = None
    if align == "c":
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif align == "j":
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    cn, size = sp.get(kind, sp["body"])
    run = p.add_run(text)
    # 英文模板：ascii/hAnsi（以及 eastAsia）统一 Times New Roman；
    # 中文模板：仅 "en*" 类段落用英文衬线字体，其余沿用中文字体（保持原行为）
    en_font = sp["en"][0] if (T["lang"] == "en" or kind.startswith("en")) else None
    # LNCS：标题（14pt）与各级标题（heading1–3）都是粗体；中文模板沿用原「黑体不加粗」的做法
    if T["key"] == "lncs":
        bold = kind in ("title", "h1", "h2", "h3")
    else:
        bold = kind in ("h1", "h2")
    _set_run(run, cn, size, bold=bold, en=en_font)
    if kind == "body":
        if T["body_indent_cm"] is None:
            fmt.first_line_indent = Pt(size * 2)
        else:
            fmt.first_line_indent = Cm(T["body_indent_cm"])
    if kind in ("abs", "kw") and T["abs_indent_cm"]:
        fmt.left_indent = Cm(T["abs_indent_cm"])
        fmt.right_indent = Cm(T["abs_indent_cm"])
        fmt.first_line_indent = None
    if kind == "ref":
        fmt.left_indent = Cm(0.75)
        fmt.first_line_indent = Cm(-0.75)
    return p


def _set_tbl_borders(t, three_line=True):
    """三线表（booktabs 风）：仅上/下框线 + 表头下横线；grid 则用 Table Grid 全框。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tblPr = t._tbl.tblPr
    for old in tblPr.findall(qn("w:tblBorders")):
        tblPr.remove(old)
    b = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement("w:" + edge)
        thick = edge in ("top", "bottom")
        el.set(qn("w:val"), "single" if (thick and three_line) else "none")
        el.set(qn("w:sz"), "12" if thick else "0")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "000000")
        b.append(el)
    tblPr.append(b)
    if three_line and len(t.rows):
        for cell in t.rows[0].cells:          # 表头下横线（较细）
            tcPr = cell._tc.get_or_add_tcPr()
            for old in tcPr.findall(qn("w:tcBorders")):
                tcPr.remove(old)
            tb = OxmlElement("w:tcBorders")
            bt = OxmlElement("w:bottom")
            bt.set(qn("w:val"), "single"); bt.set(qn("w:sz"), "6")
            bt.set(qn("w:space"), "0"); bt.set(qn("w:color"), "000000")
            tb.append(bt)
            tcPr.append(tb)


def _add_table(doc, rows, caption=None, T=None):
    T = T or TPL["zh"]
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    sp = SPEC if T["key"] == "zh" else T["spec"]
    if caption:
        _para(doc, caption, kind="caption", align="c", T=T)
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    tl = T["table_style"] == "three_line"
    if not tl:
        t.style = "Table Grid"
    else:
        _set_tbl_borders(t, three_line=True)
    for i, r in enumerate(rows):
        for j, c in enumerate(r):
            cell = t.cell(i, j)
            cell.text = ""
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = 0
            p.paragraph_format.space_after = 0
            run = p.add_run(str(c))
            _set_run(run, sp["caption"][0], sp["caption"][1], bold=(i == 0),
                     en=(sp["en"][0] if T["lang"] == "en" else None))
    return t


def _md_table_to_rows(block):
    lines = [x.strip() for x in block.strip().split("\n") if x.strip().startswith("|")]
    if len(lines) < 2:
        return None
    rows = []
    for k, ln in enumerate(lines):
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if k == 1 and all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
            continue
        rows.append(cells)
    return rows or None


def build(md, out_path, results=None, fig_list=None, ref_list=None,
          authors=None, affil=None, lang="zh", template=None):
    """按模板生成 docx。返回 (path, stats)。

    lang="en"（或 template="lncs"）→ Springer LNCS 版式；否则中文期刊版式。
    """
    T = _resolve(lang, template)
    sp = T["spec"]
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    authors = authors if authors is not None else T["ph_author"]
    affil = affil if affil is not None else T["ph_affil"]

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(T["page"]["w"]), Cm(T["page"]["h"])
    sec.top_margin, sec.bottom_margin = Cm(T["page"]["mt"]), Cm(T["page"]["mb"])
    sec.left_margin, sec.right_margin = Cm(T["page"]["ml"]), Cm(T["page"]["mr"])
    st = doc.styles["Normal"]
    st.font.name = sp["body"][0]
    st.font.size = Pt(sp["body"][1])
    # 标记所用模板，供 check() 自动识别
    try:
        doc.core_properties.keywords = _TPL_TAG + T["key"]
    except Exception:
        pass

    P = parse(md)
    title = P["title"] or "（未命名论文）"
    _para(doc, title, kind="title", align="c", T=T)
    _para(doc, authors, kind="author", align="c", T=T)
    _para(doc, affil, kind="affil", align="c", T=T)

    # 摘要/关键词：中文模板走中文摘要+关键词；LNCS 走 Abstract/Keywords（同一段落流）
    abs_txt = P["abstract_cn"] or P["abstract_en"]
    if abs_txt:
        p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        r1 = p.add_run(T["abstract_label"]); _set_run(r1, *sp["abs_label"], bold=True,
                                                      en=(sp["en"][0] if T["lang"] == "en" else None))
        r2 = p.add_run(re.sub(r"\s*\n\s*", " ", abs_txt))
        _set_run(r2, *sp["abs"], en=(sp["en"][0] if T["lang"] == "en" else None))
        fmt = p.paragraph_format
        fmt.line_spacing = T["line_spacing"]; fmt.space_before = 0; fmt.space_after = 0
        if T["abs_indent_cm"]:
            fmt.left_indent = Cm(T["abs_indent_cm"]); fmt.right_indent = Cm(T["abs_indent_cm"])
    kw = P["keywords"] or P["index_terms"]
    if kw:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        r1 = p.add_run(T["keywords_label"]); _set_run(r1, *sp["abs_label"], bold=True,
                                                      en=(sp["en"][0] if T["lang"] == "en" else None))
        r2 = p.add_run(kw); _set_run(r2, *sp["abs"], en=(sp["en"][0] if T["lang"] == "en" else None))
        fmt = p.paragraph_format
        fmt.line_spacing = T["line_spacing"]; fmt.space_before = 0; fmt.space_after = 0
        if T["abs_indent_cm"]:
            fmt.left_indent = Cm(T["abs_indent_cm"]); fmt.right_indent = Cm(T["abs_indent_cm"])
    # 中文模板才额外渲染「英文摘要 / Index Terms」块（LNCS 正文本身即英文，不重复）
    if T["key"] == "zh":
        if P["abstract_en"]:
            _para(doc, "Abstract: " + re.sub(r"\s*\n\s*", " ", P["abstract_en"])[:1800],
                  kind="en", align="j", T=T)
        if P["index_terms"]:
            _para(doc, "Index Terms: " + P["index_terms"][:400], kind="en", align="j", T=T)

    fig_by_name = {}
    for f in (fig_list or []):
        fig_by_name[os.path.basename(f["path"])] = f
    fig_seq, tbl_seq, stats = 0, 0, {"figures": 0, "tables": 0, "sections": 0, "refs": 0}

    # 正文：按节输出，处理 markdown 表格与图片占位
    for s in P["body"]:
        head = s["head"]
        if re.search(r"摘\s*要|关键词|Abstract|Index\s*Terms|Key\s*words", head, re.I):
            continue
        if re.search(r"^(参考文献|References|Bibliography)$", head.strip(), re.I):
            break
        if head:
            stats["sections"] += 1
            lvl = s["level"]
            m = re.match(r"^(\d+(?:\.\d+)*)[\.\s]*(.*)$", head)
            sep = "　" if T["key"] == "zh" else "  "
            if m:
                head = m.group(1) + sep + m.group(2)
            _para(doc, head, kind="h1" if lvl == 1 else "h2", T=T)
        text = s["text"]
        if not text:
            continue
        # 块处理：表格 / 图片 / 段落
        # 用索引循环，以便「图注写在图片下一行」（常规论文风格）时向前看一眼取到真图注。
        blocks = re.split(r"\n\s*\n", text)
        pending_cap, bi = None, 0
        while bi < len(blocks):
            b = blocks[bi].strip()
            bi += 1
            if not b:
                continue
            # 图题/表题行：先暂存——LNCS 表注在表格上方，需要留给紧随其后的表格
            if (re.match(r"^[图表]\s*\d+", b) or re.match(r"^(Fig\.?|Table)\s*\d+", b)
                    or re.match(r"^TABLE\s+[IVX]+\b", b)):
                pending_cap = b
                continue
            # AI 遗留的纯引用编号行
            if re.fullmatch(r"(?:\[\d+\]\s*)+", b):
                continue
            if b.startswith("|"):
                rows = _md_table_to_rows(b)
                if rows:
                    tbl_seq += 1
                    _dft = ("主要实验结果（均值±标准差）" if T["key"] == "zh"
                            else "Main results (mean ± std)")
                    head0 = (rows[0][0] or "").strip()
                    # 表头首格常是列名（如「Method」），当标题太短没有信息量时用描述性默认语
                    head0 = head0 if len(head0) >= 8 else _dft
                    # 图题不能被表格抢走：pending_cap 必须是「表题」才采用
                    # （实际稿件里「图注写在图下方」紧接着表格时，旧逻辑会把图题当成表题，
                    #   导致表格出现「Table 1  Fig. 1 …」式的错位题注）
                    if pending_cap and re.match(T["tbl_cap_re"], pending_cap):
                        cap = pending_cap
                        pending_cap = None
                    elif T["key"] == "ieee":
                        cap = "TABLE %s  %s" % (_roman(tbl_seq), head0)
                    elif T["key"] == "zh":
                        cap = "%s%d　%s" % (T["tbl_prefix"], tbl_seq, head0)
                    else:
                        cap = "%s%d  %s" % (T["tbl_prefix"], tbl_seq, head0)
                    _add_table(doc, rows, caption=cap, T=T)
                    stats["tables"] += 1
                    continue
            mimg = re.search(r"!\[[^\]]*\]\(([^)]+)\)", b)
            if mimg:
                name = os.path.basename(mimg.group(1))
                f = fig_by_name.get(name)
                path = (f or {}).get("path") or mimg.group(1)
                # 表题也不能被图抢走（对称于上面的表题保护）
                cap = None
                if pending_cap and not re.match(T["tbl_cap_re"], pending_cap):
                    cap = pending_cap
                    pending_cap = None
                if not cap:
                    cap = (f or {}).get("caption")
                if not cap and bi < len(blocks):       # 图注在图片下一行
                    nxt = blocks[bi].strip()
                    if re.match(r"^[图表]\s*\d+", nxt) or re.match(r"^(Fig\.?|Table)\s*\d+", nxt):
                        cap = nxt
                        bi += 1
                if not cap:
                    alt = re.search(r"!\[([^\]]*)\]", b)
                    cap = (alt.group(1) if alt else "").strip()
                if os.path.isfile(path):
                    try:
                        doc.add_picture(path, width=Cm(T["fig_w_cm"]))
                        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
                        stats["figures"] += 1
                        fig_seq += 1
                        if cap and not re.match(T["fig_cap_re"], cap):
                            if T["key"] == "zh":
                                cap = "%s%d　%s" % (T["fig_prefix"], fig_seq, cap)
                            else:
                                cap = "%s%d  %s" % (T["fig_prefix"], fig_seq, cap)
                        if cap:
                            _para(doc, cap, kind="caption", align="c", T=T)
                    except Exception:
                        pass
                continue
            if re.match(r"^[-*]\s", b):
                for ln in b.split("\n"):
                    _para(doc, re.sub(r"^[-*]\s*", ("· " if T["key"] == "zh" else "- "), ln),
                          kind="body", align="j", T=T)
                continue
            if b.startswith("> "):
                _para(doc, b[2:], kind="body", align="j", T=T)
                continue
            _para(doc, re.sub(r"\*\*(.+?)\*\*", r"\1", b.replace("\n", " ")), kind="body", align="j", T=T)

    # 参考文献（优先用真实条目）
    rl = ref_list or P["refs"]
    if rl:
        _para(doc, T["ref_head"], kind="h1", T=T)
        for i, r in enumerate(rl, 1):
            r = re.sub(r"^\[\d+\]\s*", "", r)
            prefix = "[%d] " % i
            _para(doc, prefix + r, kind="ref", align="j", T=T)
        stats["refs"] = len(rl)

    doc.save(out_path)
    return out_path, stats


# ---------------------------------------------------------------- 格式自检
_PH_AUTHOR_RE = re.compile(r"作者姓名\s*[（(]\s*请填写\s*[）)]|[（(]\s*单位\s*[,，]\s*城市\s+邮编\s*[）)]"
                           r"|Author\s+Name\s*\(to be filled\)|\(Affiliation,\s*City,\s*Country\)", re.I)


def _tpl_of(doc, template=None):
    """优先显式 template，其次读docx 里写的标记，最后按页边距推断。

    边距推断须按「最特殊的先试」排序，否则会误判：
      LNCS 左右 4.4cm → IEEE Access 左右 1.31cm → 中文期刊 左右 3.0cm。
    Access 的特征是**左右边距远小于 1.6cm**（几乎贴边），与另两套都不像。
    """
    if template and str(template).strip().lower() in TPL:
        return TPL[str(template).strip().lower()]
    try:
        kw = (doc.core_properties.keywords or "")
        for k in TPL:
            if _TPL_TAG + k in kw:
                return TPL[k]
    except Exception:
        pass
    try:
        lm = doc.sections[0].left_margin.cm
        if abs(lm - TPL["lncs"]["page"]["ml"]) < 0.3:
            return TPL["lncs"]
        if abs(lm - TPL["ieee"]["page"]["ml"]) < 0.25:
            return TPL["ieee"]
        if abs(lm - TPL["elsevier"]["page"]["ml"]) < 0.25:
            return TPL["elsevier"]
    except Exception:
        pass
    return TPL["zh"]


def check(docx_path, md="", fig_list=None, ref_list=None, template=None):
    """对版式化产出做确定性自检：页面/字体/标题编号/图表编号/参考文献/图数。

    校验阈值随模板走（LNCS 边距 4.4/5.2cm；中文期刊 3.0/2.5cm），
    且中文模板才要求中文摘要/关键词——英文 LNCS 稿不因此被误判不合格。
    """
    issues, warns = [], []
    try:
        from docx import Document
        doc = Document(docx_path)
    except Exception as e:
        return {"ok": False, "issues": ["无法打开 docx：%s" % str(e)[:120]], "warns": []}
    T = _tpl_of(doc, template)
    sec = doc.sections[0]

    def cm(v):
        return round(v.cm, 2) if v is not None else None
    pg = T["page"]
    if cm(sec.left_margin) != pg["ml"] or cm(sec.top_margin) != pg["mt"]:
        issues.append("页边距不符合模板（应为 上%s/下%s/左%s/右%s cm，实际 上%s/左%s）"
                      % (pg["mt"], pg["mb"], pg["ml"], pg["mr"],
                         cm(sec.top_margin), cm(sec.left_margin)))
    paras = [p for p in doc.paragraphs if p.text.strip()]
    if not paras:
        issues.append("文档为空")
    text = "\n".join(p.text for p in paras)
    if T["key"] == "zh":
        if "摘要" not in text:
            issues.append("缺少中文摘要")
        if "关键词" not in text:
            issues.append("缺少关键词")
        if not re.search(r"\bAbstract\b", text):
            warns.append("缺少英文摘要（Abstract）")
    else:
        # LNCS：Abstract 与 Keywords 为必备件
        # IEEE Access：关键词标签是「Index Terms」而非「Keywords」，标题编号用罗马数字
        kw_pat = r"\bIndex\s*Terms\b" if T["key"] == "ieee" else r"\bKeywords\b"
        if not re.search(r"\bAbstract\b", text):
            issues.append("缺少摘要（Abstract）")
        if not re.search(kw_pat, text):
            issues.append("缺少关键词（%s）" % ("Index Terms" if T["key"] == "ieee" else "Keywords"))
    # —— 作者/单位占位符：终稿交付物不得带「请填写」（期刊编辑第一眼就会退稿）——
    ph = re.findall(_PH_AUTHOR_RE, text)
    if ph:
        issues.append("作者/单位仍为占位符（%s）——导出终稿前必须填写真实作者信息"
                      % "、".join(sorted(set(ph))))
    # —— 版式标记混入正文（如模型把「# 论文题目：」写进 Abstract）——
    hj = re.findall(r"^\s*#{1,4}\s*(论文题目|English\s+Title|标题)\s*[:：]?", text, re.M | re.I)
    if hj:
        issues.append("正文混入版式标记 %d 处（如「# 论文题目：」）" % len(hj))
    # —— 英文摘要段混入中文（中英混排）——仅中文模板要查（其英文摘要是纯英文）
    m_abs = re.search(r"Abstract\s*[:：]?\s*(.{0,2500}?)(?=\n\s*(?:Index Terms|Keywords|关键词|摘要|1\s|\u4e00)|$)",
                      text, re.S | re.I)
    if m_abs:
        _cjk = len(re.findall(r"[\u4e00-\u9fff]", m_abs.group(1)))
        if _cjk > 15:
            issues.append("英文摘要段混入中文 %d 字（中英混排）" % _cjk)
    if T["ref_head"] in text or "参考文献" in text or "References" in text:
        n_ref = len(re.findall(r"^\[\d+\]", text, re.M))
        if n_ref == 0:
            issues.append("有参考文献标题但无条目")
        elif n_ref < 5:
            warns.append("参考文献仅 %d 条，期刊通常要求 ≥5–10 条" % n_ref)
    else:
        issues.append("缺少参考文献")
    figs = [p for p in paras if re.match(T["fig_cap_re"], p.text.strip())]
    n_pics = len(doc.inline_shapes)
    if n_pics == 0:
        issues.append("正文没有插图（期刊论文至少需要结果图）")
    if n_pics and len(figs) < n_pics:
        warns.append("有 %d 张图但图题仅 %d 条（图题应为「%sN　说明」）"
                     % (n_pics, len(figs), T["fig_prefix"].strip()))
    tabs = [p for p in paras if re.match(T["tbl_cap_re"], p.text.strip())]
    if len(doc.tables) and not tabs:
        warns.append("有表格但缺少「%sN」表题" % T["tbl_prefix"].strip())
    # 标题层级编号连续性（中文/LNCS 用 1.；IEEE Access 用罗马数字 I./II./III.）
    if T["key"] == "ieee":
        h1 = [p.text.strip() for p in paras
              if re.match(r"^(?:[IVX]+)\.\s+[A-Z]", p.text.strip())]
        if not h1:
            warns.append("未检测到罗马数字编号章节标题（如「I. INTRODUCTION」）")
    else:
        # 「1. Introduction」与「1　引言」两种编号都要认（Elsevier 用点号，中文用全角空格）
        h1 = [p.text.strip() for p in paras if re.match(r"^\d+\.?[\s　]", p.text.strip())]
        if not h1:
            warns.append("未检测到编号章节标题（如「1引言」）")
    # 残留占位符
    bad = re.findall(r"TBD|TODO|【待填】|详见后文|类似上一步", text)
    if bad:
        issues.append("正文残留占位符：" + "、".join(sorted(set(bad))))
    if md:
        fences = len(re.findall(r"^```", md, re.M))
        if fences:
            issues.append("Markdown 源仍有 %d 处代码栅栏" % fences)
    return {"ok": not issues, "issues": issues, "warns": warns,
            "template": T["key"],
            "stats": {"paragraphs": len(paras), "pictures": n_pics,
                      "tables": len(doc.tables), "figure_captions": len(figs),
                      "table_captions": len(tabs),
                      "refs": len(ref_list or [])},
            "spec": T["label"]}


# ---------------------------------------------------------------- 结果表（确定性）
_ROW_LABELS = {
    ("leaky_rf", "zh"): "RF（泄漏协议）", ("corrected_rf", "zh"): "RF（修正协议）",
    ("leaky_lr", "zh"): "LR（泄漏协议）", ("corrected_lr", "zh"): "LR（修正协议）",
    ("leaky_knn", "zh"): "kNN（泄漏协议）", ("corrected_knn", "zh"): "kNN（修正协议）",
    ("leaky_rf", "en"): "RF (leaky)", ("corrected_rf", "en"): "RF (corrected)",
    ("leaky_lr", "en"): "LR (leaky)", ("corrected_lr", "en"): "LR (corrected)",
    ("leaky_knn", "en"): "kNN (leaky)", ("corrected_knn", "en"): "kNN (corrected)",
}


def main_table(results, lang="zh"):
    """从 results.json 生成主结果表（Markdown 三线表，均值±标准差）。"""
    L = "en" if str(lang or "").strip().lower() == "en" else "zh"
    agg = _agg(results)
    COMP = ("Accuracy", "Precision", "Recall", "F1", "ROC-AUC")

    def has_m(g):
        return isinstance(g, dict) and any(isinstance(v, dict) and "mean" in v for v in g.values())

    def cell(g, k):
        v = (g or {}).get(k)
        if isinstance(v, dict):
            mean, std = v.get("mean"), v.get("std")
            if mean is None:
                return "—"
            return "%.3f±%.3f" % (float(mean), float(std or 0))
        if isinstance(v, (int, float)):
            return "%.3f" % float(v)
        return "—"

    rows = []
    for key in ("leaky_rf", "corrected_rf", "leaky_lr", "corrected_lr",
                "leaky_knn", "corrected_knn"):
        g = agg.get(key)
        if has_m(g):
            rows.append([_ROW_LABELS.get((key, L), key)] + [cell(g, c) for c in COMP if c in g])
            COMP = tuple(c for c in COMP if c in g) or COMP
    if not rows:
        for key, g in agg.items():
            if has_m(g) and "Accuracy" in g:
                rows.append([key] + [cell(g, c) for c in COMP if c in g])
    if not rows:
        # 复合键 aggregate：`<配置>_<指标> → {mean, std}`（v1.15.4，与 figures() 方案C 同源）。
        # 数据集驱动兜底脚本产出这种形态，旧两套分支都要求嵌套指标字典 → 主表恒为空，
        # normalize 无表可插 → 终稿零表格（实测 UAVIDS-2025 稿 Experiments 节只剩两张图）。
        _MSUF = (("roc_auc", "ROC-AUC"), ("macro_f1", "F1"), ("micro_f1", "F1"),
                 ("weighted_f1", "F1"), ("f1", "F1"), ("accuracy", "Accuracy"),
                 ("precision", "Precision"), ("recall", "Recall"))
        _GTOK = ("gap", "delta", "diff", "inflation", "lift", "runtime", "seed", "std")
        conf, cols = {}, []
        for key, g in agg.items():
            kl = str(key).lower()
            if any(t in kl for t in _GTOK):
                continue
            if not (isinstance(g, dict) and "mean" in g):
                continue
            for suf, lab in _MSUF:
                if kl.endswith("_" + suf) or kl == suf:
                    raw = str(key)
                    cfg = (raw[: -(len(suf) + 1)] if kl.endswith("_" + suf) else raw)
                    conf.setdefault(cfg, {})[lab] = (float(g["mean"]), float(g.get("std") or 0))
                    if lab not in cols:
                        cols.append(lab)
                    break
        order = [c for c in COMP if c in cols] or cols[:5]
        _hon = re.compile(r"without|clean|corrected|no[_\-]?id|debiased", re.I)
        for cfg in sorted(conf, key=lambda k: 0 if _hon.search(k) else 1):
            row = conf[cfg]
            # 至少要有一个指标才成行；缺的指标补「—」
            if not row:
                continue
            rows.append([cfg.replace("_", " ")] +
                        ["%.3f±%.3f" % row[c] if c in row else "—" for c in order])
        if rows:
            COMP = tuple(order)
    if not rows:
        return ""
    head = [("方法 / 配置" if L == "zh" else "Method / Configuration")] + [c for c in COMP]
    md = ["| " + " | ".join(head) + " |",
          "|" + "|".join(["---"] * len(head)) + "|"]
    md += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(md)


# ---------------------------------------------------------------- 确定性装配
# (归档键, 中英双语匹配式)——归档键与语言无关，展示名另由模板的 sections 决定。
# 若不识别英文节名，英文稿会被当成「其他」全部并入上一节，标题还会被改写成中文。
_ORDER = [
    ("abs", r"摘\s*要|中文摘要"),
    ("kw", r"关键词|\bKeywords?\b|Index\s*Terms"),
    ("abstract", r"^\s*(英文题目|英文摘要|Abstract)"),
    ("intro", r"引\s*言|绪\s*论|背景与动机|\bIntroduction\b|Background\b"),
    ("related", r"相关工作|研究现状|文献综述|Related\s*Work|Literature\s*Review"),
    ("method", r"方\s*法|模型|系统设计|\bMethod|Approach\b|Proposed\b|Methodology"),
    ("exp", r"实\s*验|结果与分析|结果分析|评估|Experiment|Evaluation|Results\b"),
    ("concl", r"结\s*论|总\s*结|结束语|未来工作|Conclusion|Discussion|Future\s*Work"),
    ("refs", r"参考文献|References|Bibliography"),
]
# 前置块展示名（摘要/关键词/Abstract 各自成节）
_FRONT_NAME = {"zh": {"abs": "摘要", "kw": "关键词", "abstract": "Abstract"},
               "en": {"abs": "摘要", "kw": "Keywords", "abstract": "Abstract"}}
# 正文章节展示名（按归档键取名，缺节也不会串位）
_SEC_NAME = {
    "zh": {"intro": "引言", "related": "相关工作", "method": "方法",
           "exp": "实验", "concl": "结论"},
    "en": {"intro": "Introduction", "related": "Related Work", "method": "Method",
           "exp": "Experiments", "concl": "Conclusion"},
    # IEEE Access：节名全大写（编号的罗马数字由 normalize 拼）
    "ieee": {"intro": "INTRODUCTION", "related": "RELATED WORK", "method": "METHOD",
             "exp": "EXPERIMENTS", "concl": "CONCLUSION"},
}
# 别名：LNCS 与英文期刊共用en 展示名；中文模板用 zh。
_SEC_NAME["lncs"] = _SEC_NAME["en"]
_FRONT_NAME["lncs"] = _FRONT_NAME["en"]
_FRONT_NAME["ieee"] = dict(_FRONT_NAME["en"], kw="Index Terms")
# Elsevier：节名同 en（首字母大写、不全部大写），关键词标签是 "Keywords"
_SEC_NAME["elsevier"] = _SEC_NAME["en"]
_FRONT_NAME["elsevier"] = dict(_FRONT_NAME["en"], kw="Keywords")


def _bucket(head):
    for key, pat in _ORDER:
        if re.search(pat, head or "", re.I):
            return key
    return "其他"


_KW_STOP = {"a", "an", "the", "of", "for", "in", "on", "with", "and", "or",
            "based", "using", "via", "towards", "under", "by", "to", "from"}


def _auto_keywords(title, lang="en"):
    """从题目确定性提取关键词（v1.15.4）。
    弱模型经常漏写 Keywords 节（strip_cjk_front 又会把中文关键词节剥掉），
    版式自检必挂「缺少关键词」。用题目自身的名词短语做关键词——不算编造，
    是学术惯例的兜底（题目词即索引词）。仅英文稿启用。"""
    if str(lang or "").strip().lower() != "en":
        return ""
    parts = re.split(r"\s+(?:Based\s+on|based\s+on|For|for|With|with|And|and|Via|via|Towards|towards)\s+",
                     str(title or ""))
    kws, seen = [], set()
    for p in parts:
        p = re.sub(r"[^A-Za-z0-9\-\s]", " ", p)
        words = [w for w in p.split() if w.lower() not in _KW_STOP]
        if len(words) >= 2:
            k = " ".join(words)
            if k.lower() not in seen:
                seen.add(k.lower())
                kws.append(k)
    return "; ".join(kws[:5])


def normalize(md, figs=None, refs=None, table=None, lang="zh", template=None):
    """确定性装配：合并同类章节 → 固定顺序 → 补结果表与插图 → 参考文献置尾。

    语言随 lang：中文模板输出「1　引言 / 参考文献」，LNCS 输出「1  Introduction / References」，
    IEEE Access 输出「I. INTRODUCTION / REFERENCES」（罗马数字 + 全大写）。
    消除 AI 造成的结构问题（参考文献居中、缺表、重复章节、缺图）。
    """
    T = _resolve(lang, template)
    en = T["lang"] == "en"
    sep = T.get("sec_sep") or ("  " if en else "　")
    sec_names = _SEC_NAME[T["key"]]
    front = _FRONT_NAME[T["key"]]
    title, secs = _split_sections(md)
    groups, last = {}, None
    for sec in secs:
        b = _bucket(sec["head"])
        if b == "其他":
            # 按原顺序并入上一个正文章节，保留其标题作为三级标题
            key = last or "intro"
            if sec["text"].strip():
                sec = dict(sec, text=("### %s\n\n%s" % (sec["head"], sec["text"])).strip()
                           if sec["head"] else sec["text"])
            groups.setdefault(key, []).append(sec)
            continue
        last = b
        groups.setdefault(b, []).append(sec)

    def merged(name):
        ss = groups.pop(name, [])
        return "\n\n".join(x["text"].strip() for x in ss if x["text"].strip())

    title = title or ("Untitled Paper" if en else "（未命名论文）")
    out = ["# " + title, ""]
    # 前置块顺序：中文稿「摘要→关键词→Abstract」；英文 LNCS 稿「Abstract→Keywords」
    front_order = ("abstract", "kw", "abs") if en else ("abs", "kw", "abstract")
    for key in front_order:
        body = merged(key)
        if key == "kw" and not body and en:
            # v1.15.4：英文稿缺 Keywords（AI 漏写 / 中文关键词节被 strip_cjk_front 剥掉）
            # → 从题目自动提取，避免版式自检挂「缺少关键词」。
            body = _auto_keywords(title, lang)
        if body:
            out += ["## %s" % front[key], "", body, ""]
    # 正文章节：规范编号（按归档键取名，缺节不串位）
    num = 0
    for key in ("intro", "related", "method", "exp", "concl"):
        body = merged(key)
        if not body and key != "exp":
            continue
        num += 1
        # IEEE Access 用罗马数字编号的全大写节名（I. INTRODUCTION），不是「1 Introduction」
        if T["key"] == "ieee":
            head = "%s. %s" % (_roman(num), sec_names[key].upper())
        else:
            head = "%d%s%s" % (num, sep, sec_names[key])
        if key == "exp":
            if table and not re.search(r"^\|", body or "", re.M):
                body = (body or "") + "\n\n" + table
            miss = [f for f in (figs or [])
                    if os.path.basename(f["path"]) not in (body or "")]
            if miss:
                body = (body or "") + "\n\n" + "\n\n".join(
                    "![](%s)\n\n%s" % (os.path.basename(f["path"]), f["caption"]) for f in miss)
        out += ["## %s" % head, "", (body or T["ph_sec"]).strip(), ""]
    # 说明：未归类章节已在分组阶段并入相邻正文，此处不再输出附录块
    out += ["## %s" % T["ref_head"], ""]
    rl = refs or []
    out += ["[%d] %s" % (i, re.sub(r"^\[\d+\]\s*", "", r)) for i, r in enumerate(rl, 1)]
    if not rl:
        out += [T["ph_refs"]]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"
