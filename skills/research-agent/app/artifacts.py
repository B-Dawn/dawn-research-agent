#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""论文产物的「打包下载」与「到期清除」（零依赖）。

用户口径：
  论文跑完 → 提示下载「实验数据 + 实验脚本 + 论文（Word/Markdown）+ 结果图」；
  未下载 → 只保留 30 天，到期自动清除（每条论文显示删除倒计时）；
  下载过 → 转「长期保留」，不再倒计时。

本模块负责：
  1) build_zip(by, tid) —— 打包该论文的成果为 zip（内存生成，直接回给前端），
     并调用 tasks.mark_downloaded 停止倒计时；
  2) sweep()            —— 扫描全部用户，清除「已到期且未下载」论文的产物：
       · data/paperflow/<tid>/ 整个目录（分轮草稿 + 终稿 + 实验数据 + 图）
       · pipeline / paperflow 里该任务的状态槽（这就是"那些缓存"）
       · 「我的论文」里的 docx 与提取文本，并移除该台账条目
     任务记录本身保留（写 cleared_at 墓碑），便于知道它曾经存在过。

注：任务记录/台账行是"数据"，这里清的是"产物与缓存"，两者不混。
"""

import io
import os
import re
import shutil
import time
import zipfile

import tasks
import paperflow
import workbench as wb

_DATA_DIR = paperflow._DATA_DIR


def _safe_user(by):
    return re.sub(r"[^\w\-]", "", by or "u") or "u"


def paper_files_dir():
    return os.path.join(_DATA_DIR, "paper_files")


def paper_texts_dir():
    return os.path.join(_DATA_DIR, "paper_texts")


def find_mypaper(by, tid):
    """按 task_id 找「我的论文」条目（入库时写入了 task_id）。"""
    tid = (tid or "").strip()
    if not tid:
        return {}
    try:
        for p in (wb.mp_list(by) or []):
            if (p.get("task_id") or "").strip() == tid:
                return p
    except Exception:
        pass
    return {}


def collect(by, tid):
    """该任务可打包的成果文件：[(zip 内路径, 绝对路径)]。"""
    d = paperflow.out_dir(tid, create=False)
    items = []
    for name in paperflow.ARTIFACT_KEEP:
        p = os.path.join(d, name)
        if os.path.isfile(p):
            items.append((name, p))
    figd = os.path.join(d, "figures")
    if os.path.isdir(figd):
        for fn in sorted(os.listdir(figd)):
            p = os.path.join(figd, fn)
            if os.path.isfile(p):
                items.append(("figures/" + fn, p))
    # 兜底：产物目录已被清理过（但论文还在「我的论文」里）
    mp = find_mypaper(by, tid)
    mid = mp.get("id") or ""
    if mid:
        u = _safe_user(by)
        dp = os.path.join(paper_files_dir(), "%s_%s.docx" % (mid, u))
        if os.path.isfile(dp) and not any(n == "paper_final.docx" for n, _ in items):
            items.append(("paper_final.docx", dp))
        tp = os.path.join(paper_texts_dir(), "%s_%s.txt" % (mid, u))
        if os.path.isfile(tp):
            items.append(("paper_fulltext.txt", tp))
    return items


def _readme(row, tid, items, reason=""):
    sc = row.get("score")
    lines = [
        "破晓科研系统 · 论文成果包",
        "==============================",
        "题目：%s" % (row.get("title") or "（未命名）"),
        "任务编号：%s" % tid,
        "类型：%s" % (row.get("input_type") or ""),
        "盲审得分：%s" % ("—" if sc in (None, "") else sc),
        "完成时间：%s" % (row.get("finished") or "—"),
        "打包时间：%s" % time.strftime("%Y-%m-%d %H:%M"),
        "",
        "包含文件（%d 个）：" % len(items),
    ]
    lines += ["  - " + n for n, _ in items]
    lines += [
        "",
        "说明：",
        "  1. paper_final.docx / paper_final.md —— 最终论文（期刊版式）；",
        "  2. results.json —— 实验中真实跑出的数据（论文数字的唯一来源）；",
        "  3. exp_uav_ids.py —— 自动化实验脚本，可在本地复现；",
        "  4. figures/ —— 结果图（300dpi）；",
        "  5. format_report.json / gate_report.json —— 版式自检与质量门禁报告。",
        "  跑完时已清理分轮草稿与逐轮审稿原文；本包即该论文的完整成果，请妥善保存。",
    ]
    if reason:
        lines += ["", "备注：%s" % reason]
    return "\n".join(lines)


def build_zip(by, tid):
    """打包成果。返回 (zip 文件名, bytes, 清单)；无成果则 (None, None, [])。

    打包成功即视为「用户已取走成果」→ 停止 30 天倒计时（转长期保留）。
    """
    tid = (tid or "").strip() or tasks.cur(by)
    row = tasks.get(by, tid) or {}
    items = collect(by, tid)
    if not items:
        return None, None, []
    title = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", (row.get("title") or "论文").strip())[:60]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", _readme(row, tid, items))
        for name, p in items:
            try:
                z.write(p, name)
            except Exception:
                pass
    try:
        tasks.mark_downloaded(by, tid)
    except Exception:
        pass
    return "%s_%s.zip" % (title or "paper", tid), buf.getvalue(), [n for n, _ in items]


# ================================================================ 到期清除
def clear_task(by, tid, reason="到期自动清除"):
    """清除某任务的产物与引擎缓存（保留任务记录，写墓碑）。返回明细。"""
    detail = {"by": by, "task_id": tid, "dir_removed": False, "files": 0,
              "mypaper_removed": "", "reason": reason}
    # 1) 磁盘产物目录（终稿 + 实验数据 + 图 + 报告）
    d = paperflow.out_dir(tid, create=False)
    if os.path.isdir(d):
        n = 0
        for _r, _ds, fs in os.walk(d):
            n += len(fs)
        try:
            shutil.rmtree(d)
            detail["dir_removed"] = True
            detail["files"] = n
        except Exception as e:
            detail["error"] = str(e)[:140]
    # 2) 引擎状态槽 —— 即 pipeline.json / paperflow.json 里这篇论文的 cache 与 stages
    for mod in ("pipeline", "paperflow"):
        try:
            m = __import__(mod)
            if hasattr(m, "drop_task"):
                m.drop_task(by, tid)
        except Exception:
            pass
    # 3) 「我的论文」条目 + docx + 提取文本
    mp = find_mypaper(by, tid)
    mid = mp.get("id") or ""
    if mid:
        u = _safe_user(by)
        for p in (os.path.join(paper_files_dir(), "%s_%s.docx" % (mid, u)),
                  os.path.join(paper_texts_dir(), "%s_%s.txt" % (mid, u))):
            try:
                if os.path.isfile(p):
                    os.remove(p)
            except Exception:
                pass
        try:
            wb.mp_remove(mid, by)
            detail["mypaper_removed"] = mid
        except Exception:
            pass
    # 4) 墓碑：记录本身留着（知道它曾经存在），只标记产物已清除
    try:
        tasks.patch(by, tid, {"cleared_at": time.strftime("%Y-%m-%d %H:%M"),
                              "clear_note": reason, "expires_at": ""})
    except Exception:
        pass
    return detail


def sweep(now=None, dry=False):
    """清除全部「已到期且未下载」的论文产物。返回明细列表。"""
    out = []
    for by, tid in tasks.due_items(now=now):
        if dry:
            out.append({"by": by, "task_id": tid, "dry": True})
            continue
        try:
            out.append(clear_task(by, tid, reason="未下载，30 天保留期已满，自动清除"))
        except Exception as e:
            out.append({"by": by, "task_id": tid, "error": str(e)[:140]})
    return out


def retention_info(by, tid):
    """界面用：该论文的保留/倒计时状态（含是否还有可下载产物）。"""
    st = dict(tasks.retention_state(by, tid) or {})
    try:
        st["has_files"] = bool(collect(by, tid))
    except Exception:
        st["has_files"] = False
    return st


def backfill_retention(days=None):
    """给「已跑完但尚未登记保留策略」的历史论文补上 finished + expires_at（启动时跑一次）。

    新流程里 set_retention 由 paperflow.run 收尾时写入；本函数只兜历史数据：
    优先取任务台账的 finished，为空则取「我的论文」里那份台账的 finished（入库时间）。
    已清除(cleared_at) / 已下载 / 已设过 expires_at 的一律跳过，保证幂等。
    """
    days = days or tasks.RETENTION_DAYS
    n = 0
    for by in tasks.users():
        for row in tasks.items(by, include_empty=True):
            tid = (row.get("id") or "").strip()
            if not tid or row.get("cleared_at") or row.get("downloaded_at") \
                    or row.get("expires_at") or row.get("retention") == tasks.RET_KEEP:
                continue
            fin = (row.get("finished") or "").strip()
            mp = {}
            if not fin:
                mp = find_mypaper(by, tid)
                fin = (mp.get("finished") or "").strip()
            if not fin:
                continue
            ts = tasks._parse_ts(fin) or time.time()
            data = {"finished": fin, "retention": tasks.RET_30D,
                    "expires_at": tasks._fmt_ts(ts + days * 86400)}
            if mp:                       # 已在「我的论文」入库 → 确认是已完成论文
                data["status"] = tasks.ST_DONE
            try:
                tasks.patch(by, tid, data)
                n += 1
            except Exception:
                pass
    return n
