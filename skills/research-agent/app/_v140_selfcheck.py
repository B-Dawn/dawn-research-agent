#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""破晓源码改动后的**格式化表达式回归自检**（V140 新增）。

为什么需要这个自检（V140 连续踩坑两次）：
  往提示词里加约束文本时，约束串里出现了裸 `%`（如「ρ=1%」），
  而整段又走 `%` 格式化 → `TypeError: not enough arguments for format string`；
  改成拼接后又踩 `not all arguments converted during string formatting`。
  两次都是**运行时才炸**，且破晓会把异常吞成「环节失败」，看不出是格式问题。

  本自检用打桩（`_ai` 直接返回、model 恒可用）真调 `_run_exp_analyze` 与
  `_run_paper_gen`，断言两者都返回 ok —— 格式化错误会在此直接暴露，
  不必等整条论文链路跑 20 分钟才发现。

用法：
  ① 在 app 目录下运行：python _v140_selfcheck.py
  ② 或作为 CI：先 `import paperflow`，再跑 main()
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
APP = r"D:\workbuddy工作空间\2026-09-03-22-53-37\破晓科研系统\skills\research-agent\app"
RESULTS = (r"D:\workbuddy工作空间\2026-09-27-15-11-36\科研"
           r"\datasets\derived\results_final.json")

sys.path.insert(0, APP)
os.chdir(APP)
import paperflow as pf          # noqa: E402


def main():
    fails = []
    res = json.load(open(RESULTS, encoding="utf-8"))
    cache = {
        "results": res,
        "exp_plan": {"model": {"detector": "TF-IDF+LR"}, "baselines": ["B1"],
                     "ablations": ["A1"]},
        "refined_topic": "T", "topic": "T",
        "analysis_md": "AM", "refs": [], "figures": [],
        "socratic_qa": [{"q": "q1", "a": "a1"}],
    }
    opts = {"lang": "en", "template": "ieee"}

    # —— 打桩：只验格式化与拼装，不发真实 LLM 请求 ——
    pf._ai = lambda *a, **k: "STUB"
    pf.model.status = lambda: {"ok": True}
    pf._profile_md = lambda: "(画像)"
    pf.builtin.check_degenerate = lambda r: {"ok": True, "note": "ok"}

    #A组：_run_exp_analyze（V140 事故点①）
    for lang in ("en", "zh"):
        try:
            r = pf._run_exp_analyze("admin", {"lang": lang}, dict(cache))
            ok = r.get("status") == "ok"
            print("  [A] _run_exp_analyze(lang=%s) → %s %s"
                  % (lang, r.get("status"), "" if ok else r.get("error")))
            if not ok:
                fails.append("exp_analyze/lang=%s: %s" % (lang, r.get("error")))
        except Exception as e:
            print("  [A] _run_exp_analyze(lang=%s) 抛异常: %s: %s"
                  % (lang, type(e).__name__, str(e)[:120]))
            fails.append("exp_analyze/lang=%s 抛 %s" % (lang, type(e).__name__))

    # B 组：_run_paper_gen（V140 事故点②③）
    for lang in ("en", "zh"):
        try:
            r = pf._run_paper_gen("admin", {"lang": lang, "template": "ieee"},
                                  dict(cache))
            ok = r.get("status") == "ok"
            print("  [B] _run_paper_gen(lang=%s) → %s %s"
                  % (lang, r.get("status"), "" if ok else str(r.get("error"))[:80]))
            if not ok:
                fails.append("paper_gen/lang=%s: %s" % (lang, r.get("error")))
        except Exception as e:
            print("  [B] _run_paper_gen(lang=%s) 抛异常: %s: %s"
                  % (lang, type(e).__name__, str(e)[:120]))
            fails.append("paper_gen/lang=%s 抛 %s" % (lang, type(e).__name__))

    # C 组：直接解析**源文件**的 AST（不能用 inspect.getsource——打桩后拿到的是包装代码），
    #    检查参与 `%` 格式化的字符串字面量里有没有裸 %（注释里的不算）
    import ast as _ast
    import re as _re
    _src = open(os.path.join(APP, "paperflow.py"), encoding="utf-8").read()
    _tree = _ast.parse(_src)
    _nodes = {n.name: n for n in _tree.body
              if isinstance(n, _ast.FunctionDef) and n.name in
              ("_run_exp_analyze", "_run_paper_gen")}
    for fn in ("_run_exp_analyze", "_run_paper_gen"):
        node = _nodes.get(fn)
        if node is None:
            print("  [C] %s 未找到，跳过" % fn)
            continue
        bad = []
        for n in _ast.walk(node):
            if (isinstance(n, _ast.BinOp) and isinstance(n.op, _ast.Mod)
                    and isinstance(n.left, _ast.Constant)
                    and isinstance(n.left.value, str)):
                s = n.left.value
                for m in _re.finditer(r"\d\s*%", s):     # 「20%」这类数字紧跟百分号
                    bad.append(s[max(0, m.start() - 6):m.end() + 4])
                for m in _re.finditer(r"%(?!%|[sdfx%])", s):   # 裸 %
                    bad.append(repr(s[max(0, m.start() - 8):m.start() + 8]))
        if bad:
            print("  [C] %s 参与格式化的字符串含裸 %%：%s" % (fn, bad[:3]))
            fails.append("%s 格式化串含裸 %%" % fn)
        else:
            print("  [C] %s 参与格式化的字符串无裸 %%　OK" % fn)

    print("=" * 68)
    if fails:
        print("自检失败 %d 项：" % len(fails))
        for f in fails:
            print("  ✗ " + f)
        return 1
    print("自检全部通过（格式化表达式、约束拼接、语言分支）")
    return 0


if __name__ == "__main__":
    sys.exit(main())