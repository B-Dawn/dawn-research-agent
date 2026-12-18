# -*- coding: utf-8 -*-
"""数据集接入链路自检（确定性，不调用 AI，可随时复跑）。

覆盖：
  1. datasets 模块：探测 / 注册 / 解析 / 环境注入 / 标签列推测
  2. 子进程通过 POXIAO_DATASETS 读到真实文件
  3. 数据集驱动兜底脚本在真实数据上跑通并产出契约化 results.json
  4. 产出的数字能被 builtin.check_numbers 溯源

用法（必须用带 sklearn/pandas 的解释器；本文件所在目录即工作目录）：
    python _test_datasets.py [数据集绝对路径]
不传路径时自动查找 `UAVIDS-2025.csv` 的常见位置。
"""
import io
import json
import os
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
os.chdir(_HERE)

import builtin          # noqa: E402
import datasets as ds   # noqa: E402
import paperflow as pf  # noqa: E402

_CANDIDATES = [
    r"D:\workbuddy工作空间\2026-09-27-15-11-36\科研\数据集\UAVIDS-2025.csv",
    os.path.join(_HERE, "..", "data", "UAVIDS-2025.csv"),
]

_fails = []


def check(name, cond, detail=""):
    print(("  ✓ " if cond else "  ✗ ") + name + (("  — " + str(detail)[:200]) if detail else ""))
    if not cond:
        _fails.append(name)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else ""
    if not path or not os.path.isfile(path):
        for c in _CANDIDATES:
            if os.path.isfile(c):
                path = c
                break
    print("数据集:", path or "(未找到)")
    if not path or not os.path.isfile(path):
        print("跳过：未提供数据集路径")
        return 0

    print("\n[1] datasets 模块")
    info = ds.probe(path)
    check("probe 探测到行列", bool(info["rows"]) and bool(info["cols"]),
          "%s 行 × %s 列" % (info["rows"], info["cols"]))
    r = ds.register(path, name="UAVIDS-2025", note="自检注册")
    check("register 成功", bool(r.get("ok")), r.get("error", ""))
    did = (r.get("item") or {}).get("id")
    check("resolve 可解析", ds.resolve(did) is not None)
    lab = ds.guess_label_column(info.get("columns") or [])
    check("标签列推测非空", bool(lab), "推测=%s" % lab)
    brief = ds.brief_for_prompt([did])
    check("prompt 摘要含路径与标签列", path in brief and "推测标签列" in brief)

    print("\n[2] 环境注入")
    env = ds.env_for([did])
    check("POXIAO_DATASETS 已设置", bool(env.get("POXIAO_DATASETS")))
    check("POXIAO_DATASET_<ID> 已设置", env.get("POXIAO_DATASET_" + did) == os.path.abspath(path))
    meta = json.loads(env["POXIAO_DATASETS"])
    check("环境 meta 含 label 字段", bool(meta and meta[0].get("label")))

    print("\n[3] 数据集驱动兜底脚本")
    td = tempfile.mkdtemp(prefix="dsfb_")
    sp = os.path.join(td, "exp_ds_fallback.py")
    io.open(sp, "w", encoding="utf-8").write(pf._DATASET_FALLBACK)
    rp = os.path.join(td, "results.json")
    p = subprocess.run([pf._VENV_PY, sp, rp], capture_output=True, text=True,
                       env=env, cwd=td, timeout=1800)
    check("脚本退出码为 0", p.returncode == 0, (p.stderr or "")[-300:])
    if p.returncode != 0:
        return 1
    res = json.load(io.open(rp, encoding="utf-8"))
    for k in ("seeds", "per_seed", "aggregate", "dataset", "runtime_sec"):
        check("results.json 含键 %s" % k, k in res)
    agg = res.get("aggregate") or {}
    check("aggregate 为 {mean,std} 结构",
          all(isinstance(v, dict) and "mean" in v and "std" in v for v in agg.values()))
    check("泄漏消融字段存在", "leakage_gap_accuracy" in agg,
          "gap=%.4f" % (agg.get("leakage_gap_accuracy", {}).get("mean", float("nan"))))

    print("\n[4] 数字可否被门禁溯源")
    d = res.get("dataset") or {}
    a = agg
    paper = ("随机森林准确率 %.4f，剔除标识符列后 %.4f，差 %.4f；"
             "数据集 %d 行。无来源数字 0.7777。"
             % (a["rf_all_columns_accuracy"]["mean"],
                a["rf_without_identifier_accuracy"]["mean"],
                a["leakage_gap_accuracy"]["mean"], d.get("rows") or 0))
    g = builtin.check_numbers(paper, res)
    uns = g.get("unsourced") or []
    check("真实数字全部溯源成功", len(uns) == 1, "未溯源=%s" % uns)
    check("确实抓到了植入的假数字 0.7777", any("0.7777" in str(x) for x in uns), uns)

    print("\n" + "=" * 66)
    if _fails:
        print("失败 %d 项：%s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("全部通过：真实数据集 → 环境注入 → 真实验 → 数字可溯源")
    return 0


if __name__ == "__main__":
    sys.exit(main())
