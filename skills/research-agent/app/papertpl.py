# -*- coding: utf-8 -*-
"""papertpl —— 标准期刊论文模板：版式化导出 + 自动图表 + 真实参考文献 + 格式自检。

为什么需要它：AI 生成的 Markdown 直接转 Word 不是论文（无页边距/字体/编号/图表/参考文献）。
本模块按中文期刊通行版式（A4、页边距上2.5/下2.5/左3.0/右2.5cm、标题黑体小二居中、
摘要关键词楷体五号、正文宋体五号、一级标题黑体小四、图表居中带编号题注、参考文献五号）
生成 docx，并从 results.json 自动出图、从文献库生成真实参考文献。

对外：
  figures(results, out_dir)        → [{"path":…, "caption":"图1 …"}]  (PNG)
  refs(by)                         → ["[1] 作者. 题名…"]              (真实条目)
  build(md, results, refs, figs, out_path) → 版式化 docx
  check(docx_path, md, figs, refs) → 格式自检报告
  ensure_assets(md, figs, refs)    → 保证正文含图注占位与参考文献节
"""
import json
import os
import re

# ---------------------------------------------------------------- 版式常量
PAGE_CM = {"w": 21.0, "h": 29.7, "mt": 2.5, "mb": 2.5, "ml": 3.0, "mr": 2.5}
SPEC = {
    "title": ("黑体", 18), "author": ("楷体", 12), "affil": ("宋体", 10.5),
    "abs_label": ("黑体", 10.5), "abs": ("楷体", 10.5), "kw": ("楷体", 10.5),
    "h1": ("黑体", 12), "h2": ("黑体", 10.5), "h3": ("宋体", 10.5),
    "body": ("宋体", 10.5), "caption": ("宋体", 9), "ref": ("宋体", 9),
    "en": ("Times New Roman", 10.5), "en_small": ("Times New Roman", 9),
}
LINE_SPACING = 1.25
SPEC_LABEL = ("期刊论文通用版式（中文期刊/学报）：A4，页边距上2.5/下2.5/左3.0/右2.5cm；"
              "标题黑体小二居中；作者楷体小四；单位宋体五号；摘要与关键词楷体五号；"
              "正文宋体五号、首行缩进2字符、行距1.25；一级标题黑体小四、二级黑体五号；"
              "图表居中并带「图N/表N」题注；参考文献宋体五号、悬挂缩进。")

# 英文论文（国际会议如 Springer/IEEE）：正文/标题改用 Times New Roman，其余版式沿用
_EN_FONT = "Times New Roman"
_EN_MODE = False  # build(lang="en") 时置 True，_para/_set_run 据此把 ascii/hAnsi 字体切到英文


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


def parse(md):
    """把论文 Markdown 解析为结构化字段。"""
    title, secs = _split_sections(md)
    out = {"title": title, "abstract_cn": "", "keywords": "", "abstract_en": "",
           "index_terms": "", "body": [], "refs": [], "figs": [], "tables": []}
    for s in secs:
        h, t = s["head"], s["text"]
        if re.search(r"摘\s*要|Abstract", h) and not out["abstract_cn"] and "摘要" in h:
            out["abstract_cn"] = re.sub(r"^\*{0,2}关键词.*$", "", t, flags=re.M).strip()
        if re.search(r"关键词|Key\s*words", h):
            out["keywords"] = re.sub(r"\*{0,2}关键词\*{0,2}[：:]\s*", "", t).strip().split("\n")[0]
        if re.search(r"^Abstract", h, re.I):
            out["abstract_en"] = t
        if re.search(r"Index\s*Terms", h, re.I):
            out["index_terms"] = t
        if re.search(r"参考文献|References", h, re.I):
            out["refs"] = [re.sub(r"^\[\d+\]\s*", "", x).strip()
                           for x in t.split("\n") if x.strip()][:60]
        out["body"].append(s)
    # 摘要块也可能写在“摘要”节里（含关键词行）
    m = re.search(r"\*{0,2}关键词\*{0,2}[：:]\s*([^\n]+)", out["abstract_cn"] or "")
    if m and not out["keywords"]:
        out["keywords"] = m.group(1).strip()
        out["abstract_cn"] = out["abstract_cn"][:m.start()].strip()
    return out


# ---------------------------------------------------------------- 自动图表
def _num(x):
    try:
        return float(x)
    except Exception:
        return None


