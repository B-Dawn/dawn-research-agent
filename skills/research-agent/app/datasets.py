# -*- coding: utf-8 -*-
"""datasets —— 数据集注册表与加载器。

补上破晓此前缺失的一环：实验脚本只能跑「AI 现场编的仿真数据」，真实数据集
（如 UAVIDS-2025.csv）无法进入实验环节，导致论文地基不成立。

设计：
- 注册表落盘 `data/datasets.json`，记录每个数据集的本地路径、格式、规模、列信息；
- 注册时自动探测 CSV/TSV/JSON/NPZ 的形状与列名，供实验方案与脚本引用；
- 实验脚本运行时，注入环境变量 `POXIAO_DATASET_<ID>` 与 `POXIAO_DATASETS`（JSON），
  脚本据此读取真实数据；同时把数据集目录加入脚本可见路径；
- 提供 `load(name)` 供服务端进程直接读取（结果分析、图表环节用）。
"""
import csv
import io
import json
import os
import re
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = (os.environ.get("POXIAO_DATA_DIR") or os.path.abspath(os.path.join(_HERE, "..", "data")))  # 云沙箱部署时指向项目外持久目录，避免每次发布覆盖运行数据
_FILE = os.path.join(_DATA_DIR, "datasets.json")
_LOCK = threading.Lock()

_EMPTY = {"items": {}}

SUPPORTED_EXT = (".csv", ".tsv", ".txt", ".json", ".jsonl", ".npz", ".npy", ".parquet")


def _read():
    try:
        with io.open(_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return dict(_EMPTY)
        d.setdefault("items", {})
        return d
    except Exception:
        return dict(_EMPTY)


def _write(d):
    os.makedirs(_DATA_DIR, exist_ok=True)
    tmp = _FILE + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _FILE)


def _slug(text):
    """把数据集名归一化成环境变量友好的 id。"""
    s = re.sub(r"[^0-9A-Za-z_]+", "_", str(text or "").strip()).strip("_").upper()
    return s[:48] or "DATASET"


