"""打印裁判校准报告（需要先完成 judge_metrics.py）。

运行：python3 report.py
"""

from dataset import RECORDS
from judge_metrics import LABELS, agreement_rate, cohen_kappa, confusion_matrix, judge_labels, position_bias


def print_matrix(title, matrix):
    print(f"\n{title}（行 = 人工，列 = 裁判）")
    print("        " + "".join(f"{p:>6}" for p in LABELS))
    for t in LABELS:
        print(f"{t:>6}  " + "".join(f"{matrix[t][p]:>6}" for p in LABELS))


def main() -> None:
    human = [r["human"] for r in RECORDS]
    rows = [
        ("只看 A 先 B 后", judge_labels(RECORDS, "ab")),
        ("只看 B 先 A 后", judge_labels(RECORDS, "ba")),
        ("交换去偏", judge_labels(RECORDS, "debiased")),
        ("基线：永远判 A", ["A"] * len(RECORDS)),
    ]
    print(f"{len(RECORDS)} 条记录，人工标签分布：" + "，".join(f"{k} {human.count(k)}" for k in LABELS))
    print(f"\n{'裁判':<14}{'一致率':>8}{'kappa':>9}")
    for name, pred in rows:
        print(f"{name:<14}{agreement_rate(human, pred):>8.2f}{cohen_kappa(human, pred):>9.3f}")

    bias = position_bias(RECORDS)
    print(f"\n位置偏差：交换顺序后翻转 {bias['inconsistent']}/{bias['n']} 条（flip_rate = {bias['flip_rate']:.2f}），"
          f"其中两次都选第一个位置 {bias['prefers_first']} 条，两次都选第二个位置 {bias['prefers_second']} 条")

    print_matrix("只看 A 先 B 后", confusion_matrix(human, rows[0][1]))
    print_matrix("交换去偏", confusion_matrix(human, rows[2][1]))


if __name__ == "__main__":
    main()