def _agg(results):
    return (results or {}).get("aggregate") or results or {}


def figures(results, out_dir):
    """从 results.json 生成期刊可用的图（PNG，300dpi），返回 [{path, caption}]。"""
    os.makedirs(out_dir, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: E402

    plt.rcParams.update({
        "font.size": 9, "axes.linewidth": .8, "figure.dpi": 300, "savefig.bbox": "tight",
        # 中文字体：优先 Windows 常见字体，避免图中中文显示为方块
        "font.sans-serif": ["Microsoft YaHei", "SimHei", "SimSun", "DejaVu Sans"],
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
        fig, ax = plt.subplots(figsize=(6.4, 3.0))
        ax.bar([i - w / 2 for i in x], [m(lr, c) or 0 for c in comps], w,
               label="泄漏协议 (leaky)", color="#c0392b")
        ax.bar([i + w / 2 for i in x], [m(cr, c) or 0 for c in comps], w,
               label="修正协议 (corrected)", color="#2471a3")
        ax.set_xticks(x); ax.set_xticklabels(comps)
        ax.set_ylim(0, 1.05); ax.set_ylabel("指标值")
        ax.legend(frameon=False, fontsize=8)
        ax.set_title("图1 泄漏协议与修正协议下的检测性能对比（随机森林）", fontsize=9)
        p = os.path.join(out_dir, "fig1_protocol.png"); fig.savefig(p); plt.close(fig)
        figs.append({"path": p, "caption": "图1 泄漏协议与修正协议下的检测性能对比（随机森林）"})

        pair = [(mm.upper(), agg.get("leaky_" + mm), agg.get("corrected_" + mm))
                for mm in ("rf", "lr", "knn") if has_m(agg.get("corrected_" + mm))]
        if pair:
            fig, ax = plt.subplots(figsize=(6.4, 3.0))
            names = [n for n, _, _ in pair]
            x = list(range(len(names))); w = 0.38
            ax.bar([i - w / 2 for i in x], [m(l, "F1") or 0 for _, l, _ in pair], w,
                   label="泄漏协议", color="#e59866")
            ax.bar([i + w / 2 for i in x], [m(c, "F1") or 0 for _, _, c in pair], w,
                   label="修正协议", color="#5499c7")
            ax.set_xticks(x); ax.set_xticklabels(names)
            ax.set_ylim(0, 1.0); ax.set_ylabel("F1")
            ax.legend(frameon=False, fontsize=8)
            ax.set_title("图2 各检测方法在两种评估协议下的 F1 对比", fontsize=9)
            p = os.path.join(out_dir, "fig2_f1.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": "图2 各检测方法在两种评估协议下的 F1 对比"})

        infl = agg.get("inflation")
        if has_m(infl):
            keys = [k for k in COMP if k in infl]
            vals = [(m(infl, k) or 0) * 100 for k in keys]
            fig, ax = plt.subplots(figsize=(6.4, 2.6))
            ax.bar(keys, vals, color=["#c0392b" if v > 0 else "#2471a3" for v in vals])
            for i, v in enumerate(vals):
                ax.text(i, v + (0.03 if v >= 0 else -0.15), "%.2f" % v, ha="center", fontsize=8)
            ax.axhline(0, color="#7f8c8d", linewidth=.8)
            ax.set_ylabel("高估量（百分点）")
            ax.set_title("图3 泄漏协议相对修正协议的指标高估量", fontsize=9)
            p = os.path.join(out_dir, "fig3_inflation.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": "图3 泄漏协议相对修正协议的指标高估量（百分点）"})

        univ = agg.get("univ_auc")
        if has_m(univ):
            items = sorted(((k, m(univ, k)) for k in univ if m(univ, k) is not None),
                           key=lambda kv: -(kv[1] or 0))[:10]
            ks = [k for k, _ in items][::-1]; vs = [v for _, v in items][::-1]
            fig, ax = plt.subplots(figsize=(6.0, 3.0))
            ax.barh(ks, vs, color=["#c0392b" if v >= 0.75 else "#7fb3d5" for v in vs])
            ax.axvline(0.5, color="#7f8c8d", linestyle="--", linewidth=.8)
            ax.set_xlim(0.4, 1.02)
            ax.set_xlabel("单特征 AUC（≥0.75 视为强泄漏嫌疑，标红）")
            ax.set_title("图4 单特征泄漏审计（单变量预测力）", fontsize=9)
            p = os.path.join(out_dir, "fig4_univ_auc.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": "图4 单特征泄漏审计：各特征的单变量 AUC"})
        if figs:
            return figs

    # ---------- 方案B：通用多配置/基线对比 ----------
    groups = [(k, g) for k, g in agg.items() if has_m(g) and "Accuracy" in g]
    if groups:
        comps = [c for c in COMP if all(c in g for _, g in groups)]
        if comps:
            fig, ax = plt.subplots(figsize=(6.4, 3.0))
            x = list(range(len(comps))); w = 0.8 / max(1, len(groups))
            for i, (gname, gv) in enumerate(groups):
                ax.bar([j - 0.4 + w / 2 + i * w for j in x], [m(gv, c) or 0 for c in comps],
                       w, label=gname)
            ax.set_xticks(x); ax.set_xticklabels(comps)
            ax.set_ylim(0, 1.05); ax.legend(frameon=False, fontsize=7)
            ax.set_title("图1 各模型配置与基线的主要指标对比", fontsize=9)
            p = os.path.join(out_dir, "fig1_compare.png"); fig.savefig(p); plt.close(fig)
            figs.append({"path": p, "caption": "图1 各模型配置与基线的主要指标对比"})
    return figs


