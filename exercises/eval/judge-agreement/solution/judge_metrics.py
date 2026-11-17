"""校准 LLM-as-a-judge：一致率、Cohen's kappa、位置偏差、去偏判定、混淆矩阵 —— 参考实现。

标签只有三种："A"、"B"、"tie"（见 LABELS）。数据格式见 dataset.py。
"""

from collections import Counter
from typing import Dict, List, Sequence

LABELS = ("A", "B", "tie")
VERDICTS = ("first", "second", "tie")
ORDERS = ("AB", "BA")


def to_label(verdict: str, order: str) -> str:
    """把裁判输出的“位置”换算成 A / B / tie。

    order == "AB"：A 在第一个位置，所以 first → "A"，second → "B"
    order == "BA"：B 在第一个位置，所以 first → "B"，second → "A"
    verdict == "tie"：不论顺序都是 "tie"
    verdict 不在 VERDICTS 中、或 order 不在 ORDERS 中：raise ValueError
    """
    if verdict not in VERDICTS or order not in ORDERS:
        raise ValueError(f"bad verdict/order: {verdict!r}, {order!r}")
    if verdict == "tie":
        return "tie"
    first, second = ("A", "B") if order == "AB" else ("B", "A")
    return first if verdict == "first" else second


def debiased_verdict(judge_ab: str, judge_ba: str) -> str:
    """结合两种顺序的判定：两次换算后的标签一致就采用它，不一致就记为 "tie"。"""
    a, b = to_label(judge_ab, "AB"), to_label(judge_ba, "BA")
    return a if a == b else "tie"


def judge_labels(records: Sequence[Dict], mode: str) -> List[str]:
    """从数据集中取出裁判的标签列表。

    mode == "ab"：只用 A 先 B 后那一次 → to_label(r["judge_ab"], "AB")
    mode == "ba"：只用交换后那一次 → to_label(r["judge_ba"], "BA")
    mode == "debiased"：debiased_verdict(r["judge_ab"], r["judge_ba"])
    其他 mode：raise ValueError
    """
    if mode == "ab":
        return [to_label(r["judge_ab"], "AB") for r in records]
    if mode == "ba":
        return [to_label(r["judge_ba"], "BA") for r in records]
    if mode == "debiased":
        return [debiased_verdict(r["judge_ab"], r["judge_ba"]) for r in records]
    raise ValueError(f"unknown mode: {mode!r}")


def _check(y_true: Sequence[str], y_pred: Sequence[str]) -> None:
    """长度不同或为空时 raise ValueError。（已提供）"""
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must have the same length")
    if not y_true:
        raise ValueError("empty input")


def agreement_rate(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    """原始一致率：相同位置标签相等的比例。长度不同或为空：raise ValueError。"""
    _check(y_true, y_pred)
    return sum(t == p for t, p in zip(y_true, y_pred)) / len(y_true)


def confusion_matrix(y_true: Sequence[str], y_pred: Sequence[str],
                     labels: Sequence[str] = LABELS) -> Dict[str, Dict[str, int]]:
    """混淆矩阵：matrix[人工标签][裁判标签] = 条数。

    所有 labels × labels 的格子都要有，没出现的填 0。
    出现 labels 之外的标签、长度不同或为空：raise ValueError。
    """
    _check(y_true, y_pred)
    matrix = {t: {p: 0 for p in labels} for t in labels}
    for t, p in zip(y_true, y_pred):
        if t not in matrix or p not in matrix:
            raise ValueError(f"unknown label: {t!r} or {p!r}")
        matrix[t][p] += 1
    return matrix


def cohen_kappa(y_true: Sequence[str], y_pred: Sequence[str], labels: Sequence[str] = LABELS) -> float:
    """Cohen's kappa = (p_o − p_e) / (1 − p_e)

    p_o：观察到的一致率（= agreement_rate）
    p_e：随机一致率 = Σ_k  P(人工 = k) × P(裁判 = k)，两个比例都按各自的标签分布计算
    p_e == 1 时（双方都只用同一个标签，此时 p_o 也必然为 1）：返回 1.0，避免除以 0
    标签检查同 confusion_matrix。
    """
    matrix = confusion_matrix(y_true, y_pred, labels)
    n = len(y_true)
    p_o = sum(matrix[k][k] for k in labels) / n
    true_counts = Counter(y_true)
    pred_counts = Counter(y_pred)
    p_e = sum(true_counts[k] * pred_counts[k] for k in labels) / (n * n)
    if p_e == 1:
        return 1.0
    return (p_o - p_e) / (1 - p_e)


def position_bias(records: Sequence[Dict]) -> Dict[str, float]:
    """测量位置偏差。返回：

        n               记录数
        consistent      两种顺序换算后标签相同的条数
        inconsistent    不同的条数（= 交换位置后结论翻转）
        flip_rate       inconsistent / n
        prefers_first   两次都输出 "first" 的条数（不管内容，总选第一个位置）
        prefers_second  两次都输出 "second" 的条数
    记录为空：raise ValueError
    """
    if not records:
        raise ValueError("empty input")
    n = len(records)
    consistent = sum(to_label(r["judge_ab"], "AB") == to_label(r["judge_ba"], "BA") for r in records)
    pairs = Counter((r["judge_ab"], r["judge_ba"]) for r in records)
    return {
        "n": n,
        "consistent": consistent,
        "inconsistent": n - consistent,
        "flip_rate": (n - consistent) / n,
        "prefers_first": pairs[("first", "first")],
        "prefers_second": pairs[("second", "second")],
    }
