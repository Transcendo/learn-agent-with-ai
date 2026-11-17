"""在内置查询集上对比三种检索方法（需要先完成 retrieval.py）。

运行：python3 compare.py          # 汇总表 + 每条查询的前 3 名
      python3 compare.py -v       # 额外打印每条查询中相关文档在各方法里的名次
"""

import sys

from corpus import DOCS, QUERIES
from retrieval import METHODS, recall_at_k, search

K = 3


def main(verbose: bool = False) -> None:
    totals = {m: 0.0 for m in METHODS}
    print(f"{'kind':8s} {'bm25':>5s} {'dense':>6s} {'hybrid':>7s}  query")
    for q in QUERIES:
        results = {m: search(m, q["query"], DOCS) for m in METHODS}
        recalls = {m: recall_at_k(results[m], q["relevant"], K) for m in METHODS}
        for m in METHODS:
            totals[m] += recalls[m]
        print(f"{q['kind']:8s} {recalls['bm25']:5.2f} {recalls['dense']:6.2f} {recalls['hybrid']:7.2f}  "
              f"{q['query']}  (relevant={q['relevant']})")
        for m in METHODS:
            top = ", ".join(("*" if d in q["relevant"] else "") + d for d in results[m][:K])
            line = f"{'':8s}   {m:6s} top{K}: {top}"
            if verbose:
                ranks = [results[m].index(d) + 1 if d in results[m] else "-" for d in q["relevant"]]
                line += f"   相关文档名次: {ranks}"
            print(line)
    n = len(QUERIES)
    print("\n" + "  ".join(f"{m} recall@{K} = {totals[m] / n:.2f}" for m in METHODS))
    print("（* 表示相关文档；名次 - 表示不在该方法的前 10 个候选中）")


if __name__ == "__main__":
    main(verbose="-v" in sys.argv)