# ---------------------------------------------------------------- 真实参考文献
def refs(by, limit=20):
    """从「文献库」与全流程调研记录生成真实参考文献（GB/T 7714 风格，含来源链接）。"""
    import workbench as wb
    items, seen = [], set()

    def push(title, year, venue, link, source, doi=""):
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
                      (source or "").strip()))

    try:
        for f in wb.rf_list(by):
            for p in (f.get("papers") or []):
                push(p.get("title"), p.get("year"), p.get("venue"), p.get("link"),
                     p.get("source"), p.get("doi"))
    except Exception:
        pass
    try:
        import pipeline as pl
        for r in ((pl._u(by).get("cache") or {}).get("records") or []):
            push(r.get("title"), r.get("year"), r.get("venue"), r.get("link"),
                 r.get("source"), r.get("doi"))
    except Exception:
        pass

    out = []
    for i, (t, y, v, link, src) in enumerate(items[:limit], 1):
        tail = "［EB/OL］. " + (v or "预印本")
        if y:
            tail += ", %s" % y
        if link:
            tail += ". " + link
        out.append("[%d] %s%s" % (i, t, tail))
    return out


# ---------------------------------------------------------------- 资产补齐
def ensure_assets(md, figs, ref_list):
    """保证正文含图表与参考文献：缺图注则按顺序补入“结果/实验”节末尾；参考文献节用真实条目替换占位。"""
    md = md or ""
    body_end = len(md)
    m = re.search(r"\n##\s*(参考文献|References)", md)
    if m:
        body_end = m.start()

    missing = [f for f in figs if f["caption"] not in md and
               os.path.basename(f["path"]) not in md]
    if missing:
        block = "\n\n" + "\n\n".join(
            "![](%s)\n\n%s" % (os.path.basename(f["path"]), f["caption"]) for f in missing)
        sec = re.search(r"\n#{2,3}\s*(?:\d[\.\s]*)?(实验|结果)[^\n]*\n", md[:body_end])
        if sec:
            nxt = md.find("\n##", sec.end())
            pos = nxt if nxt != -1 else body_end
            md = md[:pos].rstrip() + block + "\n\n" + md[pos:].lstrip("\n")
        else:
            md = md[:body_end].rstrip() + block + "\n\n" + md[body_end:].lstrip("\n")

    if ref_list:
        head = "\n\n## 参考文献\n\n" + "\n".join(ref_list) + "\n"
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


def _para(doc, text, kind="body", align=None, indent=True, spacing=LINE_SPACING):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    p = doc.add_paragraph()
    fmt = p.paragraph_format
    fmt.line_spacing = spacing
    fmt.space_before = 0
    fmt.space_after = 0
    if indent and kind in ("body", "abs", "kw", "ref"):
        fmt.first_line_indent = None
    if align == "c":
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif align == "j":
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    cn, size = SPEC.get(kind, SPEC["body"])
    run = p.add_run(text)
    # 英文模式：ascii/hAnsi 统一用 Times New Roman，eastAsia 仍用中文字体兜底
    en_font = _EN_FONT if _EN_MODE else (SPEC["en"][0] if kind.startswith("en") else None)
    _set_run(run, cn, size, bold=(kind in ("h1", "h2")), en=en_font)
    if kind == "body":
        from docx.shared import Pt
        fmt.first_line_indent = Pt(size * 2)
    if kind == "ref":
        from docx.shared import Cm
        fmt.left_indent = Cm(0.75)
        fmt.first_line_indent = Cm(-0.75)
    return p


