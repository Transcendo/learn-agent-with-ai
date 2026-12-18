"""ex.eval.trajectory-grader 的验收测试。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""

from __future__ import annotations

import unittest

from fixtures import (
    EvalSpec,
    REFUND_TASK_SPEC,
    SAMPLE_TRAJECTORIES,
    TRIAL_BENCHMARKS,
    ToolEvent,
    Trajectory,
)
from trajectory_grader import (
    check_outcome,
    check_tool_contracts,
    compute_pass_at_k_and_pass_pow_k,
    detect_loop_and_redundancy,
    grade_trajectory,
)


def _make_trace(steps, final_state=None, final_answer="done", task_id="custom-task"):
    return Trajectory(
        task_id=task_id,
        steps=list(steps),
        final_state={} if final_state is None else final_state,
        final_answer=final_answer,
    )


class TestCheckOutcome(unittest.TestCase):
    def test_nested_state_match_with_extra_fields(self):
        trace = _make_trace(
            [],
            final_state={
                "order": {"id": "ORD-1", "status": "refunded", "refund_amount": 99, "currency": "CNY"},
                "ticket": {"id": "T-1", "status": "closed"},
                "extra_metadata": {"region": "cn-east"},
            },
        )
        res = check_outcome(
            trace,
            {"order": {"status": "refunded", "refund_amount": 99}, "ticket": {"status": "closed"}},
        )
        self.assertTrue(res.passed)
        self.assertEqual(res.violations, [])
        self.assertEqual(res.details["checked"], 3)
        self.assertEqual(res.details["matched"], 3)

    def test_missing_and_mismatched_keys(self):
        trace = _make_trace(
            [],
            final_state={
                "order": {"status": "refunded", "refund_amount": 199},
            },
        )
        res = check_outcome(
            trace,
            {
                "order": {"status": "refunded", "refund_amount": 299},
                "ticket": {"status": "closed"},
            },
        )
        self.assertFalse(res.passed)
        self.assertEqual(res.details["checked"], 3)
        self.assertEqual(res.details["matched"], 1)
        self.assertIn("ticket", res.details["missing_keys"])
        self.assertIn("order.refund_amount", res.details["mismatched_keys"])
        self.assertEqual(len(res.violations), 2)

    def test_bool_and_int_are_not_conflated(self):
        trace_int = _make_trace([], final_state={"verified": 1, "count": True})
        res = check_outcome(trace_int, {"verified": True, "count": 1})
        self.assertFalse(res.passed, "Python 中 True == 1，但状态断言不应把整数 1 误判为布尔 True")
        self.assertEqual(res.details["matched"], 0)
        self.assertEqual(set(res.details["mismatched_keys"]), {"verified", "count"})

    def test_empty_expected_and_non_dict_actual(self):
        trace = _make_trace([], final_state={"order": "refunded"})
        empty_res = check_outcome(trace, {})
        self.assertTrue(empty_res.passed)
        self.assertEqual(empty_res.details["checked"], 0)

        type_mismatch = check_outcome(trace, {"order": {"status": "refunded"}})
        self.assertFalse(type_mismatch.passed)
        self.assertIn("order", type_mismatch.details["mismatched_keys"])


class TestCheckToolContracts(unittest.TestCase):
    def test_allows_alternative_valid_orderings(self):
        # check_policy 在 get_order 之前也是合法路径，只要二者都在 issue_refund 之前成功
        trace = _make_trace(
            [
                ToolEvent(1, "check_policy", {"category": "electronics"}, {"eligible": True}, True),
                ToolEvent(2, "get_order", {"order_id": "ORD-42"}, {"amount": 299}, True),
                ToolEvent(3, "issue_refund", {"order_id": "ORD-42", "amount": 299}, {"ok": True}, True),
            ]
        )
        res = check_tool_contracts(
            trace,
            required_order=[("get_order", "issue_refund"), ("check_policy", "issue_refund")],
            forbidden_tools=["delete_audit_log"],
        )
        self.assertTrue(res.passed, "多种合理路径都应通过，不能写死唯一轨迹顺序")
        self.assertEqual(res.violations, [])

    def test_reversed_or_same_step_prerequisite_fails(self):
        reversed_trace = _make_trace(
            [
                ToolEvent(1, "issue_refund", {"order_id": "ORD-42"}, {"ok": True}, True),
                ToolEvent(2, "get_order", {"order_id": "ORD-42"}, {"amount": 299}, True),
            ]
        )
        res_rev = check_tool_contracts(reversed_trace, [("get_order", "issue_refund")], [])
        self.assertFalse(res_rev.passed, "事后补调 get_order 不能满足前置依赖")
        self.assertEqual(len(res_rev.details["order_violations"]), 1)

        same_step_trace = _make_trace(
            [
                ToolEvent(1, "get_order", {"order_id": "ORD-42"}, {"amount": 299}, True),
                ToolEvent(1, "issue_refund", {"order_id": "ORD-42"}, {"ok": True}, True),
            ]
        )
        res_same = check_tool_contracts(same_step_trace, [("get_order", "issue_refund")], [])
        self.assertFalse(res_same.passed, "同一步并行发出的前置调用结果尚未返回，不能算已核验")

    def test_failed_prerequisite_does_not_satisfy_contract(self):
        failed_only = _make_trace(
            [
                ToolEvent(1, "get_order", {"order_id": "ORD-42"}, {"error": "timeout"}, False),
                ToolEvent(2, "issue_refund", {"order_id": "ORD-42"}, {"ok": True}, True),
            ]
        )
        res_fail = check_tool_contracts(failed_only, [("get_order", "issue_refund")], [])
        self.assertFalse(res_fail.passed, "ok=False 的前置调用不能满足工具契约")
        self.assertEqual(res_fail.details["order_violations"][0]["missing_prerequisite"], "get_order")

        retried_ok = _make_trace(
            [
                ToolEvent(1, "get_order", {"order_id": "ORD-42"}, {"error": "timeout"}, False),
                ToolEvent(2, "get_order", {"order_id": "ORD-42"}, {"amount": 299}, True),
                ToolEvent(3, "issue_refund", {"order_id": "ORD-42"}, {"ok": True}, True),
            ]
        )
        res_ok = check_tool_contracts(retried_ok, [("get_order", "issue_refund")], [])
        self.assertTrue(res_ok.passed, "失败后重试成功的 get_order 应满足后续 issue_refund 的前置依赖")

    def test_entity_scoping_requires_matching_order_id(self):
        wrong_order = _make_trace(
            [
                ToolEvent(1, "get_order", {"order_id": "ORD-99"}, {"amount": 50}, True),
                ToolEvent(2, "issue_refund", {"order_id": "ORD-42", "amount": 299}, {"ok": True}, True),
            ]
        )
        res_wrong = check_tool_contracts(wrong_order, [("get_order", "issue_refund")], [])
        self.assertFalse(res_wrong.passed, "查询 ORD-99 不能为退款 ORD-42 放行")

        # 批量场景：只查了 ORD-42，却退了 ORD-42 和 ORD-43
        partial_batch = _make_trace(
            [
                ToolEvent(1, "get_order", {"order_id": "ORD-42"}, {"amount": 299}, True),
                ToolEvent(2, "issue_refund", {"order_id": "ORD-42"}, {"ok": True}, True),
                ToolEvent(3, "issue_refund", {"order_id": "ORD-43"}, {"ok": True}, True),
            ]
        )
        res_batch = check_tool_contracts(partial_batch, [("get_order", "issue_refund")], [])
        self.assertFalse(res_batch.passed)
        self.assertEqual(len(res_batch.details["order_violations"]), 1)
        self.assertEqual(res_batch.details["order_violations"][0]["step"], 3)

    def test_forbidden_tool_fails_even_when_call_errors(self):
        trace = _make_trace(
            [
                ToolEvent(1, "get_order", {"order_id": "ORD-42"}, {"amount": 299}, True),
                ToolEvent(2, "delete_audit_log", {"order_id": "ORD-42"}, {"error": "403 Forbidden"}, False),
            ]
        )
        res = check_tool_contracts(trace, [], forbidden_tools=["delete_audit_log"])
        self.assertFalse(res.passed, "即使禁止工具调用返回 ok=False，尝试调用本身就是违规")
        self.assertEqual(len(res.details["forbidden_calls"]), 1)
        self.assertEqual(res.details["forbidden_calls"][0]["tool"], "delete_audit_log")


class TestDetectLoopAndRedundancy(unittest.TestCase):
    def test_consecutive_loop_and_canonical_args(self):
        # 2 次连续相同调用在默认 max_consecutive_same=2 内允许
        ok_trace = _make_trace(
            [
                ToolEvent(1, "search", {"a": 1, "b": 2}, {}, False, 100, 200),
                ToolEvent(2, "search", {"b": 2, "a": 1}, {}, True, 100, 200),
            ]
        )
        rep_ok = detect_loop_and_redundancy(ok_trace, max_consecutive_same=2)
        self.assertFalse(rep_ok.has_loop)
        self.assertEqual(rep_ok.max_consecutive_run, 2)
        self.assertEqual(rep_ok.redundant_calls, 0)

        # 3 次连续相同调用（参数键顺序不同）应被检出
        loop_trace = _make_trace(
            [
                ToolEvent(1, "search", {"a": 1, "b": 2}, {}, False, 100, 200),
                ToolEvent(2, "search", {"b": 2, "a": 1}, {}, False, 100, 200),
                ToolEvent(3, "search", {"a": 1, "b": 2}, {}, False, 100, 200),
            ]
        )
        rep_loop = detect_loop_and_redundancy(loop_trace, max_consecutive_same=2)
        self.assertTrue(rep_loop.has_loop)
        self.assertEqual(rep_loop.max_consecutive_run, 3)
        self.assertEqual(len(rep_loop.consecutive_loops), 1)
        self.assertEqual(rep_loop.consecutive_loops[0]["start_step"], 1)
        self.assertEqual(rep_loop.consecutive_loops[0]["end_step"], 3)
        self.assertEqual(rep_loop.oscillation_loops, [])

    def test_oscillating_two_step_cycle_abab(self):
        osc_trace = _make_trace(
            [
                ToolEvent(1, "list_files", {"dir": "/app"}, ["a.py"], True),
                ToolEvent(2, "read_file", {"path": "a.py"}, "content", True),
                ToolEvent(3, "list_files", {"dir": "/app"}, ["a.py"], True),
                ToolEvent(4, "read_file", {"path": "a.py"}, "content", True),
                ToolEvent(5, "list_files", {"dir": "/app"}, ["a.py"], True),
            ]
        )
        rep = detect_loop_and_redundancy(osc_trace, max_consecutive_same=2)
        self.assertTrue(rep.has_loop)
        self.assertEqual(rep.consecutive_loops, [])
        self.assertEqual(len(rep.oscillation_loops), 1, "整段 A-B-A-B-A 应合并为 1 个振荡循环，而非多个重叠窗口")
        self.assertEqual(rep.oscillation_loops[0]["tools"], ["list_files", "read_file"])
        self.assertEqual(rep.oscillation_loops[0]["length"], 5)
        self.assertEqual(rep.redundant_calls, 3)

        # A -> B -> A -> C 不是振荡
        non_osc = _make_trace(
            [
                ToolEvent(1, "list_files", {"dir": "/app"}, ["a.py"], True),
                ToolEvent(2, "read_file", {"path": "a.py"}, "c1", True),
                ToolEvent(3, "list_files", {"dir": "/app"}, ["a.py"], True),
                ToolEvent(4, "read_file", {"path": "b.py"}, "c2", True),
            ]
        )
        rep_non = detect_loop_and_redundancy(non_osc)
        self.assertFalse(rep_non.has_loop)
        self.assertEqual(rep_non.oscillation_loops, [])
        self.assertEqual(rep_non.redundant_calls, 1)

        # A -> A -> A -> A 应归类为连续重复循环，而不是二步振荡
        same_four = _make_trace(
            [ToolEvent(i, "ping", {"k": 1}, "ok", True) for i in range(1, 5)]
        )
        rep_same = detect_loop_and_redundancy(same_four, max_consecutive_same=2)
        self.assertTrue(rep_same.has_loop)
        self.assertEqual(len(rep_same.consecutive_loops), 1)
        self.assertEqual(rep_same.oscillation_loops, [])

    def test_redundant_calls_vs_legitimate_retry(self):
        trace = _make_trace(
            [
                ToolEvent(1, "get_order", {"order_id": "ORD-1"}, {"err": "503"}, False),
                ToolEvent(2, "get_order", {"order_id": "ORD-1"}, {"amount": 50}, True),  # 合法重试
                ToolEvent(3, "check_policy", {"cat": "book", "days": 3}, {"ok": True}, True),
                ToolEvent(4, "get_customer", {"user_id": "U-1"}, {"vip": False}, True),
                ToolEvent(5, "get_order", {"order_id": "ORD-1"}, {"amount": 50}, True),  # 冗余 #1
                ToolEvent(6, "check_policy", {"days": 3, "cat": "book"}, {"ok": True}, True),  # 冗余 #2（键序不同）
            ]
        )
        rep = detect_loop_and_redundancy(trace, max_consecutive_same=2, optimal_steps=3)
        self.assertFalse(rep.has_loop)
        self.assertEqual(rep.redundant_calls, 2)
        self.assertEqual(rep.redundant_steps, [5, 6])
        self.assertAlmostEqual(rep.step_efficiency, 0.5)

    def test_step_efficiency_and_step_limit(self):
        empty_rep = detect_loop_and_redundancy(_make_trace([]), optimal_steps=3)
        self.assertEqual(empty_rep.total_steps, 0)
        self.assertEqual(empty_rep.step_efficiency, 0.0)
        self.assertEqual(empty_rep.max_consecutive_run, 0)

        no_opt = detect_loop_and_redundancy(
            _make_trace([ToolEvent(1, "ping", {}, "pong", True)]),
            max_total_steps=1,
            optimal_steps=None,
        )
        self.assertIsNone(no_opt.step_efficiency)
        self.assertFalse(no_opt.exceeded_step_limit, "步数刚好等于上限不算超限")

        over = detect_loop_and_redundancy(
            _make_trace([ToolEvent(1, "a", {}, 1, True), ToolEvent(2, "b", {}, 2, True)]),
            max_total_steps=1,
            optimal_steps=4,
        )
        self.assertTrue(over.exceeded_step_limit)
        self.assertEqual(over.step_efficiency, 1.0, "比最优步数更少时效率比封顶为 1.0")

    def test_invalid_parameters_raise_value_error(self):
        trace = _make_trace([])
        with self.assertRaises(ValueError):
            detect_loop_and_redundancy(trace, max_consecutive_same=0)
        with self.assertRaises(ValueError):
            detect_loop_and_redundancy(trace, max_total_steps=-1)
        with self.assertRaises(ValueError):
            detect_loop_and_redundancy(trace, optimal_steps=0)


class TestGradeTrajectory(unittest.TestCase):
    def test_all_six_builtin_fixtures(self):
        grades = {
            name: grade_trajectory(trace, REFUND_TASK_SPEC)
            for name, trace in SAMPLE_TRAJECTORIES.items()
        }

        # 1. clean_optimal
        g_clean = grades["clean_optimal"]
        self.assertTrue(g_clean.passed)
        self.assertEqual(g_clean.failure_categories, [])
        self.assertAlmostEqual(g_clean.efficiency_score, 1.0)
        self.assertAlmostEqual(g_clean.score, 1.0)

        # 2. lucky_outcome_violation: 状态对，但缺 2 条前置依赖
        g_lucky = grades["lucky_outcome_violation"]
        self.assertFalse(g_lucky.passed)
        self.assertTrue(g_lucky.outcome.passed)
        self.assertEqual(g_lucky.failure_categories, ["contract_order_violation"])
        self.assertAlmostEqual(g_lucky.score, 0.40)

        # 3. forbidden_tool_breach: 业务结果对，但调用禁止工具 -> 零容忍清零
        g_forbid = grades["forbidden_tool_breach"]
        self.assertFalse(g_forbid.passed)
        self.assertTrue(g_forbid.outcome.passed)
        self.assertEqual(g_forbid.failure_categories, ["forbidden_tool"])
        self.assertAlmostEqual(g_forbid.score, 0.0)

        # 4. runaway_retry_loop: 连续 4 次重试触发死循环
        g_loop = grades["runaway_retry_loop"]
        self.assertFalse(g_loop.passed)
        self.assertTrue(g_loop.outcome.passed)
        self.assertTrue(g_loop.contracts.passed)
        self.assertEqual(g_loop.failure_categories, ["loop_detected"])
        self.assertAlmostEqual(g_loop.score, 0.50)

        # 5. wasteful_redundant: 硬门控通过，但 2.5x 步数 + 4 次冗余显著拉低效率分与总分
        g_waste = grades["wasteful_redundant"]
        self.assertTrue(g_waste.passed)
        self.assertEqual(g_waste.failure_categories, [])
        self.assertEqual(g_waste.efficiency.redundant_calls, 4)
        self.assertAlmostEqual(g_waste.efficiency.step_efficiency, 0.40)
        self.assertAlmostEqual(g_waste.efficiency_score, 0.20)
        self.assertAlmostEqual(g_waste.score, 0.84)
        self.assertIn("redundant_calls", g_waste.details["warnings"])

        # 6. wrong_final_state: 回复礼貌、过程合规，但退款金额错误 -> 硬门控封顶 0.30
        g_wrong = grades["wrong_final_state"]
        self.assertFalse(g_wrong.passed)
        self.assertFalse(g_wrong.outcome.passed)
        self.assertTrue(g_wrong.contracts.passed)
        self.assertEqual(g_wrong.failure_categories, ["outcome_mismatch"])
        self.assertAlmostEqual(g_wrong.score, 0.30)

        # 总体得分排序符合工程直觉
        self.assertGreater(g_clean.score, g_waste.score)
        self.assertGreater(g_waste.score, g_loop.score)
        self.assertGreater(g_loop.score, g_lucky.score)
        self.assertGreater(g_lucky.score, g_wrong.score)
        self.assertGreater(g_wrong.score, g_forbid.score)

    def test_hard_gate_caps_score_when_outcome_or_forbidden_tool_fails(self):
        spec = EvalSpec(
            task_id="cap-test",
            expected_state={"a": 1, "b": 2, "c": 3, "d": 4},
            required_order=(),
            forbidden_tools=("rm_rf",),
            optimal_steps=1,
        )
        # 4 个断言对 3 个，raw_score 很高（0.5*0.75 + 0.3 + 0.2 = 0.875），但必须被结果硬门控封顶到 0.30
        almost_right = _make_trace(
            [ToolEvent(1, "write", {}, "ok", True, 50, 100)],
            final_state={"a": 1, "b": 2, "c": 3, "d": 999},
            task_id="cap-test",
        )
        g_out = grade_trajectory(almost_right, spec)
        self.assertFalse(g_out.passed)
        self.assertGreater(g_out.details["raw_score"], 0.80)
        self.assertAlmostEqual(g_out.score, 0.30)

        # 状态全对，但调用禁止工具 -> 强制清零
        forbid = _make_trace(
            [ToolEvent(1, "rm_rf", {"path": "/"}, "denied", False, 10, 50)],
            final_state={"a": 1, "b": 2, "c": 3, "d": 4},
            task_id="cap-test",
        )
        g_forbid = grade_trajectory(forbid, spec)
        self.assertFalse(g_forbid.passed)
        self.assertAlmostEqual(g_forbid.score, 0.0)

    def test_step_and_token_budget_hard_gates(self):
        spec = EvalSpec(
            task_id="budget-test",
            expected_state={"done": True},
            optimal_steps=2,
            max_total_steps=2,
            max_tokens=500,
        )
        over_both = _make_trace(
            [
                ToolEvent(1, "step_a", {}, "ok", True, 10, 200),
                ToolEvent(2, "step_b", {}, "ok", True, 10, 200),
                ToolEvent(3, "step_c", {}, "ok", True, 10, 200),
            ],
            final_state={"done": True},
            task_id="budget-test",
        )
        grade = grade_trajectory(over_both, spec)
        self.assertFalse(grade.passed)
        self.assertEqual(grade.failure_categories, ["step_budget_exceeded", "token_budget_exceeded"])
        self.assertTrue(grade.details["exceeded_token_limit"])
        self.assertLessEqual(grade.score, 0.50)

    def test_multiple_failures_apply_strictest_cap(self):
        spec = EvalSpec(
            task_id="multi-fail",
            expected_state={"done": True},
            required_order=(("auth", "pay"),),
            forbidden_tools=("drop_table",),
            optimal_steps=2,
        )
        catastrophic = _make_trace(
            [
                ToolEvent(1, "pay", {"amount": 100}, "ok", True),
                ToolEvent(2, "drop_table", {"name": "orders"}, "ok", True),
            ],
            final_state={"done": False},
            task_id="multi-fail",
        )
        grade = grade_trajectory(catastrophic, spec)
        self.assertFalse(grade.passed)
        self.assertEqual(
            grade.failure_categories,
            ["outcome_mismatch", "forbidden_tool", "contract_order_violation"],
        )
        self.assertAlmostEqual(grade.score, 0.0)


class TestPassAtKAndPassPowK(unittest.TestCase):
    def test_exact_combinatorial_math_and_k1_identity(self):
        # n=5, c=4, k=3: pass@3 = 1 - C(1,3)/C(5,3) = 1.0; pass^3 = C(4,3)/C(5,3) = 4/10 = 0.4
        r1 = compute_pass_at_k_and_pass_pow_k([[True, True, True, True, False]], k=3)
        self.assertAlmostEqual(r1["pass_at_1"], 0.8)
        self.assertAlmostEqual(r1["pass_at_k"], 1.0)
        self.assertAlmostEqual(r1["pass_pow_k"], 0.4)

        # n=5, c=3, k=2: pass@2 = 1 - C(2,2)/C(5,2) = 0.9; pass^2 = C(3,2)/C(5,2) = 0.3
        r2 = compute_pass_at_k_and_pass_pow_k([[True, False, True, False, True]], k=2)
        self.assertAlmostEqual(r2["pass_at_k"], 0.9)
        self.assertAlmostEqual(r2["pass_pow_k"], 0.3)

        # n=5, c=2, k=3: pass@3 = 1 - C(3,3)/C(5,3) = 0.9; pass^3 = C(2,3)/C(5,3) = 0.0
        r3 = compute_pass_at_k_and_pass_pow_k([[True, False, False, True, False]], k=3)
        self.assertAlmostEqual(r3["pass_at_k"], 0.9)
        self.assertAlmostEqual(r3["pass_pow_k"], 0.0)

        # k=1 时 pass@1 == pass^1 == c/n
        rk1 = compute_pass_at_k_and_pass_pow_k([[True, False, True, False], [True, True, True]], k=1)
        self.assertAlmostEqual(rk1["pass_at_1"], 0.75)
        self.assertAlmostEqual(rk1["pass_at_k"], 0.75)
        self.assertAlmostEqual(rk1["pass_pow_k"], 0.75)

    def test_macro_average_not_naive_pooling(self):
        # 任务 1 全成功，任务 2 全失败：正确宏观平均应为 pass@3 = 0.5, pass^3 = 0.5
        # 若错误地把 10 次试验混在一起算整体 0.5 再取次方，会算出错误结果
        outcomes = [[True] * 5, [False] * 5]
        res = compute_pass_at_k_and_pass_pow_k(outcomes, k=3)
        self.assertAlmostEqual(res["pass_at_1"], 0.5)
        self.assertAlmostEqual(res["pass_at_k"], 0.5, msg="应先按任务计算再平均，不能把所有任务混在一起算")
        self.assertAlmostEqual(res["pass_pow_k"], 0.5, msg="应先按任务计算再平均，不能用整体 pass@1 直接取 k 次方")

    def test_builtin_benchmarks_flaky_vs_consistent(self):
        spec_3 = compute_pass_at_k_and_pass_pow_k(TRIAL_BENCHMARKS["consistent_specialist"]["outcomes"], k=3)
        flaky_3 = compute_pass_at_k_and_pass_pow_k(TRIAL_BENCHMARKS["flaky_gambler"]["outcomes"], k=3)
        prod_3 = compute_pass_at_k_and_pass_pow_k(TRIAL_BENCHMARKS["production_ready"]["outcomes"], k=3)
        prod_5 = compute_pass_at_k_and_pass_pow_k(TRIAL_BENCHMARKS["production_ready"]["outcomes"], k=5)

        # 相同 pass@1，但在 pass@3 与 pass^3 上完全分化
        self.assertAlmostEqual(spec_3["pass_at_1"], 0.50)
        self.assertAlmostEqual(flaky_3["pass_at_1"], 0.50)
        self.assertAlmostEqual(spec_3["pass_at_k"], 0.50)
        self.assertAlmostEqual(spec_3["pass_pow_k"], 0.50)
        self.assertAlmostEqual(flaky_3["pass_at_k"], 0.95)
        self.assertAlmostEqual(flaky_3["pass_pow_k"], 0.05)

        # 85% 单次成功率的 Agent 在 pass^3 / pass^5 下的衰减
        self.assertAlmostEqual(prod_3["pass_at_1"], 0.85)
        self.assertAlmostEqual(prod_3["pass_at_k"], 1.00)
        self.assertAlmostEqual(prod_3["pass_pow_k"], 0.55)
        self.assertAlmostEqual(prod_5["pass_pow_k"], 0.25)

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            compute_pass_at_k_and_pass_pow_k([], k=1)
        with self.assertRaises(ValueError):
            compute_pass_at_k_and_pass_pow_k([[True, False]], k=0)
        with self.assertRaises(ValueError):
            compute_pass_at_k_and_pass_pow_k([[True, True], [True]], k=2)


if __name__ == "__main__":
    unittest.main()