def _human(n):
    try:
        n = float(n)
    except Exception:
        return str(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.1f %s" % (n, unit)) if unit != "B" else ("%d B" % int(n))
        n /= 1024.0
    return str(n)


def probe(path):
    """探测数据集形状与列信息。返回 dict（失败时带 error）。"""
    info = {"path": os.path.abspath(path), "size": 0, "rows": None,
            "cols": None, "columns": [], "ext": "", "error": ""}
    if not os.path.isfile(path):
        info["error"] = "文件不存在"
        return info
    info["size"] = os.path.getsize(path)
    info["ext"] = os.path.splitext(path)[1].lower()

    try:
        if info["ext"] in (".csv", ".tsv", ".txt"):
            delim = "\t" if info["ext"] == ".tsv" else ","
            with io.open(path, encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.reader(f, delimiter=delim)
                header = next(reader, None)
                if header:
                    info["columns"] = [str(c).strip() for c in header]
                    info["cols"] = len(header)
                n = 0
                for _ in reader:
                    n += 1
                    if n >= 2_000_000:
                        break
                info["rows"] = n
        elif info["ext"] in (".json", ".jsonl"):
            if info["ext"] == ".jsonl":
                n = 0
                first = None
                with io.open(path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        if not s:
                            continue
                        if first is None:
                            first = s
                        n += 1
                        if n >= 200_000:
                            break
                info["rows"] = n
                obj = json.loads(first) if first else None
            else:
                with io.open(path, encoding="utf-8", errors="replace") as f:
                    obj = json.load(f)
                if isinstance(obj, list):
                    info["rows"] = len(obj)
                    obj = obj[0] if obj else None
                elif isinstance(obj, dict):
                    info["rows"] = len(obj)
            if isinstance(obj, dict):
                info["columns"] = list(obj.keys())[:80]
                info["cols"] = len(info["columns"])
        elif info["ext"] == ".npz":
            import numpy as np
            with np.load(path, allow_pickle=False) as z:
                info["columns"] = list(z.files)[:80]
                info["cols"] = len(info["columns"])
                info["rows"] = int(z[z.files[0]].shape[0]) if z.files else None
        elif info["ext"] == ".npy":
            import numpy as np
            a = np.load(path, mmap_mode="r", allow_pickle=False)
            info["rows"] = int(a.shape[0]) if a.ndim else 1
            info["cols"] = int(a.shape[1]) if a.ndim > 1 else 1
        else:
            info["error"] = "暂不支持探测该格式（仍可注册，脚本内自行读取）"
    except Exception as e:
        info["error"] = "%s: %s" % (type(e).__name__, str(e)[:160])
    return info


def register(path, name="", note="", by=""):
    """注册一个数据集。path 必须是已存在的本地文件。"""
    p = os.path.abspath((path or "").strip().strip('"').strip("'"))
    if not os.path.isfile(p):
        return {"ok": False, "error": "文件不存在：%s" % p}
    disp = (name or os.path.splitext(os.path.basename(p))[0]).strip()
    did = _slug(disp)
    info = probe(p)
    with _LOCK:
        d = _read()
        items = d["items"]
        base, k = did, 2
        while did in items and items[did].get("path") != p:
            did = "%s_%d" % (base, k)
            k += 1
        items[did] = {
            "id": did, "name": disp, "path": p, "note": str(note or "")[:400],
            "by": by, "size": info["size"], "size_human": _human(info["size"]),
            "rows": info["rows"], "cols": info["cols"], "columns": info["columns"],
            "ext": info["ext"], "probe_error": info["error"],
            "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        }
        _write(d)
        return {"ok": True, "item": items[did]}


def unregister(did):
    with _LOCK:
        d = _read()
        if did not in d["items"]:
            return {"ok": False, "error": "未找到该数据集"}
        d["items"].pop(did)
        _write(d)
    return {"ok": True}


def items():
    with _LOCK:
        d = _read()
    return list(d["items"].values())


def get(did):
    with _LOCK:
        d = _read()
    return d["items"].get((did or "").strip())


def resolve(did_or_name):
    """按 id 或名称解析数据集（容忍大小写与后缀差异）。"""
    key = (did_or_name or "").strip()
    if not key:
        return None
    for it in items():
        if it["id"] == key:
            return it
    low = key.lower()
    for it in items():
        if it["name"].lower() == low or os.path.basename(it["path"]).lower() == low:
            return it
    return None


def load(did_or_name, **kw):
    """服务端直接读取数据集。CSV → dict of lists；NPZ → dict of arrays。

    大文件请优先在实验脚本内分块读取（脚本可用环境变量拿到路径）。
    """
    it = resolve(did_or_name)
    if not it:
        raise KeyError("未注册的数据集：%s" % did_or_name)
    p, ext = it["path"], it["ext"]
    if ext in (".csv", ".tsv", ".txt"):
        import csv as _csv
        delim = "\t" if ext == ".tsv" else ","
        cols, rows = [], []
        with io.open(p, encoding="utf-8", errors="replace", newline="") as f:
            r = _csv.reader(f, delimiter=delim)
            cols = next(r, [])
            for i, row in enumerate(r):
                if kw.get("limit") and i >= kw["limit"]:
                    break
                rows.append(row)
        return {"columns": cols, "rows": rows}
    if ext == ".npz":
        import numpy as np
        return dict(np.load(p, allow_pickle=False))
    if ext == ".npy":
        import numpy as np
        return np.load(p, mmap_mode="r", allow_pickle=False)
    with io.open(p, encoding="utf-8", errors="replace") as f:
        return json.load(f)


def env_for(ids, extra_dirs=None):
    """构造注入实验脚本子进程的环境变量。

    - POXIAO_DATASETS：JSON，{id, name, path, ext, rows, cols, columns}
    - POXIAO_DATASET_<ID>：该数据集的绝对路径（脚本直接用，最省事）
    """
    picked = []
    for x in (ids or []):
        it = resolve(x)
        if it:
            picked.append(it)
    env = dict(os.environ)
    env["POXIAO_DATASETS"] = json.dumps(
        [{"id": it["id"], "name": it["name"], "path": it["path"], "ext": it["ext"],
          "rows": it["rows"], "cols": it["cols"], "columns": it["columns"],
          "label": guess_label_column(it.get("columns") or [])}
         for it in picked], ensure_ascii=False)
    for it in picked:
        env["POXIAO_DATASET_%s" % it["id"]] = it["path"]
    if picked:
        env["POXIAO_DATA_DIR"] = os.path.dirname(picked[0]["path"])
    dirs = [os.path.dirname(it["path"]) for it in picked] + list(extra_dirs or [])
    if dirs:
        old = env.get("PYTHONPATH") or ""
        env["PYTHONPATH"] = os.pathsep.join(dirs + ([old] if old else []))
    return env


def guess_label_column(columns):
    """从列名推测标签列（供 prompt 提示与结果分析使用）。"""
    common = ("label", "labels", "class", "category", "target", "y",
              "attack_type", "attacktype", "attack_cat", "type", "类别", "标签")
    low = [str(c).strip().lower() for c in (columns or [])]
    for want in common:
        for i, c in enumerate(low):
            if c == want:
                return columns[i]
    for want in common:
        for i, c in enumerate(low):
            if want in c:
                return columns[i]
    return ""


def brief_for_prompt(ids, max_cols=40):
    """给实验方案/脚本 prompt 用的人类可读数据集摘要。"""
    lines = []
    for x in (ids or []):
        it = resolve(x)
        if not it:
            continue
        cols = it.get("columns") or []
        shown = ", ".join(cols[:max_cols])
        if len(cols) > max_cols:
            shown += " …(共 %d 列)" % len(cols)
        lab = guess_label_column(cols)
        lines.append(
            "- id=%s  name=%s\n  路径: %s\n  格式: %s  规模: %s 行 × %s 列  文件: %s\n"
            "  列名: %s\n  推测标签列: %s"
            % (it["id"], it["name"], it["path"], it["ext"] or "?",
               it.get("rows") if it.get("rows") is not None else "?",
               it.get("cols") if it.get("cols") is not None else "?",
               it.get("size_human") or "", shown or "(未探测到列名)",
               lab or "(未识别，请在脚本里自行确认标签列)"))
    return "\n".join(lines)