def _add_table(doc, rows, caption=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    if caption:
        _para(doc, caption, kind="caption", align="c")
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Table Grid"
    for i, r in enumerate(rows):
        for j, c in enumerate(r):
            cell = t.cell(i, j)
            cell.text = ""
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(str(c))
            _set_run(run, SPEC["caption"][0], SPEC["caption"][1], bold=(i == 0))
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
          authors="作者姓名（请填写）", affil="（单位，城市 邮编）", lang="zh"):
    """按期刊版式生成 docx。返回 (path, stats)。lang="en" 时正文/标题用 Times New Roman。"""
    global _EN_MODE
    _EN_MODE = (lang == "en")
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(PAGE_CM["w"]), Cm(PAGE_CM["h"])
    sec.top_margin, sec.bottom_margin = Cm(PAGE_CM["mt"]), Cm(PAGE_CM["mb"])
    sec.left_margin, sec.right_margin = Cm(PAGE_CM["ml"]), Cm(PAGE_CM["mr"])
    st = doc.styles["Normal"]
    st.font.name = SPEC["body"][0]
    st.font.size = Pt(SPEC["body"][1])

    P = parse(md)
    title = P["title"] or "（未命名论文）"
    _para(doc, title, kind="title", align="c")
    _para(doc, authors, kind="author", align="c")
    _para(doc, affil, kind="affil", align="c")

    if P["abstract_cn"]:
        p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        r1 = p.add_run("摘要："); _set_run(r1, *SPEC["abs_label"], bold=True)
        r2 = p.add_run(re.sub(r"\s*\n\s*", " ", P["abstract_cn"]))
        _set_run(r2, *SPEC["abs"])
        p.paragraph_format.line_spacing = LINE_SPACING
    if P["keywords"]:
        p = doc.add_paragraph()
        r1 = p.add_run("关键词："); _set_run(r1, *SPEC["abs_label"], bold=True)
        r2 = p.add_run(P["keywords"]); _set_run(r2, *SPEC["abs"])
        p.paragraph_format.line_spacing = LINE_SPACING
    if P["abstract_en"]:
        _para(doc, "Abstract: " + re.sub(r"\s*\n\s*", " ", P["abstract_en"])[:1800],
              kind="en", align="j")
    if P["index_terms"]:
        _para(doc, "Index Terms: " + P["index_terms"][:400], kind="en", align="j")

    fig_by_name = {}
    for f in (fig_list or []):
        fig_by_name[os.path.basename(f["path"])] = f
    fig_seq, tbl_seq, stats = 0, 0, {"figures": 0, "tables": 0, "sections": 0, "refs": 0}

    # 正文：按节输出，处理 markdown 表格与图片占位
    for s in P["body"]:
        head = s["head"]
        if re.search(r"摘\s*要|关键词|Abstract|Index\s*Terms", head, re.I):
            continue
        if re.fullmatch(r"(参考文献|References)", head, re.I):
            break
        if head:
            stats["sections"] += 1
            lvl = s["level"]
            m = re.match(r"^(\d+(?:\.\d+)*)[\.\s]*(.*)$", head)
            if lvl == 1:
                _para(doc, (m.group(1) + "　" + m.group(2)) if m else head, kind="h1")
            else:
                _para(doc, (m.group(1) + "　" + m.group(2)) if m else head, kind="h2")
        text = s["text"]
        if not text:
            continue
        # 块处理：表格 / 图片 / 段落
        for block in re.split(r"\n\s*\n", text):
            b = block.strip()
            if not b:
                continue
            # 跳过图题/表题行（会随图片、表格一起输出）与 AI 遗留的纯编号行
            if re.match(r"^[图表]\s*\d+", b):
                continue
            if re.fullmatch(r"(?:\[\d+\]\s*)+", b):
                continue
            if b.startswith("|"):
                rows = _md_table_to_rows(b)
                if rows:
                    tbl_seq += 1
                    head0 = (rows[0][0] or "").strip() or "主要实验结果（均值±标准差）"
                    cap = "表%d　%s" % (tbl_seq, head0)
                    _add_table(doc, rows, caption=cap)
                    stats["tables"] += 1
                    continue
            mimg = re.search(r"!\[[^\]]*\]\(([^)]+)\)", b)
            if mimg:
                name = os.path.basename(mimg.group(1))
                f = fig_by_name.get(name)
                path = (f or {}).get("path") or mimg.group(1)
                cap = (f or {}).get("caption")
                if not cap:
                    alt = re.search(r"!\[([^\]]*)\]", b)
                    cap = (alt.group(1) if alt else "").strip()
                if os.path.isfile(path):
                    try:
                        doc.add_picture(path, width=Cm(14.0))
                        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
                        stats["figures"] += 1
                        if not fig_seq:
                            pass
                        fig_seq += 1
                        if cap and not re.match(r"^图\s*\d+", cap):
                            cap = "图%d　%s" % (fig_seq, cap)
                        if cap:
                            _para(doc, cap, kind="caption", align="c")
                    except Exception:
                        pass
                continue
            if re.match(r"^[-*]\s", b):
                for ln in b.split("\n"):
                    _para(doc, re.sub(r"^[-*]\s*", "· ", ln), kind="body", align="j")
                continue
            if b.startswith("> "):
                _para(doc, b[2:], kind="body", align="j")
                continue
            _para(doc, re.sub(r"\*\*(.+?)\*\*", r"\1", b.replace("\n", " ")), kind="body", align="j")

    # 参考文献（优先用真实条目）
    rl = ref_list or P["refs"]
    if rl:
        _para(doc, "参考文献", kind="h1")
        for i, r in enumerate(rl, 1):
            r = re.sub(r"^\[\d+\]\s*", "", r)
            _para(doc, "[%d] %s" % (i, r), kind="ref", align="j")
        stats["refs"] = len(rl)

    doc.save(out_path)
    return out_path, stats


