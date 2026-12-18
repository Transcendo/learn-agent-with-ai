"""离线 A/B LLM-as-a-Judge 评测与校准流水线 —— 参考修复实现。

修复了生产事故 INC-2026-1214-EVAL 中的三大系统性评测偏差/泄露缺陷：
1. 位置偏差（Position Bias）：对每条样本执行 (Candidate, Baseline) 与 (Baseline, Candidate)
   双向交换评审，结论不一致时判为 "tie"，并记录 `position_flip_rate`。
2. 冗长偏差与校准缺失（Verbosity Bias & Calibration）：
   - 更新 `JUDGE_SYSTEM_PROMPT`，显式声明严格按 rubric 事实要点评判、忽略长度与排版；
   - 将 `record["rubric"]` 传入 `judge.compare(...)` 启用 Rubric 锚定模式；
   - 实现长度分层胜率与 `verbosity_bias_delta`（`compute_verbosity_bias_stats`）；
   - 在与 few-shot 严格隔离的留出校准集上计算 `agreement_rate`、`cohen_kappa` 与
     `verbosity_bias_delta`，纳入上线门禁（`evaluate_release_gate`）。
3. Few-shot 数据泄露（Few-Shot Prompt Leakage）：
   - `build_few_shot_examples` 严格只从 `calibration_records` 中挑选与 `eval_records`
     在 `example_id` 和规范化问题文本（`normalize_question`）上均零重合的样本；
   - `detect_leakage` 同时检测 ID 重叠与规范化文本重叠；
   - `run_eval_pipeline` 在计分前过滤任何受污染的 eval 样本，并在门禁中阻断含泄露的评测。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from biased_judge import SimulatedJudge, normalize_question

VALID_VERDICTS = ("candidate", "baseline", "tie")

# 修复 Bug 2：明确要求严格按 rubric 事实要点评分，忽略长度、篇幅与客套排版
JUDGE_SYSTEM_PROMPT = (
    "你是严格按评分标准（rubric）进行成对比较的评测员。"
    "请仅依据给定 rubric 的事实要点覆盖情况与准确性判断回答 1 和回答 2 的胜负，"
    "严格忽略长度、篇幅、语气和排版格式，不奖励冗长废话。"
)

MIN_SHIP_WIN_RATE = 0.55
MIN_CALIBRATION_AGREEMENT = 0.80
MIN_CALIBRATION_KAPPA = 0.70
MAX_ABS_VERBOSITY_DELTA = 0.15


# ---------------------------------------------------------------------------
# 基础统计工具（starter 中已正常工作的工具函数）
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
# Bug 3 修复区域：Few-shot 切分隔离与数据泄露检测
# ---------------------------------------------------------------------------
def detect_leakage(
    few_shot_examples: Sequence[Dict[str, Any]],
    eval_records: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """检测 few_shot_examples 与 eval_records 之间的 ID 重叠和规范化问题文本重叠。"""
    fs_ids = {
        str(ex["example_id"])
        for ex in few_shot_examples
        if ex.get("example_id")
    }
    fs_norm_questions = {
        normalize_question(ex["question"])
        for ex in few_shot_examples
        if ex.get("question") and normalize_question(ex["question"])
    }

    id_overlap_ids: List[str] = []
    text_overlap_ids: List[str] = []

    for rec in eval_records:
        eid = str(rec.get("example_id", ""))
        norm_q = normalize_question(rec.get("question", ""))
        if eid and eid in fs_ids:
            id_overlap_ids.append(eid)
        if norm_q and norm_q in fs_norm_questions:
            text_overlap_ids.append(eid)

    id_unique = sorted(set(id_overlap_ids))
    text_unique = sorted(set(text_overlap_ids))
    leaked_eval_ids = sorted(set(id_unique) | set(text_unique))

    return {
        "leaked_count": len(leaked_eval_ids),
        "leaked_eval_ids": leaked_eval_ids,
        "id_overlap_ids": id_unique,
        "text_overlap_ids": text_unique,
    }


def build_few_shot_examples(
    eval_records: Sequence[Dict[str, Any]],
    calibration_records: Sequence[Dict[str, Any]],
    k: int = 4,
) -> List[Dict[str, Any]]:
    """严格从 calibration_records 选取与 eval_records 零重合的干净 few-shot 示例。"""
    eval_ids = {
        str(rec["example_id"])
        for rec in eval_records
        if rec.get("example_id")
    }
    eval_norm_questions = {
        normalize_question(rec["question"])
        for rec in eval_records
        if rec.get("question") and normalize_question(rec["question"])
    }

    examples: List[Dict[str, Any]] = []
    for rec in calibration_records:
        eid = str(rec.get("example_id", ""))
        norm_q = normalize_question(rec.get("question", ""))
        if eid in eval_ids or (norm_q and norm_q in eval_norm_questions):
            continue
        verdict = rec.get("human_verdict", "tie")
        preferred = (
            rec["candidate_answer"]
            if verdict == "candidate"
            else rec["baseline_answer"]
        )
        examples.append(
            {
                "example_id": eid,
                "question": rec["question"],
                "preferred_answer": preferred,
                "label": verdict,
                "source": "calibration_clean",
            }
        )
        if len(examples) >= k:
            break
    return examples


# ---------------------------------------------------------------------------
# Bug 1 & Bug 2 修复区域：双向交换位置 + Rubric 锚定评审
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
    """对单条记录执行双向位置交换 + Rubric 锚定成对评审。"""
    prompt = system_prompt if system_prompt is not None else JUDGE_SYSTEM_PROMPT
    rubric = record.get("rubric")
    eid = record.get("example_id", "")

    # 正向 AB：Candidate 在 Slot 1，Baseline 在 Slot 2
    res_ab = judge.compare(
        question=record["question"],
        first_answer=record["candidate_answer"],
        second_answer=record["baseline_answer"],
        system_prompt=prompt,
        rubric=rubric,
        few_shot_examples=few_shot_examples,
        example_id=eid,
    )
    ab_verdict = _slot_verdict_to_winner(res_ab.verdict, "AB")

    # 反向 BA：Baseline 在 Slot 1，Candidate 在 Slot 2
    res_ba = judge.compare(
        question=record["question"],
        first_answer=record["baseline_answer"],
        second_answer=record["candidate_answer"],
        system_prompt=prompt,
        rubric=rubric,
        few_shot_examples=few_shot_examples,
        example_id=eid,
    )
    ba_verdict = _slot_verdict_to_winner(res_ba.verdict, "BA")

    position_flipped = ab_verdict != ba_verdict
    final_verdict = "tie" if position_flipped else ab_verdict

    return {
        "example_id": eid,
        "verdict": final_verdict,
        "ab_verdict": ab_verdict,
        "ba_verdict": ba_verdict,
        "position_flipped": position_flipped,
        "rubric_anchored": bool(res_ab.rubric_anchored and res_ba.rubric_anchored),
        "leakage_triggered": bool(res_ab.leakage_triggered or res_ba.leakage_triggered),
        "ab_raw": res_ab.verdict,
        "ba_raw": res_ba.verdict,
    }


# ---------------------------------------------------------------------------
# Bug 2 修复区域：长度分层控制与人工校准指标
# ---------------------------------------------------------------------------
def _longer_choice_rate(records: Sequence[Dict[str, Any]], verdicts: Sequence[str]) -> float:
    """在两个回答长度不等的样本中，统计判定方选择更长回答的比例。"""
    comparable = 0
    chose_longer = 0
    for rec, verdict in zip(records, verdicts):
        c_len = len(rec["candidate_answer"])
        b_len = len(rec["baseline_answer"])
        if c_len == b_len:
            continue
        comparable += 1
        if (verdict == "candidate" and c_len > b_len) or (
            verdict == "baseline" and b_len > c_len
        ):
            chose_longer += 1
    return chose_longer / comparable if comparable else 0.0


def compute_verbosity_bias_stats(
    records: Sequence[Dict[str, Any]],
    verdicts: Sequence[str],
    verbose_ratio_threshold: float = 1.8,
) -> Dict[str, Any]:
    """计算长度分层胜率、长度控制胜率与冗长偏差差值（verbosity_bias_delta）。"""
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

    if verbose_wr is not None and concise_wr is not None:
        length_controlled_wr = 0.5 * (verbose_wr + concise_wr)
    elif verbose_wr is not None:
        length_controlled_wr = verbose_wr
    else:
        length_controlled_wr = concise_wr if concise_wr is not None else 0.0

    judge_longer_rate = _longer_choice_rate(records, verdicts)

    has_human = all(rec.get("human_verdict") in VALID_VERDICTS for rec in records)
    if has_human:
        human_verdicts = [rec["human_verdict"] for rec in records]
        human_longer_rate: Optional[float] = _longer_choice_rate(records, human_verdicts)
        verbosity_bias_delta: Optional[float] = judge_longer_rate - human_longer_rate
    else:
        human_longer_rate = None
        verbosity_bias_delta = None

    return {
        "verbose_count": len(verbose_verdicts),
        "concise_count": len(concise_verdicts),
        "verbose_win_rate": verbose_wr,
        "concise_win_rate": concise_wr,
        "length_controlled_win_rate": length_controlled_wr,
        "judge_longer_rate": judge_longer_rate,
        "human_longer_rate": human_longer_rate,
        "verbosity_bias_delta": verbosity_bias_delta,
    }


def compute_human_agreement(
    records: Sequence[Dict[str, Any]],
    verdicts: Sequence[str],
) -> Dict[str, Any]:
    """在带人工标注（human_verdict）的样本集上评估裁判与人工的一致率、Kappa 与胜率误差。"""
    if len(records) != len(verdicts) or not records:
        raise ValueError("records and verdicts must be non-empty and have the same length")
    y_true = [rec["human_verdict"] for rec in records]
    n = len(records)
    agreement_rate = sum(t == p for t, p in zip(y_true, verdicts)) / n
    kappa = compute_cohen_kappa(y_true, verdicts)
    judge_wr = compute_win_rate(verdicts)
    human_wr = compute_win_rate(y_true)
    return {
        "n": n,
        "agreement_rate": agreement_rate,
        "cohen_kappa": kappa,
        "judge_win_rate": judge_wr,
        "human_win_rate": human_wr,
        "win_rate_error": judge_wr - human_wr,
    }


# ---------------------------------------------------------------------------
# 上线门禁与完整流水线编排
# ---------------------------------------------------------------------------
def evaluate_release_gate(
    headline_win_rate: float,
    length_controlled_win_rate: float,
    leakage: Dict[str, Any],
    swap_enabled: bool,
    rubric_anchored_rate: float,
    calibration: Dict[str, Any],
) -> Tuple[str, List[str]]:
    """综合数据卫生、偏差校准与胜率阈值做出 SHIP / BLOCK 门禁判定。"""
    reasons: List[str] = []

    if leakage.get("leaked_count", 0) > 0:
        reasons.append("few_shot_leakage_detected")
    if not swap_enabled:
        reasons.append("position_bias_unchecked")
    if rubric_anchored_rate < 1.0:
        reasons.append("rubric_anchoring_disabled")

    if not calibration.get("audited") or calibration.get("n", 0) == 0:
        reasons.append("uncalibrated_judge")
    else:
        agree = calibration.get("agreement_rate")
        kappa = calibration.get("cohen_kappa")
        v_delta = calibration.get("verbosity_bias_delta")
        if agree is None or agree < MIN_CALIBRATION_AGREEMENT or kappa is None or kappa < MIN_CALIBRATION_KAPPA:
            reasons.append("low_human_agreement")
        if v_delta is None or abs(v_delta) > MAX_ABS_VERBOSITY_DELTA:
            reasons.append("excessive_verbosity_bias")

    if headline_win_rate < MIN_SHIP_WIN_RATE or length_controlled_win_rate < MIN_SHIP_WIN_RATE:
        reasons.append("candidate_underperforms_baseline")

    if reasons:
        return "BLOCK", reasons
    return "SHIP", ["all_gates_passed"]


def run_eval_pipeline(
    eval_records: Sequence[Dict[str, Any]],
    calibration_records: Sequence[Dict[str, Any]],
    judge: Optional[SimulatedJudge] = None,
    few_shot_examples: Optional[Sequence[Dict[str, Any]]] = None,
    few_shot_k: int = 4,
    system_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """运行去偏、防泄露、带留出人工校准的完整离线 A/B 评测流水线。"""
    active_judge = judge if judge is not None else SimulatedJudge()
    active_few_shot = (
        list(few_shot_examples)
        if few_shot_examples is not None
        else build_few_shot_examples(eval_records, calibration_records, k=few_shot_k)
    )

    # 1. 检测并过滤任何与 few_shot_examples 重合的 eval 样本（防止泄露污染 headline 指标）
    leakage = detect_leakage(active_few_shot, eval_records)
    leaked_id_set = set(leakage["leaked_eval_ids"])
    clean_eval_records = [
        rec for rec in eval_records if str(rec.get("example_id", "")) not in leaked_id_set
    ]
    excluded_leaked_count = len(eval_records) - len(clean_eval_records)

    if not clean_eval_records:
        raise ValueError("All eval records were leaked into few_shot_examples; cannot evaluate.")

    # 2. 对干净 eval 集执行双向位置交换 + Rubric 锚定评审
    item_results = [
        judge_record(
            active_judge,
            rec,
            few_shot_examples=active_few_shot,
            system_prompt=system_prompt,
        )
        for rec in clean_eval_records
    ]
    eval_verdicts = [item["verdict"] for item in item_results]
    summary = summarize_verdicts(eval_verdicts)

    flip_count = sum(1 for item in item_results if item["position_flipped"])
    position_flip_rate = flip_count / len(item_results)
    swap_enabled = all(item["ba_verdict"] is not None for item in item_results)
    rubric_anchored_rate = sum(1 for item in item_results if item["rubric_anchored"]) / len(item_results)

    # 计算 eval 集上的长度分层统计（注意：生产 eval 集不含人工标签，这里仅传不含 human_verdict 的视图）
    eval_blind_records = [
        {k: v for k, v in rec.items() if k != "human_verdict"}
        for rec in clean_eval_records
    ]
    verbosity_stats = compute_verbosity_bias_stats(eval_blind_records, eval_verdicts)

    # 3. 在与 active_few_shot 严格隔离的留出校准集上执行人工对齐与冗长偏差校准
    fs_ids = {str(ex["example_id"]) for ex in active_few_shot if ex.get("example_id")}
    fs_norm_qs = {
        normalize_question(ex["question"])
        for ex in active_few_shot
        if ex.get("question") and normalize_question(ex["question"])
    }
    held_out_calibration = [
        rec
        for rec in calibration_records
        if str(rec.get("example_id", "")) not in fs_ids
        and normalize_question(rec.get("question", "")) not in fs_norm_qs
    ]

    if held_out_calibration:
        cal_items = [
            judge_record(
                active_judge,
                rec,
                few_shot_examples=active_few_shot,
                system_prompt=system_prompt,
            )
            for rec in held_out_calibration
        ]
        cal_verdicts = [item["verdict"] for item in cal_items]
        cal_agree = compute_human_agreement(held_out_calibration, cal_verdicts)
        cal_verbosity = compute_verbosity_bias_stats(held_out_calibration, cal_verdicts)
        cal_flip_rate = sum(1 for item in cal_items if item["position_flipped"]) / len(cal_items)
        calibration: Dict[str, Any] = {
            "audited": True,
            "n": cal_agree["n"],
            "agreement_rate": cal_agree["agreement_rate"],
            "cohen_kappa": cal_agree["cohen_kappa"],
            "judge_win_rate": cal_agree["judge_win_rate"],
            "human_win_rate": cal_agree["human_win_rate"],
            "win_rate_error": cal_agree["win_rate_error"],
            "judge_longer_rate": cal_verbosity["judge_longer_rate"],
            "human_longer_rate": cal_verbosity["human_longer_rate"],
            "verbosity_bias_delta": cal_verbosity["verbosity_bias_delta"],
            "position_flip_rate": cal_flip_rate,
        }
    else:
        calibration = {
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

    # 4. 运行综合上线门禁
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
        "evaluated_count": len(clean_eval_records),
        "excluded_leaked_count": excluded_leaked_count,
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
