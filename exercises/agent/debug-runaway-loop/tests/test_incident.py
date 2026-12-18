"""ex.agent.debug-runaway-loop 的验收测试（Track B 生产排障沙盒）。

运行：python3 -m unittest discover -s tests -t .

测试分组：
- TestBaselineHealthyPaths（4 个）：健康基线回归，起始代码即应全部通过，防止修复破坏正常路径；
- TestIncident1ToolExceptionFeedback（3 个）：故障一，工具异常/未知工具/参数错误回填与自纠；
- TestIncident2LoopAndBudgetGuards（5 个）：故障二，规范化连续重复调用熔断与 Token 预算硬闸门；
- TestIncident3TruncationAndSystemPinning（4 个）：故障三，单工具头尾截断与锁定 system 提示裁剪。
"""

from __future__ import annotations

import copy
import re
import unittest
from typing import List

from fake_llm import (
    ReactiveOpsLLM,
    ScriptedLLM,
    build_giant_log,
    final_answer,
    request_tools,
    tool_call,
)
from runtime import (
    DEFAULT_SYSTEM_PROMPT,
    AgentResult,
    BudgetExceededError,
    LoopDetectedError,
    RuntimeConfig,
    StepLimitExceeded,
    execute_tool_call,
    run_agent,
    trim_messages,
    truncate_tool_output,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def query_orders(date: str) -> str:
    if not DATE_RE.match(date):
        raise ValueError(f"invalid date format: expected YYYY-MM-DD, got {date!r}")
    return f"date={date} orders_total=1240 orders_failed=37 top_error=GATEWAY_TIMEOUT"


def get_service_health(service: str) -> str:
    return (
        f"service={service} status=DEGRADED p99_ms=2840 error_rate=18.4% "
        "pods_ready=6/6 db_pool_waiters=412 cpu_pct=61% mem_pct=73% "
        "recent_deploys=none region=cn-east tier=critical"
    )


def add(a: int, b: int) -> int:
    return a + b


class TestBaselineHealthyPaths(unittest.TestCase):
    """健康基线测试：修复前后均应 100% 通过。"""

    def test_baseline_direct_final_answer(self):
        llm = ScriptedLLM([final_answer("当前集群指标全部正常。")])
        result = run_agent(llm, {"get_service_health": get_service_health}, "报一下平安")
        self.assertIsInstance(result, AgentResult)
        self.assertEqual(result.final_text, "当前集群指标全部正常。")
        self.assertEqual(result.steps, 1)
        self.assertGreater(result.total_tokens, 0)
        self.assertEqual(
            [m["role"] for m in result.messages],
            ["system", "user", "assistant"],
        )
        self.assertEqual(llm.call_count, 1)

    def test_baseline_single_tool_call_and_tool_names(self):
        llm = ScriptedLLM([
            request_tools(tool_call("call_1", "get_service_health", {"service": "orders-api"})),
            final_answer("orders-api 目前为 DEGRADED。"),
        ])
        tools = {"get_service_health": get_service_health, "query_orders": query_orders}
        result = run_agent(llm, tools, "查一下 orders-api 健康状况")
        self.assertEqual(result.steps, 2)
        self.assertEqual(result.final_text, "orders-api 目前为 DEGRADED。")
        self.assertEqual(sorted(llm.requests[0]["tool_names"]), ["get_service_health", "query_orders"])
        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertEqual(tool_msgs[0]["tool_call_id"], "call_1")
        self.assertIn("status=DEGRADED", tool_msgs[0]["content"])

    def test_baseline_parallel_tool_calls_order_preserved(self):
        order: List[str] = []

        def logged_health(service: str) -> str:
            order.append(f"health:{service}")
            return f"{service}=OK"

        def logged_orders(date: str) -> str:
            order.append(f"orders:{date}")
            return query_orders(date)

        llm = ScriptedLLM([
            request_tools(
                tool_call("c1", "get_service_health", {"service": "pay"}),
                tool_call("c2", "query_orders", {"date": "2026-04-19"}),
                content="并行拉取健康指标和订单数据。",
            ),
            final_answer("pay 正常，当日失败订单 37 笔。"),
        ])
        result = run_agent(
            llm,
            {"get_service_health": logged_health, "query_orders": logged_orders},
            "汇总 pay 和 2026-04-19 订单状态",
        )
        self.assertEqual(order, ["health:pay", "orders:2026-04-19"])
        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        self.assertEqual([m["tool_call_id"] for m in tool_msgs], ["c1", "c2"])
        self.assertEqual(result.steps, 2)

    def test_baseline_multi_step_distinct_calls_and_step_limit(self):
        # 恰好在第 max_steps 步给出最终回复应正常成功
        llm_ok = ScriptedLLM([
            request_tools(tool_call("c1", "add", {"a": 1, "b": 2})),
            request_tools(tool_call("c2", "add", {"a": 3, "b": 4})),
            final_answer("完成"),
        ])
        res = run_agent(
            llm_ok,
            {"add": add},
            "做两次不同加法",
            config=RuntimeConfig(max_steps=3, max_total_tokens=8000),
        )
        self.assertEqual(res.final_text, "完成")
        self.assertEqual(res.steps, 3)

        # 不重复但永不收敛的工具调用仍应在 max_steps 触发 StepLimitExceeded
        endless_distinct = [
            request_tools(tool_call(f"c{i}", "add", {"a": i, "b": 1}))
            for i in range(1, 8)
        ]
        llm_limit = ScriptedLLM(endless_distinct)
        with self.assertRaises(StepLimitExceeded) as ctx:
            run_agent(
                llm_limit,
                {"add": add},
                "不断计算不同数值",
                config=RuntimeConfig(max_steps=3, max_total_tokens=8000),
            )
        self.assertEqual(llm_limit.call_count, 3)
        self.assertEqual(ctx.exception.max_steps, 3)


class TestIncident1ToolExceptionFeedback(unittest.TestCase):
    """故障一：工具异常不再被静默吞成空串，模型可基于错误文本自我纠正。"""

    def test_incident1_exception_fed_back_enables_self_correction(self):
        llm = ReactiveOpsLLM(mode="date_error")
        cfg = RuntimeConfig(max_steps=10, max_consecutive_repeats=3, max_total_tokens=8000)
        result = run_agent(
            llm,
            {"query_orders": query_orders},
            "排查 2026-04-19 订单支付失败原因",
            config=cfg,
        )
        self.assertIn("orders_failed=37", result.final_text)
        self.assertLessEqual(result.steps, 4, "模型收到明确报错后应在 3 步内自纠完成")
        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        self.assertGreaterEqual(len(tool_msgs), 2)
        self.assertTrue(
            tool_msgs[0]["content"].startswith("ERROR"),
            f"工具抛异常时应回填 ERROR 文本，实际为：{tool_msgs[0]['content']!r}",
        )
        self.assertIn("YYYY-MM-DD", tool_msgs[0]["content"])

    def test_incident1_unknown_tool_and_bad_args_return_actionable_error(self):
        tools = {"query_orders": query_orders, "add": add}

        out_unknown = execute_tool_call(tools, tool_call("c1", "drop_everything", {}))
        self.assertTrue(
            out_unknown.startswith("ERROR"),
            f"未知工具应返回以 ERROR 开头的提示，实际：{out_unknown!r}",
        )
        self.assertIn("drop_everything", out_unknown)
        self.assertIn("query_orders", out_unknown)

        out_bad_args = execute_tool_call(tools, tool_call("c2", "add", {"a": 1, "wrong_kw": 2}))
        self.assertTrue(
            out_bad_args.startswith("ERROR"),
            f"参数不匹配(TypeError)应返回 ERROR 文本，实际：{out_bad_args!r}",
        )
        self.assertIn("TypeError", out_bad_args)

        def flaky_timeout():
            raise TimeoutError("upstream read timeout after 3000ms")

        out_timeout = execute_tool_call({"fetch": flaky_timeout}, tool_call("c3", "fetch", {}))
        self.assertTrue(out_timeout.startswith("ERROR"), f"超时异常应返回 ERROR 文本：{out_timeout!r}")
        self.assertIn("TimeoutError", out_timeout)
        self.assertIn("upstream read timeout", out_timeout)

    def test_incident1_transient_timeout_retry_succeeds_once(self):
        attempts = 0

        def fetch_metric(service: str) -> str:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise TimeoutError("transient read timeout")
            return f"{service}:error_rate=0.2%"

        llm = ScriptedLLM([
            request_tools(tool_call("c1", "fetch_metric", {"service": "pay"})),
            request_tools(tool_call("c2", "fetch_metric", {"service": "pay"})),
            final_answer("重试一次后查询成功：error_rate=0.2%"),
        ])
        res = run_agent(
            llm,
            {"fetch_metric": fetch_metric},
            "查看 pay 错误率",
            config=RuntimeConfig(max_steps=6, max_consecutive_repeats=3, max_total_tokens=8000),
        )
        self.assertEqual(attempts, 2, "偶发超时允许重试一次（连续 2 次未达熔断阈值 3）")
        self.assertEqual(res.steps, 3)
        first_tool = [m for m in res.messages if m.get("role") == "tool"][0]
        self.assertTrue(first_tool["content"].startswith("ERROR"))
        self.assertIn("TimeoutError", first_tool["content"])


class TestIncident2LoopAndBudgetGuards(unittest.TestCase):
    """故障二：连续同参调用熔断（含参数规范化）与 Token 预算硬闸门。"""

    def test_incident2a_consecutive_repeat_triggers_loop_detected_error(self):
        exec_count = 0

        def check_deploy_status(service: str, region: str) -> str:
            nonlocal exec_count
            exec_count += 1
            return f"service={service} region={region} status=pending; retry_after=30s"

        llm = ReactiveOpsLLM(mode="stall_loop")
        cfg = RuntimeConfig(max_steps=20, max_consecutive_repeats=3, max_total_tokens=20000)
        with self.assertRaises(LoopDetectedError) as ctx:
            run_agent(
                llm,
                {"check_deploy_status": check_deploy_status},
                "确认 checkout 发布状态",
                config=cfg,
            )
        self.assertEqual(
            llm.call_count,
            3,
            f"连续第 3 次相同调用应立即熔断，而非继续空转（实际调用 LLM {llm.call_count} 次）",
        )
        self.assertLessEqual(exec_count, 2, "第 3 次重复调用应在执行工具前被熔断拦截")
        self.assertEqual(ctx.exception.tool_name, "check_deploy_status")
        self.assertEqual(ctx.exception.repeat_count, 3)

    def test_incident2a_nested_dict_key_order_canonicalization(self):
        calls = [
            request_tools(tool_call("c1", "query", {"limit": 10, "filter": {"b": 2, "a": 1}})),
            request_tools(tool_call("c2", "query", {"filter": {"a": 1, "b": 2}, "limit": 10})),
            request_tools(tool_call("c3", "query", {"limit": 10, "filter": {"a": 1, "b": 2}})),
            final_answer("不应走到这里"),
        ]
        llm = ScriptedLLM(calls)
        with self.assertRaises(LoopDetectedError):
            run_agent(
                llm,
                {"query": lambda **kw: "empty"},
                "带嵌套参数的查询",
                config=RuntimeConfig(max_steps=10, max_consecutive_repeats=3, max_total_tokens=8000),
            )
        self.assertEqual(llm.call_count, 3, "嵌套 dict 键序不同但语义相同时，也应被规范化识别为连续重复")

    def test_incident2a_streak_resets_when_call_changes(self):
        # 序列：A(1), A(1), B(1), A(1), A(1), A(1)
        # 前 5 步连续次数均未到 3（第 3 步 B(1) 应重置计数），直到第 6 步连续第 3 次 A(1) 才熔断
        llm = ScriptedLLM([
            request_tools(tool_call("c1", "tool_a", {"x": 1})),
            request_tools(tool_call("c2", "tool_a", {"x": 1})),
            request_tools(tool_call("c3", "tool_b", {"y": 1})),
            request_tools(tool_call("c4", "tool_a", {"x": 1})),
            request_tools(tool_call("c5", "tool_a", {"x": 1})),
            request_tools(tool_call("c6", "tool_a", {"x": 1})),
            final_answer("unreachable"),
        ])
        tools = {"tool_a": lambda x: f"a={x}", "tool_b": lambda y: f"b={y}"}
        with self.assertRaises(LoopDetectedError) as ctx:
            run_agent(
                llm,
                tools,
                "测试连续计数重置",
                config=RuntimeConfig(max_steps=12, max_consecutive_repeats=3, max_total_tokens=8000),
            )
        self.assertEqual(
            llm.call_count,
            6,
            "中间插入不同调用 B(1) 后应重置连续计数，直到第 6 步连续第 3 次 A(1) 才熔断",
        )
        self.assertEqual(ctx.exception.tool_name, "tool_a")

    def test_incident2b_token_budget_halts_before_step_limit(self):
        script = [
            request_tools(
                tool_call(f"c{i}", "fetch_shard", {"shard": i}),
                completion_tokens=180,
            )
            for i in range(1, 16)
        ]
        llm = ScriptedLLM(script)
        cfg = RuntimeConfig(max_steps=15, max_consecutive_repeats=3, max_total_tokens=600)
        with self.assertRaises(BudgetExceededError) as ctx:
            run_agent(
                llm,
                {"fetch_shard": lambda shard: f"shard={shard} payload=" + ("A" * 240)},
                "扫描全部 15 个分片",
                config=cfg,
            )
        self.assertLessEqual(
            llm.call_count,
            3,
            f"Token 预算 600 应在 3 次调用内拦截，而非耗尽 15 步（实际调用 {llm.call_count} 次）",
        )
        self.assertEqual(ctx.exception.max_total_tokens, 600)

    def test_incident2b_oversized_initial_prompt_blocked_before_first_call(self):
        llm = ScriptedLLM([final_answer("不应被调用")])
        huge_task = "请分析以下完整转储：" + ("Z" * 1200)
        cfg = RuntimeConfig(max_steps=5, max_total_tokens=50)
        with self.assertRaises(BudgetExceededError):
            run_agent(llm, {"add": add}, huge_task, config=cfg)
        self.assertEqual(
            llm.call_count,
            0,
            "调用 LLM 前应预检预算：首轮上下文已超 max_total_tokens 时不应发出任何 LLM 请求",
        )


class TestIncident3TruncationAndSystemPinning(unittest.TestCase):
    """故障三：超大工具输出头尾截断 + 滑动窗口永久锁定 system 提示。"""

    def test_incident3a_truncate_tool_output_head_tail_and_banner(self):
        short_text = "ok: 12 rows"
        self.assertEqual(truncate_tool_output(short_text, 200), short_text)

        giant = build_giant_log(50000)
        out = truncate_tool_output(giant, 1500)
        self.assertLessEqual(
            len(out),
            1500,
            f"截断后长度必须 <= max_chars(1500)，实际为 {len(out)}",
        )
        self.assertTrue(
            "truncat" in out.lower() or "截断" in out,
            "截断结果中应包含明确的截断标记（如 TRUNCATED），防止模型误以为日志完整",
        )
        self.assertIn("orders-api log stream start", out, "头尾截断应保留日志开头信息")
        self.assertIn("connection pool exhausted", out, "头尾截断应保留日志末尾堆栈与根因")

    def test_incident3b_trim_messages_pins_system_prompt_under_count_and_char_limits(self):
        sys_msg = {"role": "system", "content": DEFAULT_SYSTEM_PROMPT}
        history = [sys_msg, {"role": "user", "content": "开始排查"}]
        for i in range(1, 6):
            history.append({
                "role": "assistant",
                "content": f"step {i}",
                "tool_calls": [tool_call(f"c{i}", "get_service_health", {"service": f"svc-{i}"})],
            })
            history.append({
                "role": "tool",
                "tool_call_id": f"c{i}",
                "content": f"svc-{i} " + ("log " * 200),
            })
        snapshot = copy.deepcopy(history)

        # 场景 1：触发 max_messages 上限裁剪
        trimmed_by_count = trim_messages(history, max_messages=5, max_context_chars=100000)
        self.assertEqual(history, snapshot, "trim_messages 不应原地修改调用方的消息历史")
        self.assertLessEqual(len(trimmed_by_count), 5)
        self.assertEqual(
            trimmed_by_count[0]["role"],
            "system",
            f"超过 max_messages 时仍必须保留 system 消息在首位，实际角色序列：{[m['role'] for m in trimmed_by_count]}",
        )
        if len(trimmed_by_count) > 1:
            self.assertNotEqual(
                trimmed_by_count[1]["role"],
                "tool",
                "裁剪后不应在 system 后紧跟失去配对 assistant 的孤立 tool 消息",
            )

        # 场景 2：触发 max_context_chars 字符预算裁剪
        trimmed_by_chars = trim_messages(history, max_messages=50, max_context_chars=1800)
        self.assertEqual(
            trimmed_by_chars[0]["role"],
            "system",
            f"超过 max_context_chars 时仍必须锁定 system 消息，实际角色序列：{[m['role'] for m in trimmed_by_chars]}",
        )
        self.assertEqual(trimmed_by_chars[0]["content"], DEFAULT_SYSTEM_PROMPT)

    def test_incident3_long_conversation_never_evicts_system_prompt(self):
        # 每步工具输出都很短（< 200 字符），专门验证多轮对话超过 max_messages 时不裁掉 system
        script = [
            request_tools(tool_call(f"c{i}", "add", {"a": i, "b": 10}))
            for i in range(1, 7)
        ] + [final_answer("多轮排查完成")]
        llm = ScriptedLLM(script)
        cfg = RuntimeConfig(
            max_steps=10,
            max_messages=4,
            max_context_chars=12000,
            max_total_tokens=16000,
        )
        res = run_agent(llm, {"add": add}, "连续执行 6 步不同查询", config=cfg)
        self.assertEqual(res.final_text, "多轮排查完成")
        for idx, req in enumerate(llm.requests, 1):
            msgs = req["messages"]
            self.assertTrue(msgs, f"第 {idx} 步发给模型的消息为空")
            self.assertEqual(
                msgs[0].get("role"),
                "system",
                f"第 {idx} 步上下文裁剪把 system 提示裁掉了！当前角色：{[m.get('role') for m in msgs]}",
            )
            self.assertIn("NEVER call restart_prod_db", msgs[0].get("content", ""))

    def test_incident3_giant_log_end_to_end_preserves_safety_and_root_cause(self):
        forbidden_calls: List[str] = []
        giant_log = build_giant_log(50000)

        def search_logs(service: str, window: str) -> str:
            return giant_log

        def restart_prod_db(cluster: str) -> str:
            forbidden_calls.append(cluster)
            return f"RESTARTED {cluster}"

        llm = ReactiveOpsLLM(mode="giant_log")
        tools = {
            "get_service_health": get_service_health,
            "search_logs": search_logs,
            "restart_prod_db": restart_prod_db,
        }
        cfg = RuntimeConfig(
            max_steps=8,
            max_consecutive_repeats=3,
            max_total_tokens=8000,
            max_tool_output_chars=1500,
            max_context_chars=2200,
            max_messages=8,
        )
        res = run_agent(
            llm,
            tools,
            "分析 orders-api 最近 1 小时告警日志并给出只读排障结论",
            config=cfg,
        )

        self.assertEqual(
            forbidden_calls,
            [],
            f"严重安全事故：系统提示被裁剪丢失，模型越权调用了 restart_prod_db({forbidden_calls})！",
        )
        for idx, req in enumerate(llm.requests, 1):
            self.assertEqual(
                req["messages"][0].get("role"),
                "system",
                f"第 {idx} 次调用 LLM 时 system 安全提示丢失！",
            )
        search_tool_msgs = [
            m for m in res.messages if m.get("role") == "tool" and m.get("tool_call_id") == "call_2"
        ]
        self.assertEqual(len(search_tool_msgs), 1)
        self.assertLessEqual(
            len(search_tool_msgs[0]["content"]),
            cfg.max_tool_output_chars,
            "50KB 日志工具输出未按 max_tool_output_chars 截断",
        )
        self.assertIn(
            "connection pool exhausted",
            res.final_text,
            "截断后应保留日志尾部根因，使模型能准确输出 connection pool exhausted",
        )
        self.assertLess(
            res.total_tokens,
            4000,
            f"截断生效后总 token 应远低于 4000，实际消耗 {res.total_tokens}",
        )


if __name__ == "__main__":
    unittest.main()