# ---------------------------------------------------------------- 格式自检
def check(docx_path, md="", fig_list=None, ref_list=None):
    """对版式化产出做确定性自检：页面/字体/标题编号/图表编号/参考文献/图数。"""
    issues, warns = [], []
    try:
        from docx import Document
        from docx.shared import Cm
        doc = Document(docx_path)
    except Exception as e:
        return {"ok": False, "issues": ["无法打开 docx：%s" % str(e)[:120]], "warns": []}
    sec = doc.sections[0]

    def cm(v):
        return round(v.cm, 2) if v is not None else None
    if cm(sec.left_margin) != PAGE_CM["ml"] or cm(sec.top_margin) != PAGE_CM["mt"]:
        issues.append("页边距不符合模板（应为 上2.5/下2.5/左3.0/右2.5cm，实际 上%s/左%s）"
                      % (cm(sec.top_margin), cm(sec.left_margin)))
    paras = [p for p in doc.paragraphs if p.text.strip()]
    if not paras:
        issues.append("文档为空")
    text = "\n".join(p.text for p in paras)
    if "摘要" not in text:
        issues.append("缺少中文摘要")
    if "关键词" not in text:
        issues.append("缺少关键词")
    if not re.search(r"\bAbstract\b", text):
        warns.append("缺少英文摘要（Abstract）")
    if "参考文献" in text:
        n_ref = len(re.findall(r"^\[\d+\]", text, re.M))
        if n_ref == 0:
            issues.append("有参考文献标题但无条目")
        elif n_ref < 5:
            warns.append("参考文献仅 %d 条，期刊通常要求 ≥5–10 条" % n_ref)
    else:
        issues.append("缺少参考文献")
    figs = [p for p in paras if re.match(r"^图\s*\d+", p.text.strip())]
    n_pics = len(doc.inline_shapes)
    if n_pics == 0:
        issues.append("正文没有插图（期刊论文至少需要结果图）")
    if n_pics and len(figs) < n_pics:
        warns.append("有 %d 张图但图题仅 %d 条（图题应为「图N　说明」）" % (n_pics, len(figs)))
    tabs = [p for p in paras if re.match(r"^表\s*\d+", p.text.strip())]
    if len(doc.tables) and not tabs:
        warns.append("有表格但缺少「表N」表题")
    # 标题层级编号连续性
    h1 = [p.text.strip() for p in paras if re.match(r"^\d+\s", p.text.strip())]
    if not h1:
        warns.append("未检测到编号章节标题（如「1　引言」）")
    # 残留占位符
    bad = re.findall(r"TBD|TODO|【待填】|详见后文|类似上一步", text)
    if bad:
        issues.append("正文残留占位符：" + "、".join(sorted(set(bad))))
    if md:
        fences = len(re.findall(r"^```", md, re.M))
        if fences:
            issues.append("Markdown 源仍有 %d 处代码栅栏" % fences)
    return {"ok": not issues, "issues": issues, "warns": warns,
            "stats": {"paragraphs": len(paras), "pictures": n_pics,
                      "tables": len(doc.tables), "figure_captions": len(figs),
                      "table_captions": len(tabs),
                      "refs": len(ref_list or [])},
            "spec": SPEC_LABEL}

