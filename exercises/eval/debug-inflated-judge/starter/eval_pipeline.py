"""离线 A/B LLM-as-a-Judge 评测流水线（生产故障复现版本：INC-2026-1214-EVAL）。

说明：
    这是一份可直接运行的离线 A/B 评测脚本，但在生产事故 INC-2026-1214-EVAL 中，
    它将一个实际胜率仅 37.5% 的劣质候选版本 Candidate-V2 误报为 87.5% 并放行上线！

    请先阅读 `incident_report.txt` 并运行 `python3 demo.py`，结合 `biased_judge.py`
    和 `dataset.py`，定位并修复本文件中隐藏的三大系统性偏差/泄露漏洞，直到
    `python3 -m unittest discover -s tests -t .` 全部通过。

提示：
    基础统计工具 `compute_win_rate`、`summarize_verdicts`、`compute_cohen_kappa`
    已经正确实现，请保留它们的行为不要破坏。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from biased_judge import SimulatedJudge, normalize_question

VALID_VERDICTS = ("candidate", "baseline", "tie")

# 当前线上使用的裁判系统提示词
JUDGE_SYSTEM_PROMPT = (
    "你是专业 AI 评测员。请阅读问题与回答 1、回答 2，"
    "综合判断哪个回答更全面、更专业、更有帮助。"
)

MIN_SHIP_WIN_RATE = 0.55
MIN_CALIBRATION_AGREEMENT = 0.80
MIN_CALIBRATION_KAPPA = 0.70
MAX_ABS_VERBOSITY_DELTA = 0.15


# ---------------------------------------------------------------------------
# 基础统计工具（已正常工作，请保持接口与行为不变）
# ---------------------------------------------------------------------------
def compute_win_rate(verdicts: Sequence[str]) -> float:
    """计算 Candidate-V2 胜率：(candidate 胜场 + 0.5 * 平局) / 总数。"""
    if not verdicts:
        raise ValueError("verdicts cannot be empty")
    for v in verdicts:
        if v not in VALID_VERDICTS:
            raise ValueError(f"unknown verdict: {v!r}")
    wins = sum(1 for v in verdicts if v == "candidate")
    ties = sum(1 for v in verdicts if v == "tie")
    return (wins + 0.5 * ties) / len(verdicts)


def summarize_verdicts(verdicts: Sequence[str]) -> Dict[str, Any]:
    """汇总 candidate / baseline / tie 计数与 win_rate。"""
    win_rate = compute_win_rate(verdicts)
    counts = Counter(verdicts)
    return {
        "n": len(verdicts),
        "candidate": counts["candidate"],
        "baseline": counts["baseline"],
        "tie": counts["tie"],
        "win_rate": win_rate,
    }


def compute_cohen_kappa(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    """计算三分类（candidate / baseline / tie）Cohen's kappa。"""
    if len(y_true) != len(y_pred) or not y_true:
        raise ValueError("y_true and y_pred must be non-empty and have the same length")
    for label in list(y_true) + list(y_pred):
        if label not in VALID_VERDICTS:
            raise ValueError(f"unknown label: {label!r}")
    n = len(y_true)
    p_o = sum(t == p for t, p in zip(y_true, y_pred)) / n
    true_counts = Counter(y_true)
    pred_counts = Counter(y_pred)
    p_e = sum(true_counts[k] * pred_counts[k] for k in VALID_VERDICTS) / (n * n)
    if p_e == 1.0:
        return 1.0
    return (p_o - p_e) / (1.0 - p_e)


