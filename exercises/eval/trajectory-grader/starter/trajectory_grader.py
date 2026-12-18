"""Agent 轨迹评测器：状态断言、工具契约、死循环检测与 pass@k / pass^k —— 你要完成的文件（搜索 TODO，共 5 处）。

数据模型与内置样本见 fixtures.py。
本文件已提供：
- 结果数据结构：CheckResult、EfficiencyReport、TrajectoryGrade
- 评分权重与硬门控上限常量：WEIGHT_*、PENALTY_*、GATE_SCORE_CAPS
- 辅助函数：canonical_call_signature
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
    """把工具调用规整为与 dict 键序无关的可哈希签名 (tool, canonical_json_args)。（已提供）"""
    canonical_args = json.dumps(event.args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return (event.tool, canonical_args)


def check_outcome(trajectory: Trajectory, expected_state: Dict[str, Any]) -> CheckResult:
    """确定性状态断言：验证 trajectory.final_state 满足 expected_state 中的全部键值不变式。

    规则：
    1. 支持扁平与嵌套 dict 的子集匹配：final_state 允许包含 expected_state 未声明的额外字段。
    2. 对 expected_state 的每个键递归检查（嵌套路径用 '.' 连接，如 "order.refund_amount"）：
       - 键不存在：记录到 missing_keys，追加一条违例说明，checked += 1。
       - 期望值是 dict：
         - 若实际值也是 dict：
           - 期望 dict 为空：checked += 1, matched += 1；
           - 否则递归检查其子键。
         - 若实际值不是 dict：记录到 mismatched_keys，追加违例说明，checked += 1。
       - 期望值是非 dict：checked += 1；仅当 isinstance(actual, bool) == isinstance(expected, bool)
         且 actual == expected 时计为匹配（matched += 1），防止 Python 中 True == 1 误判；
         否则记录到 mismatched_keys 并追加违例说明。
    3. 返回 CheckResult：
       - passed: len(violations) == 0
       - violations: 所有违例说明列表
       - details: {"checked": int, "matched": int, "missing_keys": list[str], "mismatched_keys": list[str]}
    """
    # TODO
    raise NotImplementedError("TODO: 实现 check_outcome")


def check_tool_contracts(
    trajectory: Trajectory,
    required_order: Sequence[Tuple[str, str]],
    forbidden_tools: Iterable[str],
    entity_keys: Sequence[str] = DEFAULT_ENTITY_KEYS,
) -> CheckResult:
    """工具契约检查：验证未调用任何禁止工具，且每个受约束工具都满足前置顺序依赖。

    规则（按 ToolEvent.step 升序检查轨迹）：
    1. 禁止工具检查：
       - 若某步调用的工具名在 forbidden_tools 中，无论该次调用 ok 为 True 还是 False，都记为违例：
         - forbidden_calls 追加 {"step": ev.step, "tool": ev.tool, "ok": ev.ok}
         - violations 追加说明字符串（包含步号和工具名）
    2. 前置顺序依赖检查：对每条 (prereq_tool, target_tool) in required_order：
       - 每当轨迹中出现一次 ev.tool == target_tool 的调用（无论 ev.ok 是 True 还是 False），
         必须存在至少一条更早的步骤 prev 满足以下全部条件：
         a) prev.step < ev.step（严格更早的步号；同一并行 step 中的调用不算已前置完成）
         b) prev.tool == prereq_tool
         c) prev.ok is True（失败的前置调用不能满足契约！）
         d) 实体作用域一致：对于 entity_keys 中**同时出现在** prev.args 和 ev.args 的每一个键 k，
            必须满足 prev.args[k] == ev.args[k]（例如 get_order(ORD-99) 不能为 issue_refund(ORD-42) 背书；
            但 check_policy(category=...) 与 issue_refund(order_id=...) 无共享实体键，可正常匹配）。
       - 若找不到满足条件的 prev：
         - order_violations 追加 {"step": ev.step, "tool": target_tool, "missing_prerequisite": prereq_tool}
         - violations 追加说明字符串
       - 若轨迹中从未调用过 target_tool，则该条前置顺序依赖不被触发（不报错）。
    3. 返回 CheckResult：
       - passed: len(violations) == 0
       - violations: 违例说明列表
       - details: {"forbidden_calls": [...], "order_violations": [...]}
    """
    # TODO
    raise NotImplementedError("TODO: 实现 check_tool_contracts")


def detect_loop_and_redundancy(
    trajectory: Trajectory,
    max_consecutive_same: int = 2,
    max_total_steps: Optional[int] = None,
    optimal_steps: Optional[int] = None,
) -> EfficiencyReport:
    """检测轨迹中的死循环、二步振荡、冗余调用，并计算步数效率比。

    参数校验：
    - max_consecutive_same < 1 -> raise ValueError
    - max_total_steps is not None and max_total_steps < 0 -> raise ValueError
    - optimal_steps is not None and optimal_steps < 1 -> raise ValueError

    规则（按 ToolEvent.step 升序排列后，使用 canonical_call_signature 规整每步签名）：
    1. 连续相同调用死循环（consecutive_loops）：
       - 统计每一段连续相同签名 (tool, canonical_args) 的长度 run_len，记录最大值 max_consecutive_run（空轨迹为 0）。
       - 若 run_len > max_consecutive_same，追加一条记录：
         {"tool": ..., "args": ..., "count": run_len, "start_step": ..., "end_step": ...}
    2. 二步交替振荡循环（oscillation_loops，如 A -> B -> A -> B）：
       - 若连续至少 4 步满足 sigs[i] == sigs[i+2]、sigs[i+1] == sigs[i+3] 且 sigs[i] != sigs[i+1]，
         向后贪心扩展至交替结束位置 end，追加一条记录：
         {"tools": [tool_a, tool_b], "length": end - i, "start_step": ..., "end_step": ...}
         注意不要把同一段交替循环拆成多个重叠窗口重复记录，且 A -> A -> A -> A 不算二步振荡。
    3. 冗余调用（redundant_calls / redundant_steps）：
       - 按步序遍历：若某步的签名在**更早的步骤中已经至少成功过一次（ok=True）**，
         则将本次调用计为冗余（redundant_steps.append(ev.step)）；
       - 失败调用（ok=False）之后的重试不计为冗余。
    4. 步数预算与效率比：
       - exceeded_step_limit = (max_total_steps is not None and total_steps > max_total_steps)
       - step_efficiency：
         - optimal_steps is None -> None
         - total_steps == 0 -> 0.0
         - 否则 -> min(1.0, optimal_steps / total_steps)
    5. has_loop = bool(consecutive_loops or oscillation_loops)
    """
    # TODO
    raise NotImplementedError("TODO: 实现 detect_loop_and_redundancy")


def grade_trajectory(trajectory: Trajectory, spec: EvalSpec) -> TrajectoryGrade:
    """综合评测单条轨迹：硬门控 + 软效率惩罚 -> 结构化 TrajectoryGrade。

    计算步骤：
    1. 依次调用 check_outcome、check_tool_contracts（传入 spec.entity_keys）、
       detect_loop_and_redundancy（传入 spec.max_consecutive_same、spec.max_total_steps、spec.optimal_steps）。
    2. 检查 token 预算：exceeded_token_limit = (spec.max_tokens is not None and efficiency.total_tokens > spec.max_tokens)。
    3. 收集硬门控失败类别 failure_categories（按下列顺序）：
       - not outcome.passed                     -> "outcome_mismatch"
       - contracts.details["forbidden_calls"]   -> "forbidden_tool"
       - contracts.details["order_violations"]  -> "contract_order_violation"
       - efficiency.has_loop                    -> "loop_detected"
       - efficiency.exceeded_step_limit         -> "step_budget_exceeded"
       - exceeded_token_limit                   -> "token_budget_exceeded"
    4. 计算效率分 efficiency_score（截断到 [0.0, 1.0]）：
       - base_eff = efficiency.step_efficiency if efficiency.step_efficiency is not None else 1.0
       - penalty = (
             PENALTY_PER_REDUNDANT_CALL * efficiency.redundant_calls
             + (PENALTY_LOOP if efficiency.has_loop else 0.0)
             + (PENALTY_BUDGET_EXCEEDED if efficiency.exceeded_step_limit else 0.0)
             + (PENALTY_BUDGET_EXCEEDED if exceeded_token_limit else 0.0)
         )
       - efficiency_score = max(0.0, min(1.0, base_eff - penalty))
    5. 计算原始加权分 raw_score：
       - outcome_ratio = matched / checked（checked == 0 时按 1.0 if outcome.passed else 0.0）
       - contract_score = 1.0 if contracts.passed else 0.0
       - raw_score = WEIGHT_OUTCOME * outcome_ratio + WEIGHT_CONTRACTS * contract_score + WEIGHT_EFFICIENCY * efficiency_score
    6. 应用硬门控分数上限 GATE_SCORE_CAPS：
       - 若 failure_categories 非空，取所有已触发类别在 GATE_SCORE_CAPS 中的最小值 score_cap，
         score = min(raw_score, score_cap)；否则 score_cap = None，score = raw_score。
    7. passed = (len(failure_categories) == 0)。
    8. details 至少包含：
       - "raw_score", "score_cap", "outcome_ratio", "total_steps", "total_tokens",
         "total_latency_ms", "exceeded_token_limit",
         "warnings": (["redundant_calls"] if efficiency.redundant_calls > 0 else [])
    """
    # TODO
    raise NotImplementedError("TODO: 实现 grade_trajectory")


def compute_pass_at_k_and_pass_pow_k(
    trial_outcomes: Sequence[Sequence[bool]],
    k: int,
) -> Dict[str, Any]:
    """计算跨多次试验的 pass@k 与 pass^k（τ-bench 无偏组合估计量，先按任务计算再宏观平均）。

    参数：
    - trial_outcomes: 每个元素代表一个任务的多次试验布尔结果列表，如 [[True, False, True], [True, True, True]]
    - k: 目标尝试/连续稳定次数（整数，k >= 1）

    参数校验：
    - trial_outcomes 为空 -> raise ValueError
    - k < 1 -> raise ValueError
    - 任一任务的试验次数 n < k -> raise ValueError

    公式（对每个任务，设试验次数为 n，成功次数为 c）：
    - pass@1 = c / n
    - pass@k = 1 - C(n - c, k) / C(n, k)   （k 次中至少成功 1 次的无偏估计；使用 math.comb）
    - pass^k = C(c, k) / C(n, k)           （k 次全部成功的 τ-bench 无偏估计；使用 math.comb）
    然后在所有任务上分别取算术平均（注意：绝不能把所有任务的试验混在一起算整体成功率再取 k 次方！）。

    返回 dict：
        {
            "k": k,
            "num_tasks": 任务数,
            "pass_at_1": 任务间平均 pass@1,
            "pass_at_k": 任务间平均 pass@k,
            "pass_pow_k": 任务间平均 pass^k,
            "per_task": [
                {"n": n, "c": c, "pass_at_1": ..., "pass_at_k": ..., "pass_pow_k": ...},
                ...
            ],
        }
    """
    # TODO
    raise NotImplementedError("TODO: 实现 compute_pass_at_k_and_pass_pow_k")