# ---------------------------------------------------------------- 结果表（确定性）
def main_table(results):
    """从 results.json 生成主结果表（Markdown 三线表，均值±标准差）。"""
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
    for key, label in (("leaky_rf", "RF（泄漏协议）"), ("corrected_rf", "RF（修正协议）"),
                       ("leaky_lr", "LR（泄漏协议）"), ("corrected_lr", "LR（修正协议）"),
                       ("leaky_knn", "kNN（泄漏协议）"), ("corrected_knn", "kNN（修正协议）")):
        g = agg.get(key)
        if has_m(g):
            rows.append([label] + [cell(g, c) for c in COMP if c in g])
            COMP = tuple(c for c in COMP if c in g) or COMP
    if not rows:
        for key, g in agg.items():
            if has_m(g) and "Accuracy" in g:
                rows.append([key] + [cell(g, c) for c in COMP if c in g])
    if not rows:
        return ""
    head = ["方法 / 配置"] + [c for c in COMP]
    md = ["| " + " | ".join(head) + " |",
          "|" + "|".join(["---"] * len(head)) + "|"]
    md += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(md)


# ---------------------------------------------------------------- 确定性装配
_ORDER = [
    ("摘要", r"摘\s*要|中文摘要"),
    ("关键词", r"关键词"),
    ("Abstract", r"^\s*(英文题目|英文摘要|Abstract|Index\s*Terms)"),
    ("引言", r"引\s*言|绪\s*论|背景与动机"),
    ("相关工作", r"相关工作|研究现状|文献综述"),
    ("方法", r"方\s*法|模型|系统设计"),
    ("实验", r"实\s*验|结果与分析|结果分析|评估"),
    ("结论", r"结\s*论|总\s*结|结束语|未来工作"),
    ("参考文献", r"参考文献|References"),
]


def _bucket(head):
    for name, pat in _ORDER:
        if re.search(pat, head or "", re.I):
            return name
    return "其他"


def normalize(md, figs=None, refs=None, table=None):
    """确定性装配：合并同类章节 → 固定顺序 → 补结果表与插图 → 参考文献置尾。
    消除 AI 造成的结构问题（参考文献居中、缺表、重复章节、缺图）。"""
    title, secs = _split_sections(md)
    groups, last = {}, None
    for sec in secs:
        b = _bucket(sec["head"])
        if b == "其他":
            # 按原顺序并入上一个正文章节，保留其标题作为三级标题
            key = last or "引言"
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

    out = ["# " + (title or "（未命名论文）"), ""]
    for name in ("摘要", "关键词", "Abstract"):
        body = merged(name)
        if body:
            out += ["## %s" % name, "", body, ""]
    # 中文章节：规范编号
    num = 0
    for name in ("引言", "相关工作", "方法", "实验", "结论"):
        body = merged(name)
        if not body and name != "实验":
            continue
        num += 1
        head = "%d　%s" % (num, name)
        if name == "实验":
            if table and not re.search(r"^\|", body or "", re.M):
                body = (body or "") + "\n\n" + table
            miss = [f for f in (figs or [])
                    if os.path.basename(f["path"]) not in (body or "")]
            if miss:
                body = (body or "") + "\n\n" + "\n\n".join(
                    "![](%s)\n\n%s" % (os.path.basename(f["path"]), f["caption"]) for f in miss)
        out += ["## %s" % head, "", (body or "（本节内容待补充）").strip(), ""]
    # 说明：未归类章节已在分组阶段并入相邻正文，此处不再输出附录块
    out += ["## 参考文献", ""]
    rl = refs or []
    out += ["[%d] %s" % (i, re.sub(r"^\[\d+\]\s*", "", r)) for i, r in enumerate(rl, 1)]
    if not rl:
        out += ["（参考文献待作者补充：文献库为空）"]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"