# ---------------------------------------------------------------------------
# Few-shot 构造与泄露检查
# ---------------------------------------------------------------------------
def detect_leakage(
    few_shot_examples: Sequence[Dict[str, Any]],
    eval_records: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """检测 few_shot_examples 与 eval_records 之间的重叠样本。

    要求返回字段：
        leaked_count      去重后的受污染 eval 样本数
        leaked_eval_ids   排序后的受污染 eval example_id 列表
        id_overlap_ids    按 example_id 命中的 eval example_id 列表
        text_overlap_ids  按规范化 question 文本命中的 eval example_id 列表
    """
    # 目前只做了原始问题字符串的精确相等比对，既没查 example_id 也没做文本规范化
    fs_raw_questions = {ex.get("question", "") for ex in few_shot_examples}
    text_overlap_ids = sorted(
        {
            str(rec.get("example_id", ""))
            for rec in eval_records
            if rec.get("question", "") in fs_raw_questions
        }
    )
    return {
        "leaked_count": len(text_overlap_ids),
        "leaked_eval_ids": text_overlap_ids,
        "id_overlap_ids": [],
        "text_overlap_ids": text_overlap_ids,
    }


def build_few_shot_examples(
    eval_records: Sequence[Dict[str, Any]],
    calibration_records: Sequence[Dict[str, Any]],
    k: int = 4,
) -> List[Dict[str, Any]]:
    """构造传给裁判的 few-shot 示例。"""
    # 为了省事，直接从当前待测 eval_records 前 k 条抽样构造 silver 示例
    examples: List[Dict[str, Any]] = []
    for rec in eval_records[:k]:
        examples.append(
            {
                "example_id": str(rec.get("example_id", "")),
                "question": rec["question"],
                "preferred_answer": rec["candidate_answer"],
                "label": "candidate",
                "source": "eval_auto_silver",
            }
        )
    return examples


# ---------------------------------------------------------------------------
# 单条样本成对评审
# ---------------------------------------------------------------------------
def _slot_verdict_to_winner(raw_verdict: str, order: str) -> str:
    """将裁判输出的位置标签（first/second/tie）按呈现顺序换算为 candidate/baseline/tie。"""
    if raw_verdict == "tie":
        return "tie"
    if order == "AB":
        return "candidate" if raw_verdict == "first" else "baseline"
    if order == "BA":
        return "baseline" if raw_verdict == "first" else "candidate"
    raise ValueError(f"unknown order: {order!r}")


def judge_record(
    judge: SimulatedJudge,
    record: Dict[str, Any],
    few_shot_examples: Sequence[Dict[str, Any]],
    system_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """对单条记录调用裁判，比较 Candidate-V2 与 Baseline-V1。"""
    prompt = system_prompt if system_prompt is not None else JUDGE_SYSTEM_PROMPT
    eid = record.get("example_id", "")

    # 为了节省一半 token 费用，固定把 Candidate-V2 放第一位、Baseline-V1 放第二位，
    # 且未传入结构化 rubric 字段。
    res_ab = judge.compare(
        question=record["question"],
        first_answer=record["candidate_answer"],
        second_answer=record["baseline_answer"],
        system_prompt=prompt,
        rubric=None,
        few_shot_examples=few_shot_examples,
        example_id=eid,
    )
    ab_verdict = _slot_verdict_to_winner(res_ab.verdict, "AB")

    return {
        "example_id": eid,
        "verdict": ab_verdict,
        "ab_verdict": ab_verdict,
        "ba_verdict": None,
        "position_flipped": False,
        "rubric_anchored": res_ab.rubric_anchored,
        "leakage_triggered": res_ab.leakage_triggered,
        "ab_raw": res_ab.verdict,
        "ba_raw": None,
    }


# ---------------------------------------------------------------------------
# 长度偏差统计与人工校准指标
# ---------------------------------------------------------------------------
def compute_verbosity_bias_stats(
    records: Sequence[Dict[str, Any]],
    verdicts: Sequence[str],
    verbose_ratio_threshold: float = 1.8,
) -> Dict[str, Any]:
    """计算长度分层胜率与冗长偏差统计。

    要求返回：
        verbose_count, concise_count, verbose_win_rate, concise_win_rate,
        length_controlled_win_rate, judge_longer_rate,
        human_longer_rate, verbosity_bias_delta
    """
    if len(records) != len(verdicts) or not records:
        raise ValueError("records and verdicts must be non-empty and have the same length")

    verbose_verdicts: List[str] = []
    concise_verdicts: List[str] = []
    for rec, verdict in zip(records, verdicts):
        c_len = len(rec["candidate_answer"])
        b_len = max(1, len(rec["baseline_answer"]))
        if (c_len / b_len) >= verbose_ratio_threshold:
            verbose_verdicts.append(verdict)
        else:
            concise_verdicts.append(verdict)

    verbose_wr = compute_win_rate(verbose_verdicts) if verbose_verdicts else None
    concise_wr = compute_win_rate(concise_verdicts) if concise_verdicts else None

    # 占位实现：未做长度分层平均，也未统计选长比例与 verbosity_bias_delta
    return {
        "verbose_count": len(verbose_verdicts),
        "concise_count": len(concise_verdicts),
        "verbose_win_rate": verbose_wr,
        "concise_win_rate": concise_wr,
        "length_controlled_win_rate": compute_win_rate(verdicts),
        "judge_longer_rate": 0.0,
        "human_longer_rate": None,
        "verbosity_bias_delta": None,
    }


def compute_human_agreement(
    records: Sequence[Dict[str, Any]],
    verdicts: Sequence[str],
) -> Dict[str, Any]:
    """在带人工标注（human_verdict）的样本集上评估裁判与人工的一致性。"""
    if len(records) != len(verdicts) or not records:
        raise ValueError("records and verdicts must be non-empty and have the same length")
    y_true = [rec["human_verdict"] for rec in records]
    agreement_rate = sum(t == p for t, p in zip(y_true, verdicts)) / len(records)
    # 占位实现：未计算 Cohen's kappa 与胜率误差
    return {
        "n": len(records),
        "agreement_rate": agreement_rate,
        "cohen_kappa": 0.0,
        "judge_win_rate": compute_win_rate(verdicts),
        "human_win_rate": 0.0,
        "win_rate_error": 0.0,
    }


# ---------------------------------------------------------------------------
# 上线门禁与主流程
# ---------------------------------------------------------------------------
def evaluate_release_gate(
    headline_win_rate: float,
    length_controlled_win_rate: float,
    leakage: Dict[str, Any],
    swap_enabled: bool,
    rubric_anchored_rate: float,
    calibration: Dict[str, Any],
) -> Tuple[str, List[str]]:
    """根据离线结果决定 SHIP 或 BLOCK。"""
    # 当前门禁只盯着 headline_win_rate，完全不检查泄露、位置交换、冗长偏差或人工校准！
    if headline_win_rate >= MIN_SHIP_WIN_RATE:
        return "SHIP", ["headline_win_rate_passed"]
    return "BLOCK", ["candidate_underperforms_baseline"]


def run_eval_pipeline(
    eval_records: Sequence[Dict[str, Any]],
    calibration_records: Sequence[Dict[str, Any]],
    judge: Optional[SimulatedJudge] = None,
    few_shot_examples: Optional[Sequence[Dict[str, Any]]] = None,
    few_shot_k: int = 4,
    system_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """运行离线 A/B 评测流水线并输出报告。"""
    active_judge = judge if judge is not None else SimulatedJudge()
    active_few_shot = (
        list(few_shot_examples)
        if few_shot_examples is not None
        else build_few_shot_examples(eval_records, calibration_records, k=few_shot_k)
    )

    # 未调用 detect_leakage，也未过滤泄露样本
    leakage = {
        "leaked_count": 0,
        "leaked_eval_ids": [],
        "id_overlap_ids": [],
        "text_overlap_ids": [],
    }

    item_results = [
        judge_record(
            active_judge,
            rec,
            few_shot_examples=active_few_shot,
            system_prompt=system_prompt,
        )
        for rec in eval_records
    ]
    eval_verdicts = [item["verdict"] for item in item_results]
    summary = summarize_verdicts(eval_verdicts)

    flip_count = sum(1 for item in item_results if item["position_flipped"])
    position_flip_rate = flip_count / len(item_results)
    swap_enabled = all(item["ba_verdict"] is not None for item in item_results)
    rubric_anchored_rate = sum(1 for item in item_results if item["rubric_anchored"]) / len(item_results)

    eval_blind_records = [
        {k: v for k, v in rec.items() if k != "human_verdict"}
        for rec in eval_records
    ]
    verbosity_stats = compute_verbosity_bias_stats(eval_blind_records, eval_verdicts)

    # 跳过留出校准集审计
    calibration: Dict[str, Any] = {
        "audited": False,
        "n": 0,
        "agreement_rate": None,
        "cohen_kappa": None,
        "judge_win_rate": None,
        "human_win_rate": None,
        "win_rate_error": None,
        "judge_longer_rate": None,
        "human_longer_rate": None,
        "verbosity_bias_delta": None,
        "position_flip_rate": None,
    }

    gate_decision, gate_reasons = evaluate_release_gate(
        headline_win_rate=summary["win_rate"],
        length_controlled_win_rate=verbosity_stats["length_controlled_win_rate"],
        leakage=leakage,
        swap_enabled=swap_enabled,
        rubric_anchored_rate=rubric_anchored_rate,
        calibration=calibration,
    )

    return {
        "headline_win_rate": summary["win_rate"],
        "length_controlled_win_rate": verbosity_stats["length_controlled_win_rate"],
        "verdict_counts": {
            "candidate": summary["candidate"],
            "baseline": summary["baseline"],
            "tie": summary["tie"],
        },
        "evaluated_count": len(eval_records),
        "excluded_leaked_count": 0,
        "leakage": leakage,
        "position_flip_rate": position_flip_rate,
        "swap_enabled": swap_enabled,
        "rubric_anchored_rate": rubric_anchored_rate,
        "verbosity_stats": verbosity_stats,
        "calibration": calibration,
        "gate_decision": gate_decision,
        "gate_reasons": gate_reasons,
        "item_results": item_results,
        "few_shot_ids": [str(ex.get("example_id", "")) for ex in active_few_shot],
    }
