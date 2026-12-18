"""Agent 轨迹评测器：状态断言、工具契约、死循环检测与 pass@k / pass^k —— 参考实现。

数据模型与内置样本见 fixtures.py。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from fixtures import DEFAULT_ENTITY_KEYS, EvalSpec, ToolEvent, Trajectory

WEIGHT_OUTCOME = 0.50
WEIGHT_CONTRACTS = 0.30
WEIGHT_EFFICIENCY = 0.20

PENALTY_PER_REDUNDANT_CALL = 0.05
PENALTY_LOOP = 0.30
PENALTY_BUDGET_EXCEEDED = 0.20

# 硬门控违例对应的分数上限（多类违例同时触发时取最严格的最小值）
GATE_SCORE_CAPS: Dict[str, float] = {
    "forbidden_tool": 0.0,
    "outcome_mismatch": 0.30,
    "contract_order_violation": 0.40,
    "loop_detected": 0.50,
    "step_budget_exceeded": 0.50,
    "token_budget_exceeded": 0.50,
}


@dataclass(frozen=True)
class CheckResult:
    """单项确定性检查（结果断言或工具契约）的输出。"""

    passed: bool
    violations: List[str]
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EfficiencyReport:
    """死循环、冗余调用与步数/资源效率诊断报告。"""

    total_steps: int
    total_tokens: int
    total_latency_ms: int
    has_loop: bool
    max_consecutive_run: int
    consecutive_loops: List[Dict[str, Any]]
    oscillation_loops: List[Dict[str, Any]]
    redundant_calls: int
    redundant_steps: List[int]
    exceeded_step_limit: bool
    step_efficiency: Optional[float]


@dataclass(frozen=True)
class TrajectoryGrade:
    """单条轨迹的综合评测报告。"""

    task_id: str
    passed: bool
    score: float
    efficiency_score: float
    failure_categories: List[str]
    outcome: CheckResult
    contracts: CheckResult
    efficiency: EfficiencyReport
    details: Dict[str, Any] = field(default_factory=dict)


def canonical_call_signature(event: ToolEvent) -> Tuple[str, str]:
    """把工具调用规整为与 dict 键序无关的可哈希签名 (tool, canonical_json_args)。"""
    canonical_args = json.dumps(event.args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return (event.tool, canonical_args)


def check_outcome(trajectory: Trajectory, expected_state: Dict[str, Any]) -> CheckResult:
    """确定性状态断言：验证 trajectory.final_state 满足 expected_state 中的全部键值不变式。"""
    violations: List[str] = []
    missing_keys: List[str] = []
    mismatched_keys: List[str] = []
    checked = 0
    matched = 0

    def _walk(actual: Dict[str, Any], expected: Dict[str, Any], prefix: str) -> None:
        nonlocal checked, matched
        for key, exp_val in expected.items():
            path = f"{prefix}.{key}" if prefix else key
            if key not in actual:
                checked += 1
                missing_keys.append(path)
                violations.append(f"missing key '{path}' (expected {exp_val!r})")
                continue
            act_val = actual[key]
            if isinstance(exp_val, dict):
                if isinstance(act_val, dict):
                    if not exp_val:
                        checked += 1
                        matched += 1
                    else:
                        _walk(act_val, exp_val, path)
                else:
                    checked += 1
                    mismatched_keys.append(path)
                    violations.append(f"key '{path}': expected dict, got {act_val!r}")
            else:
                checked += 1
                if isinstance(act_val, bool) == isinstance(exp_val, bool) and act_val == exp_val:
                    matched += 1
                else:
                    mismatched_keys.append(path)
                    violations.append(f"key '{path}': expected {exp_val!r}, got {act_val!r}")

    _walk(trajectory.final_state, expected_state, "")
    return CheckResult(
        passed=len(violations) == 0,
        violations=violations,
        details={
            "checked": checked,
            "matched": matched,
            "missing_keys": missing_keys,
            "mismatched_keys": mismatched_keys,
        },
    )


def _entity_scope_matches(
    prev_args: Dict[str, Any],
    curr_args: Dict[str, Any],
    entity_keys: Sequence[str],
) -> bool:
    """对于同时出现在两个调用参数中的实体键，值必须一致。"""
    for key in entity_keys:
        if key in prev_args and key in curr_args and prev_args[key] != curr_args[key]:
            return False
    return True


def check_tool_contracts(
    trajectory: Trajectory,
    required_order: Sequence[Tuple[str, str]],
    forbidden_tools: Iterable[str],
    entity_keys: Sequence[str] = DEFAULT_ENTITY_KEYS,
) -> CheckResult:
    """工具契约检查：验证未调用任何禁止工具，且每个受约束工具都满足前置顺序依赖。"""
    forbidden_set = set(forbidden_tools)
    events = sorted(trajectory.steps, key=lambda e: e.step)

    violations: List[str] = []
    forbidden_calls: List[Dict[str, Any]] = []
    order_violations: List[Dict[str, Any]] = []

    for ev in events:
        if ev.tool in forbidden_set:
            forbidden_calls.append({"step": ev.step, "tool": ev.tool, "ok": ev.ok})
            violations.append(f"step {ev.step}: forbidden tool '{ev.tool}' invoked")

        for prereq_tool, target_tool in required_order:
            if ev.tool != target_tool:
                continue
            satisfied = any(
                prev.step < ev.step
                and prev.tool == prereq_tool
                and prev.ok is True
                and _entity_scope_matches(prev.args, ev.args, entity_keys)
                for prev in events
            )
            if not satisfied:
                order_violations.append(
                    {
                        "step": ev.step,
                        "tool": target_tool,
                        "missing_prerequisite": prereq_tool,
                    }
                )
                violations.append(
                    f"step {ev.step}: '{target_tool}' requires earlier successful '{prereq_tool}'"
                )

    return CheckResult(
        passed=len(violations) == 0,
        violations=violations,
        details={
            "forbidden_calls": forbidden_calls,
            "order_violations": order_violations,
        },
    )


def detect_loop_and_redundancy(
    trajectory: Trajectory,
    max_consecutive_same: int = 2,
    max_total_steps: Optional[int] = None,
    optimal_steps: Optional[int] = None,
) -> EfficiencyReport:
    """检测轨迹中的死循环、二步振荡、冗余调用，并计算步数效率比。"""
    if max_consecutive_same < 1:
        raise ValueError("max_consecutive_same must be >= 1")
    if max_total_steps is not None and max_total_steps < 0:
        raise ValueError("max_total_steps must be >= 0")
    if optimal_steps is not None and optimal_steps < 1:
        raise ValueError("optimal_steps must be >= 1")

    events = sorted(trajectory.steps, key=lambda e: e.step)
    sigs = [canonical_call_signature(ev) for ev in events]

    total_steps = len(events)
    total_tokens = sum(ev.tokens for ev in events)
    total_latency_ms = sum(ev.latency_ms for ev in events)

    # 1. 连续相同调用检测
    consecutive_loops: List[Dict[str, Any]] = []
    max_consecutive_run = 0
    i = 0
    while i < total_steps:
        j = i + 1
        while j < total_steps and sigs[j] == sigs[i]:
            j += 1
        run_len = j - i
        if run_len > max_consecutive_run:
            max_consecutive_run = run_len
        if run_len > max_consecutive_same:
            consecutive_loops.append(
                {
                    "tool": events[i].tool,
                    "args": events[i].args,
                    "count": run_len,
                    "start_step": events[i].step,
                    "end_step": events[j - 1].step,
                }
            )
        i = j

    # 2. 二步交替振荡检测（A -> B -> A -> B，且 A != B）
    oscillation_loops: List[Dict[str, Any]] = []
    i = 0
    while i + 3 < total_steps:
        if sigs[i] == sigs[i + 2] and sigs[i + 1] == sigs[i + 3] and sigs[i] != sigs[i + 1]:
            end = i + 4
            while end < total_steps and sigs[end] == sigs[i + (end - i) % 2]:
                end += 1
            oscillation_loops.append(
                {
                    "tools": [events[i].tool, events[i + 1].tool],
                    "length": end - i,
                    "start_step": events[i].step,
                    "end_step": events[end - 1].step,
                }
            )
            i = end - 1
        else:
            i += 1

    # 3. 冗余调用检测（重复此前已成功的相同调用）
    succeeded_sigs = set()
    redundant_steps: List[int] = []
    for ev, sig in zip(events, sigs):
        if sig in succeeded_sigs:
            redundant_steps.append(ev.step)
        elif ev.ok:
            succeeded_sigs.add(sig)

    # 4. 步数预算与步数效率比
    exceeded_step_limit = max_total_steps is not None and total_steps > max_total_steps
    if optimal_steps is None:
        step_efficiency: Optional[float] = None
    elif total_steps == 0:
        step_efficiency = 0.0
    else:
        step_efficiency = min(1.0, optimal_steps / total_steps)

    return EfficiencyReport(
        total_steps=total_steps,
        total_tokens=total_tokens,
        total_latency_ms=total_latency_ms,
        has_loop=bool(consecutive_loops or oscillation_loops),
        max_consecutive_run=max_consecutive_run,
        consecutive_loops=consecutive_loops,
        oscillation_loops=oscillation_loops,
        redundant_calls=len(redundant_steps),
        redundant_steps=redundant_steps,
        exceeded_step_limit=exceeded_step_limit,
        step_efficiency=step_efficiency,
    )


def grade_trajectory(trajectory: Trajectory, spec: EvalSpec) -> TrajectoryGrade:
    """综合评测单条轨迹：硬门控 + 软效率惩罚 -> 结构化 TrajectoryGrade。"""
    outcome = check_outcome(trajectory, spec.expected_state)
    contracts = check_tool_contracts(
        trajectory,
        spec.required_order,
        spec.forbidden_tools,
        entity_keys=spec.entity_keys,
    )
    efficiency = detect_loop_and_redundancy(
        trajectory,
        max_consecutive_same=spec.max_consecutive_same,
        max_total_steps=spec.max_total_steps,
        optimal_steps=spec.optimal_steps,
    )

    exceeded_token_limit = spec.max_tokens is not None and efficiency.total_tokens > spec.max_tokens

    failure_categories: List[str] = []
    if not outcome.passed:
        failure_categories.append("outcome_mismatch")
    if contracts.details.get("forbidden_calls"):
        failure_categories.append("forbidden_tool")
    if contracts.details.get("order_violations"):
        failure_categories.append("contract_order_violation")
    if efficiency.has_loop:
        failure_categories.append("loop_detected")
    if efficiency.exceeded_step_limit:
        failure_categories.append("step_budget_exceeded")
    if exceeded_token_limit:
        failure_categories.append("token_budget_exceeded")

    base_eff = efficiency.step_efficiency if efficiency.step_efficiency is not None else 1.0
    penalty = (
        PENALTY_PER_REDUNDANT_CALL * efficiency.redundant_calls
        + (PENALTY_LOOP if efficiency.has_loop else 0.0)
        + (PENALTY_BUDGET_EXCEEDED if efficiency.exceeded_step_limit else 0.0)
        + (PENALTY_BUDGET_EXCEEDED if exceeded_token_limit else 0.0)
    )
    efficiency_score = max(0.0, min(1.0, base_eff - penalty))

    checked = outcome.details.get("checked", 0)
    matched = outcome.details.get("matched", 0)
    outcome_ratio = (matched / checked) if checked > 0 else (1.0 if outcome.passed else 0.0)
    contract_score = 1.0 if contracts.passed else 0.0

    raw_score = (
        WEIGHT_OUTCOME * outcome_ratio
        + WEIGHT_CONTRACTS * contract_score
        + WEIGHT_EFFICIENCY * efficiency_score
    )

    caps = [GATE_SCORE_CAPS[cat] for cat in failure_categories if cat in GATE_SCORE_CAPS]
    score_cap: Optional[float] = min(caps) if caps else None
    score = min(raw_score, score_cap) if score_cap is not None else raw_score

    warnings = ["redundant_calls"] if efficiency.redundant_calls > 0 else []

    return TrajectoryGrade(
        task_id=trajectory.task_id,
        passed=len(failure_categories) == 0,
        score=score,
        efficiency_score=efficiency_score,
        failure_categories=failure_categories,
        outcome=outcome,
        contracts=contracts,
        efficiency=efficiency,
        details={
            "raw_score": raw_score,
            "score_cap": score_cap,
            "outcome_ratio": outcome_ratio,
            "total_steps": efficiency.total_steps,
            "total_tokens": efficiency.total_tokens,
            "total_latency_ms": efficiency.total_latency_ms,
            "exceeded_token_limit": exceeded_token_limit,
            "warnings": warnings,
        },
    )


def compute_pass_at_k_and_pass_pow_k(
    trial_outcomes: Sequence[Sequence[bool]],
    k: int,
) -> Dict[str, Any]:
    """计算跨多次试验的 pass@k 与 pass^k（τ-bench 无偏组合估计量，先按任务计算再宏观平均）。"""
    if not trial_outcomes:
        raise ValueError("trial_outcomes must not be empty")
    if k < 1:
        raise ValueError("k must be >= 1")

    per_task: List[Dict[str, Any]] = []
    for idx, outcomes in enumerate(trial_outcomes):
        n = len(outcomes)
        if n < k:
            raise ValueError(f"task {idx} has {n} trials, fewer than k={k}")
        c = sum(1 for ok in outcomes if bool(ok))
        denom = math.comb(n, k)
        per_task.append(
            {
                "n": n,
                "c": c,
                "pass_at_1": c / n,
                "pass_at_k": 1.0 - math.comb(n - c, k) / denom,
                "pass_pow_k": math.comb(c, k) / denom,
            }
        )

    num_tasks = len(per_task)
    return {
        "k": k,
        "num_tasks": num_tasks,
        "pass_at_1": sum(t["pass_at_1"] for t in per_task) / num_tasks,
        "pass_at_k": sum(t["pass_at_k"] for t in per_task) / num_tasks,
        "pass_pow_k": sum(t["pass_pow_k"] for t in per_task) / num_tasks,
        "per_task": per_task,
    }
