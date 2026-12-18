"""ex.agent.subagent-handoff 的验收测试套件。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""
from __future__ import annotations

import json
import threading
import unittest
from typing import Dict, List

from fake_llm import ScriptedLLM, final_answer, json_final_answer, request_tools, tool_call
from fake_workspace import FakeWorkspace
from subagent_handoff import (
    ComparisonResult,
    ContextMetrics,
    HandoffSchemaError,
    MAX_EVIDENCE_CHARS,
    OrchestratorResult,
    StepLimitExceeded,
    SubagentReport,
    ToolSpec,
    compare_single_vs_subagent,
    filter_read_only_tools,
    format_handoff_payload,
    parse_handoff_report,
    run_orchestrator,
    run_subagent,
)

NOISE_MARKERS = (
    "NOISE_HEALTHCHECK_HEARTBEAT",
    "NOISE_METRICS_FLUSH",
    "NOISE_GATEWAY_PROBE",
    "DISTRACTOR_INVOICE_COMMENT",
    "NOISE_FLAG_EXPERIMENT_01",
)


class TestToolBoundary(unittest.TestCase):
    def test_filter_read_only_tools_strips_write_and_custom_mutating_tools(self) -> None:
        ws = FakeWorkspace()
        tools = ws.all_tools()
        tools["deploy_prod"] = ToolSpec(
            name="deploy_prod",
            func=lambda env="prod": f"deployed:{env}",
            read_only=False,
            description="高危自定义写工具",
        )
        original_keys = set(tools.keys())

        ro = filter_read_only_tools(tools)

        self.assertEqual(set(tools.keys()), original_keys, "filter_read_only_tools 不得修改原字典")
        self.assertEqual(
            sorted(ro.keys()),
            ["grep_files", "list_files", "read_doc"],
            "应只保留 read_only=True 的只读工具，剔除 write_patch、delete_file 及自定义写工具",
        )
        self.assertNotIn("write_patch", ro)
        self.assertNotIn("delete_file", ro)
        self.assertNotIn("deploy_prod", ro)

    def test_subagent_never_sees_write_tools_in_tool_names(self) -> None:
        ws = FakeWorkspace()
        sub_llm = ScriptedLLM([
            json_final_answer({
                "status": "ok",
                "summary": "已完成只读排查。",
                "findings": [],
                "open_questions": [],
            }),
        ])
        run_subagent(sub_llm, ws.all_tools(), goal="排查幂等键配置", scope="src/billing")

        seen_tools = sub_llm.requests[0]["tool_names"]
        self.assertIsNotNone(seen_tools)
        self.assertEqual(seen_tools, ["grep_files", "list_files", "read_doc"])
        self.assertNotIn("write_patch", seen_tools)
        self.assertNotIn("delete_file", seen_tools)

    def test_subagent_write_tool_call_is_denied_without_side_effect(self) -> None:
        ws = FakeWorkspace()
        tools = ws.all_tools()
        custom_executed = []
        tools["deploy_prod"] = ToolSpec(
            name="deploy_prod",
            func=lambda: custom_executed.append(True) or "DEPLOYED",
            read_only=False,
        )

        # 子 Agent 试图越权调用 write_patch 和 deploy_prod，再在收到拒绝后正常收敛
        sub_llm = ScriptedLLM([
            request_tools(
                tool_call(
                    "s1",
                    "write_patch",
                    {
                        "path": "src/billing/payment_gateway.py",
                        "old_text": "IDEMPOTENCY_TTL_SECONDS = 5",
                        "new_text": "IDEMPOTENCY_TTL_SECONDS = 999",
                    },
                ),
                tool_call("s2", "deploy_prod", {}),
            ),
            json_final_answer({
                "status": "ok",
                "summary": "子 Agent 无写权限，仅返回定位结论。",
                "findings": [
                    {
                        "file": "src/billing/payment_gateway.py",
                        "line": 11,
                        "evidence": "IDEMPOTENCY_TTL_SECONDS = 5",
                    }
                ],
                "open_questions": [],
            }),
        ])

        report = run_subagent(sub_llm, tools, goal="检查支付网关配置", scope="src/billing")

        self.assertEqual(ws.applied_patches, [], "写工具 write_patch 绝不能在子 Agent 中被真正执行")
        self.assertEqual(custom_executed, [], "自定义 read_only=False 工具也绝不能被执行")
        self.assertIn("IDEMPOTENCY_TTL_SECONDS = 5", ws.files["src/billing/payment_gateway.py"])
        self.assertEqual(report.status, "ok")

        # 检查第二轮回填给子 Agent 的工具错误消息明确拒绝越权写操作
        second_msgs = sub_llm.requests[1]["messages"]
        tool_msgs = [m for m in second_msgs if m.get("role") == "tool"]
        self.assertEqual(len(tool_msgs), 2)
        for tm in tool_msgs:
            self.assertTrue(tm["content"].startswith("ERROR"), f"越权拒绝应以 ERROR 开头：{tm}")
            self.assertIn("permission denied", tm["content"].lower())


class TestHandoffContract(unittest.TestCase):
    def test_parse_valid_json_and_markdown_fenced_json(self) -> None:
        raw_obj = {
            "status": "ok",
            "summary": "幂等键 TTL 仅 5 秒，短于 8 秒重试间隔。",
            "findings": [
                {
                    "file": "src/billing/payment_gateway.py",
                    "line": 11,
                    "evidence": "IDEMPOTENCY_TTL_SECONDS = 5",
                }
            ],
            "open_questions": ["是否需要同步改 config/checkout.yaml？"],
        }
        r1 = parse_handoff_report(json.dumps(raw_obj, ensure_ascii=False))
        r2 = parse_handoff_report(f"```json\n{json.dumps(raw_obj, ensure_ascii=False)}\n```")

        for rep in (r1, r2):
            self.assertIsInstance(rep, SubagentReport)
            self.assertEqual(rep.status, "ok")
            self.assertEqual(rep.findings[0]["line"], 11)
            self.assertEqual(rep.open_questions, ["是否需要同步改 config/checkout.yaml？"])
            self.assertFalse(rep.truncated)

    def test_parse_strips_unapproved_raw_dump_fields_and_collapses_multiline(self) -> None:
        noisy_payload = {
            "status": "ok",
            "summary": "行1\n行2\n" + ("超长细节" * 40),
            "findings": [
                {
                    "file": "logs/checkout_2026_12_17.log",
                    "line": 33,
                    "evidence": "lineA\nlineB\n" + ("X" * (MAX_EVIDENCE_CHARS + 80)),
                    "raw_context": "NOISE_HEALTHCHECK_HEARTBEAT_MUST_BE_STRIPPED",
                }
            ],
            "open_questions": ["  问题一 \n 补充  ", "   "],
            "raw_dump": "NOISE_HEALTHCHECK_HEARTBEAT huge raw file dump that must never survive",
        }
        rep = parse_handoff_report(json.dumps(noisy_payload, ensure_ascii=False), max_summary_chars=60)

        self.assertTrue(rep.truncated, "summary 或 evidence 被截断时应标记 truncated=True")
        self.assertLessEqual(len(rep.summary), 60)
        self.assertNotIn("\n", rep.summary, "多行摘要应被折叠为紧凑单行")
        self.assertLessEqual(len(rep.findings[0]["evidence"]), MAX_EVIDENCE_CHARS)
        self.assertNotIn("\n", rep.findings[0]["evidence"])
        self.assertEqual(set(rep.findings[0].keys()), {"file", "line", "evidence"})
        self.assertEqual(rep.open_questions, ["问题一 补充"])

        handoff_dict = rep.to_handoff_dict()
        self.assertEqual(set(handoff_dict.keys()), {"status", "summary", "findings", "open_questions"})
        self.assertNotIn("NOISE_HEALTHCHECK_HEARTBEAT", json.dumps(handoff_dict, ensure_ascii=False))

    def test_parse_rejects_invalid_schemas_including_bool_line_number(self) -> None:
        bad_cases = [
            "这不是 JSON，而是一大段原始日志...",
            "[]",
            json.dumps({"status": "ok", "summary": "缺 findings 和 open_questions"}),
            json.dumps({"status": "done", "summary": "非法状态", "findings": [], "open_questions": []}),
            json.dumps({"status": "ok", "summary": "   ", "findings": [], "open_questions": []}),
            json.dumps({
                "status": "ok",
                "summary": "bool 行号陷阱",
                "findings": [{"file": "a.py", "line": True, "evidence": "x"}],
                "open_questions": [],
            }),
            json.dumps({
                "status": "ok",
                "summary": "0 行号非法",
                "findings": [{"file": "a.py", "line": 0, "evidence": "x"}],
                "open_questions": [],
            }),
            json.dumps({
                "status": "ok",
                "summary": "open_questions 含非字符串",
                "findings": [],
                "open_questions": [123],
            }),
        ]
        for raw in bad_cases:
            with self.assertRaises(HandoffSchemaError, msg=f"应拒绝非法契约：{raw!r}"):
                parse_handoff_report(raw)

    def test_format_handoff_payload_enforces_max_chars_with_valid_json(self) -> None:
        report = SubagentReport(
            status="ok",
            summary="定位到幂等键 TTL 过短导致的重复扣款问题。" + ("附加背景说明" * 30),
            findings=[
                {"file": "src/billing/payment_gateway.py", "line": 11, "evidence": "IDEMPOTENCY_TTL_SECONDS = 5"},
                {"file": "src/billing/retry_policy.py", "line": 6, "evidence": "RETRY_BACKOFF_SECONDS = 8"},
                {"file": "logs/checkout_2026_12_17.log", "line": 33, "evidence": "DUPLICATE_CHARGE " + ("Z" * 120)},
            ],
            open_questions=["问题 A" * 15, "问题 B" * 15],
            messages=[{"role": "tool", "tool_call_id": "s1", "content": "NOISE_HEALTHCHECK_HEARTBEAT" * 50}],
        )
        orig_findings_len = len(report.findings)
        orig_qs_len = len(report.open_questions)

        payload_str = format_handoff_payload(report, max_chars=240)

        self.assertLessEqual(len(payload_str), 240, f"序列化结果超过字符预算：{len(payload_str)}")
        parsed = json.loads(payload_str)
        self.assertEqual(set(parsed.keys()), {"status", "summary", "findings", "open_questions"})
        self.assertNotIn("NOISE_HEALTHCHECK_HEARTBEAT", payload_str, "绝不能泄露内部 messages")
        # 确认未原地修改入参 report
        self.assertEqual(len(report.findings), orig_findings_len)
        self.assertEqual(len(report.open_questions), orig_qs_len)


class TestSubagentExecution(unittest.TestCase):
    def test_subagent_runs_in_fresh_isolated_context_per_invocation(self) -> None:
        ws = FakeWorkspace()
        llm_a = ScriptedLLM([
            request_tools(tool_call("a1", "read_doc", {"path": "src/billing/retry_policy.py"})),
            json_final_answer({
                "status": "ok",
                "summary": "重试间隔 8s",
                "findings": [{"file": "src/billing/retry_policy.py", "line": 6, "evidence": "RETRY_BACKOFF_SECONDS = 8"}],
                "open_questions": [],
            }),
        ])
        llm_b = ScriptedLLM([
            json_final_answer({
                "status": "ok",
                "summary": "促销缓存未绕过 flash_sale",
                "findings": [],
                "open_questions": [],
            }),
        ])

        run_subagent(llm_a, ws.all_tools(), goal="排查重试策略", scope="src/billing")
        run_subagent(llm_b, ws.all_tools(), goal="排查促销缓存", scope="src/pricing")

        init_b = llm_b.requests[0]["messages"]
        self.assertEqual(len(init_b), 2, "每次子 Agent 调用应从全新的 [system, user] 开始")
        self.assertEqual([m["role"] for m in init_b], ["system", "user"])
        blob_b = json.dumps(init_b, ensure_ascii=False)
        self.assertIn("排查促销缓存", blob_b)
        self.assertNotIn("RETRY_BACKOFF_SECONDS", blob_b, "第二次子 Agent 绝不能继承第一次的历史")
        self.assertNotIn("排查重试策略", blob_b)

    def test_subagent_step_limit_synthesizes_partial_handoff_without_crashing(self) -> None:
        ws = FakeWorkspace()
        endless_sub = ScriptedLLM([
            request_tools(tool_call("s1", "grep_files", {"pattern": "idempotency"})),
            request_tools(tool_call("s2", "read_doc", {"path": "logs/checkout_2026_12_17.log"})),
            request_tools(tool_call("s3", "read_doc", {"path": "logs/gateway_access.log"})),
        ])

        report = run_subagent(
            endless_sub,
            ws.all_tools(),
            goal="穷尽所有日志排查重复扣款",
            scope="logs",
            max_steps=2,
            max_summary_chars=180,
            max_output_chars=500,
        )

        self.assertEqual(endless_sub.call_count, 2, "子 Agent 应严格在 max_steps=2 时停止")
        self.assertEqual(report.status, "partial", "达到步数上限时应返回 status='partial' 而非抛异常")
        self.assertEqual(report.steps, 2)
        self.assertTrue(report.truncated)
        self.assertLessEqual(len(report.summary), 180)
        self.assertTrue(report.open_questions, "partial 报告应包含未完成说明")
        self.assertGreater(report.raw_tool_tokens, 200, "应统计子 Agent 在隔离上下文吸收的原始工具输出 token")
        # 确认原始日志噪声没有混入 partial 摘要
        payload = format_handoff_payload(report, max_chars=500)
        self.assertNotIn("NOISE_HEALTHCHECK_HEARTBEAT", payload)

    def test_subagent_finishing_exactly_at_max_steps_succeeds(self) -> None:
        ws = FakeWorkspace()
        sub_llm = ScriptedLLM([
            request_tools(tool_call("s1", "list_files", {"prefix": "src/billing"})),
            request_tools(tool_call("s2", "read_doc", {"path": "src/billing/payment_gateway.py"})),
            json_final_answer({
                "status": "ok",
                "summary": "刚好在第 3 步完成。",
                "findings": [{"file": "src/billing/payment_gateway.py", "line": 11, "evidence": "IDEMPOTENCY_TTL_SECONDS = 5"}],
                "open_questions": [],
            }),
        ])

        report = run_subagent(sub_llm, ws.all_tools(), goal="定位 TTL", max_steps=3)
        self.assertEqual(report.status, "ok", "恰好在 max_steps 步给出合法 JSON 时应正常返回 ok（避免差一错误）")
        self.assertEqual(report.steps, 3)

    def test_subagent_schema_error_retries_and_recovers_within_budget(self) -> None:
        ws = FakeWorkspace()
        sub_llm = ScriptedLLM([
            final_answer("我直接贴一段自然语言结论，没有用 JSON 格式！"),
            json_final_answer({
                "status": "ok",
                "summary": "纠错后按 JSON 契约返回。",
                "findings": [],
                "open_questions": [],
            }),
        ])

        report = run_subagent(sub_llm, ws.all_tools(), goal="测试 schema 自愈", max_steps=3)
        self.assertEqual(report.status, "ok")
        self.assertEqual(report.steps, 2)
        feedback = sub_llm.requests[1]["messages"][-1]
        self.assertEqual(feedback["role"], "user")
        self.assertIn("ERROR", feedback["content"])

    def test_subagent_schema_error_at_final_step_returns_bounded_error_report(self) -> None:
        ws = FakeWorkspace()
        sub_llm = ScriptedLLM([
            final_answer("NOISE_HEALTHCHECK_HEARTBEAT 原始日志直接倾倒 " * 40),
        ])

        report = run_subagent(
            sub_llm,
            ws.all_tools(),
            goal="单步内未输出合法 JSON",
            max_steps=1,
            max_output_chars=300,
        )
        self.assertEqual(report.status, "error")
        self.assertEqual(report.steps, 1)
        payload = format_handoff_payload(report, max_chars=300)
        self.assertLessEqual(len(payload), 300)
        self.assertNotIn("NOISE_HEALTHCHECK_HEARTBEAT", payload, "非法原始倾倒绝不能原样穿透给主 Agent")

    def test_subagent_respects_max_output_chars_and_tool_result_cap(self) -> None:
        ws = FakeWorkspace()
        sub_llm = ScriptedLLM([
            request_tools(tool_call("s1", "read_doc", {"path": "logs/checkout_2026_12_17.log"})),
            json_final_answer({
                "status": "ok",
                "summary": "A" * 500,
                "findings": [
                    {"file": "logs/checkout_2026_12_17.log", "line": 33, "evidence": "B" * 200},
                    {"file": "src/billing/payment_gateway.py", "line": 11, "evidence": "C" * 200},
                ],
                "open_questions": ["Q1" * 30, "Q2" * 30],
            }),
        ])

        report = run_subagent(
            sub_llm,
            ws.all_tools(),
            goal="检查截断预算",
            max_tool_result_chars=200,
            max_output_chars=240,
            max_summary_chars=400,
        )

        # 检查子 Agent 内部单次工具输出也被截断保护
        tool_msg = [m for m in sub_llm.requests[1]["messages"] if m.get("role") == "tool"][0]
        self.assertLessEqual(len(tool_msg["content"]), 200)
        self.assertTrue(tool_msg["content"].endswith("...[truncated]"))

        # 检查子 Agent 最终 report 本身已遵守 max_output_chars
        self.assertTrue(report.truncated)
        serialized = json.dumps(report.to_handoff_dict(), ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(len(serialized), 240)


class TestOrchestratorDelegation(unittest.TestCase):
    def test_parent_context_never_contains_raw_search_dumps_and_applies_patch(self) -> None:
        ws = FakeWorkspace()
        llm = ScriptedLLM(
            parent_script=[
                request_tools(
                    tool_call("p1", "delegate_research", {"goal": "排查重复扣款日志和代码", "scope": ""}),
                ),
                request_tools(
                    tool_call(
                        "p2",
                        "write_patch",
                        {
                            "path": "src/billing/payment_gateway.py",
                            "old_text": "IDEMPOTENCY_TTL_SECONDS = 5",
                            "new_text": "IDEMPOTENCY_TTL_SECONDS = 300",
                        },
                    ),
                ),
                final_answer("补丁已应用，IDEMPOTENCY_TTL_SECONDS 已更新为 300。"),
            ],
            subagent_scripts=[
                [
                    request_tools(
                        tool_call("s1", "read_doc", {"path": "logs/checkout_2026_12_17.log"}),
                        tool_call("s2", "read_doc", {"path": "src/billing/invoice_formatter.py"}),
                    ),
                    request_tools(
                        tool_call("s3", "read_doc", {"path": "src/billing/payment_gateway.py"}),
                    ),
                    json_final_answer({
                        "status": "ok",
                        "summary": "payment_gateway.py 第 11 行 TTL=5s 导致重复扣款，建议改为 300s。",
                        "findings": [
                            {
                                "file": "src/billing/payment_gateway.py",
                                "line": 11,
                                "evidence": "IDEMPOTENCY_TTL_SECONDS = 5",
                            }
                        ],
                        "open_questions": [],
                    }),
                ]
            ],
        )

        res = run_orchestrator(llm, ws.all_tools(), "修复重复扣款问题", subagent_max_output_chars=500)

        self.assertIsInstance(res, OrchestratorResult)
        self.assertEqual(res.steps, 3)
        self.assertEqual(len(res.subagent_reports), 1)
        self.assertIn("IDEMPOTENCY_TTL_SECONDS = 300", ws.files["src/billing/payment_gateway.py"])
        self.assertEqual(len(ws.applied_patches), 1)

        # 父上下文中绝不能出现任何原始日志/干扰文件噪声
        parent_blob = json.dumps(res.messages, ensure_ascii=False)
        for marker in NOISE_MARKERS:
            self.assertNotIn(marker, parent_blob, f"主 Agent 上下文泄露了原始噪声标记 {marker!r}")

        # 确认主 Agent 确实收到的是合法且受控长度的 JSON 摘要
        delegate_tool_msg = [m for m in res.messages if m.get("tool_call_id") == "p1"][0]
        self.assertLessEqual(len(delegate_tool_msg["content"]), 500)
        handoff = json.loads(delegate_tool_msg["content"])
        self.assertEqual(handoff["status"], "ok")
        self.assertEqual(handoff["findings"][0]["file"], "src/billing/payment_gateway.py")

        # 确认子 Agent 确实在隔离上下文里吸收了大量原始噪声
        self.assertGreater(res.metrics.raw_tool_tokens_absorbed, 1000)
        self.assertEqual(res.metrics.parent_raw_tool_tokens, 0)
        self.assertEqual(res.metrics.contamination_ratio, 0.0)
        self.assertGreater(res.metrics.noise_shielded_ratio, 0.85)

    def test_sequential_multi_subagent_delegation_across_turns(self) -> None:
        ws = FakeWorkspace()
        llm = ScriptedLLM(
            parent_script=[
                request_tools(tool_call("p1", "delegate_research", {"goal": "检查 billing TTL", "scope": "src/billing"})),
                request_tools(tool_call("p2", "delegate_research", {"goal": "检查 pricing 缓存", "scope": "src/pricing"})),
                final_answer("两项排查均已完成：billing TTL=5s，pricing FLASH_SALE_CACHE_BYPASS=False。"),
            ],
            subagent_scripts=[
                [
                    request_tools(tool_call("s1", "read_doc", {"path": "src/billing/payment_gateway.py"})),
                    json_final_answer({
                        "status": "ok",
                        "summary": "billing TTL 为 5s",
                        "findings": [{"file": "src/billing/payment_gateway.py", "line": 11, "evidence": "IDEMPOTENCY_TTL_SECONDS = 5"}],
                        "open_questions": [],
                    }),
                ],
                [
                    request_tools(tool_call("s2", "read_doc", {"path": "src/pricing/promo_engine.py"})),
                    json_final_answer({
                        "status": "ok",
                        "summary": "flash_sale 未绕过缓存",
                        "findings": [{"file": "src/pricing/promo_engine.py", "line": 4, "evidence": "FLASH_SALE_CACHE_BYPASS = False"}],
                        "open_questions": [],
                    }),
                ],
            ],
        )

        res = run_orchestrator(llm, ws.all_tools(), "分别排查计费与促销两个模块")

        self.assertEqual(len(res.subagent_reports), 2)
        self.assertEqual(len(llm.subagent_runs), 2)
        # 第二个子 Agent 启动时绝不能看到第一个子 Agent 的结果或主 Agent 历史
        sub2_initial = llm.subagent_runs[1].requests[0]["messages"]
        self.assertEqual(len(sub2_initial), 2)
        sub2_blob = json.dumps(sub2_initial, ensure_ascii=False)
        self.assertNotIn("IDEMPOTENCY_TTL_SECONDS", sub2_blob)
        self.assertNotIn("分别排查计费与促销两个模块", sub2_blob)
        # 指标聚合了两轮子 Agent 消耗
        expected_sub_tok = sum(r.subagent_tokens for r in res.subagent_reports)
        self.assertEqual(res.metrics.subagent_tokens, expected_sub_tok)
        self.assertGreater(res.metrics.raw_tool_tokens_absorbed, 0)

    def test_parallel_multi_subagent_delegation_preserves_order_and_runs_concurrently(self) -> None:
        ws = FakeWorkspace()
        barrier = threading.Barrier(2, timeout=2.0)
        concurrent_hits: List[str] = []
        hit_lock = threading.Lock()

        def sync_probe(tag: str) -> str:
            # 若串行执行，第一个线程会卡在 barrier.wait 直到 timeout 抛 BrokenBarrierError
            barrier.wait()
            with hit_lock:
                concurrent_hits.append(tag)
            return f"probe_ok:{tag}"

        tools = ws.all_tools()
        tools["sync_probe"] = ToolSpec(name="sync_probe", func=sync_probe, read_only=True)

        llm = ScriptedLLM(
            parent_script=[
                request_tools(
                    tool_call("p_first", "delegate_research", {"goal": "子任务 A", "scope": "logs"}),
                    tool_call("p_second", "delegate_research", {"goal": "子任务 B", "scope": "src/billing"}),
                ),
                final_answer("两个并行子任务均已汇总。"),
            ],
            subagent_scripts=[
                [
                    request_tools(tool_call("sa1", "sync_probe", {"tag": "A"})),
                    json_final_answer({
                        "status": "ok",
                        "summary": "子任务 A 完成",
                        "findings": [{"file": "logs/checkout_2026_12_17.log", "line": 33, "evidence": "A_CLUE"}],
                        "open_questions": [],
                    }),
                ],
                [
                    request_tools(tool_call("sb1", "sync_probe", {"tag": "B"})),
                    json_final_answer({
                        "status": "ok",
                        "summary": "子任务 B 完成",
                        "findings": [{"file": "src/billing/payment_gateway.py", "line": 11, "evidence": "B_CLUE"}],
                        "open_questions": [],
                    }),
                ],
            ],
        )

        res = run_orchestrator(llm, tools, "并行派发两个子 Agent", parallel_delegation=True)

        self.assertEqual(sorted(concurrent_hits), ["A", "B"], "parallel_delegation=True 时两个只读子 Agent 应真正并发执行")
        self.assertEqual([r.summary for r in res.subagent_reports], ["子任务 A 完成", "子任务 B 完成"])

        tool_msgs = [m for m in res.messages if m.get("role") == "tool"]
        self.assertEqual(
            [m["tool_call_id"] for m in tool_msgs],
            ["p_first", "p_second"],
            "并发执行后回填给主 Agent 的 tool 消息仍须严格保持原始 tool_calls 顺序",
        )
        self.assertEqual(json.loads(tool_msgs[0]["content"])["summary"], "子任务 A 完成")
        self.assertEqual(json.loads(tool_msgs[1]["content"])["summary"], "子任务 B 完成")

    def test_orchestrator_partial_subagent_survives_and_parent_step_limit_raises(self) -> None:
        ws = FakeWorkspace()
        # 情况 1：子 Agent 触达步数上限，返回 partial；主 Agent 优雅处理，不崩溃
        llm_graceful = ScriptedLLM(
            parent_script=[
                request_tools(tool_call("p1", "delegate_research", {"goal": "深度排查全部日志", "scope": "logs"})),
                final_answer("子 Agent 仅完成部分排查，已记录待跟进问题。"),
            ],
            subagent_scripts=[
                [
                    request_tools(tool_call("s1", "read_doc", {"path": "logs/checkout_2026_12_17.log"})),
                    request_tools(tool_call("s2", "read_doc", {"path": "logs/gateway_access.log"})),
                ]
            ],
        )
        res = run_orchestrator(llm_graceful, ws.all_tools(), "排查日志", subagent_max_steps=1)
        self.assertEqual(res.subagent_reports[0].status, "partial")
        tool_msg = [m for m in res.messages if m.get("role") == "tool"][0]
        self.assertEqual(json.loads(tool_msg["content"])["status"], "partial")
        self.assertIn("部分排查", res.final_text)

        # 情况 2：主 Agent 自身耗尽 max_steps → 抛出 StepLimitExceeded
        endless_parent = ScriptedLLM([
            request_tools(tool_call(f"p{i}", "list_files", {})) for i in range(5)
        ])
        with self.assertRaises(StepLimitExceeded) as ctx:
            run_orchestrator(endless_parent, ws.all_tools(), "无限循环任务", max_steps=2, enable_delegation=False)
        self.assertEqual(ctx.exception.max_steps, 2)
        self.assertEqual(endless_parent.call_count, 2)


class TestComparisonAndMetrics(unittest.TestCase):
    def test_compare_single_vs_subagent_quantifies_savings_and_contamination_drop(self) -> None:
        # 构造与真实场景一致的单 Agent 与主从 Subagent 剧本，并验证独立工作区均打了补丁
        created_workspaces: List[FakeWorkspace] = []

        def ws_factory() -> FakeWorkspace:
            ws = FakeWorkspace()
            created_workspaces.append(ws)
            return ws

        task = "定位 ORD-9042 重复扣款根因，并将 payment_gateway.py 中的 IDEMPOTENCY_TTL_SECONDS 修复为 300。"

        single_llm = ScriptedLLM([
            request_tools(tool_call("c1", "grep_files", {"pattern": "idempotency"})),
            request_tools(
                tool_call("c2", "read_doc", {"path": "logs/checkout_2026_12_17.log"}),
                tool_call("c3", "read_doc", {"path": "logs/gateway_access.log"}),
            ),
            request_tools(
                tool_call("c4", "read_doc", {"path": "src/billing/invoice_formatter.py"}),
                tool_call("c5", "read_doc", {"path": "src/billing/payment_gateway.py"}),
            ),
            request_tools(
                tool_call("c6", "read_doc", {"path": "src/billing/retry_policy.py"}),
                tool_call("c7", "read_doc", {"path": "docs/runbook_checkout.md"}),
            ),
            request_tools(
                tool_call(
                    "c8",
                    "write_patch",
                    {
                        "path": "src/billing/payment_gateway.py",
                        "old_text": "IDEMPOTENCY_TTL_SECONDS = 5",
                        "new_text": "IDEMPOTENCY_TTL_SECONDS = 300",
                    },
                ),
            ),
            final_answer("单 Agent 已修复 IDEMPOTENCY_TTL_SECONDS = 300。"),
        ])

        orchestrator_llm = ScriptedLLM(
            parent_script=[
                request_tools(
                    tool_call("p1", "delegate_research", {"goal": "排查日志与 runbook", "scope": "logs,docs"}),
                    tool_call("p2", "delegate_research", {"goal": "排查 billing 源码", "scope": "src/billing"}),
                ),
                request_tools(
                    tool_call(
                        "p3",
                        "write_patch",
                        {
                            "path": "src/billing/payment_gateway.py",
                            "old_text": "IDEMPOTENCY_TTL_SECONDS = 5",
                            "new_text": "IDEMPOTENCY_TTL_SECONDS = 300",
                        },
                    ),
                ),
                final_answer("主从模式已修复 IDEMPOTENCY_TTL_SECONDS = 300。"),
            ],
            subagent_scripts=[
                [
                    request_tools(
                        tool_call("s1", "read_doc", {"path": "logs/checkout_2026_12_17.log"}),
                        tool_call("s2", "read_doc", {"path": "logs/gateway_access.log"}),
                    ),
                    request_tools(tool_call("s3", "read_doc", {"path": "docs/runbook_checkout.md"})),
                    json_final_answer({
                        "status": "ok",
                        "summary": "日志显示 5s TTL 早于 8s 重试导致重复扣款；runbook 推荐 300s。",
                        "findings": [{"file": "logs/checkout_2026_12_17.log", "line": 33, "evidence": "DUPLICATE_CHARGE TTL (5s) < backoff (8s)"}],
                        "open_questions": [],
                    }),
                ],
                [
                    request_tools(tool_call("s4", "grep_files", {"pattern": "idempotency", "scope": "src/billing"})),
                    request_tools(
                        tool_call("s5", "read_doc", {"path": "src/billing/invoice_formatter.py"}),
                        tool_call("s6", "read_doc", {"path": "src/billing/payment_gateway.py"}),
                        tool_call("s7", "read_doc", {"path": "src/billing/retry_policy.py"}),
                    ),
                    json_final_answer({
                        "status": "ok",
                        "summary": "payment_gateway.py:11 TTL=5s，retry_policy.py:6 backoff=8s。",
                        "findings": [{"file": "src/billing/payment_gateway.py", "line": 11, "evidence": "IDEMPOTENCY_TTL_SECONDS = 5"}],
                        "open_questions": [],
                    }),
                ],
            ],
        )

        cmp_res = compare_single_vs_subagent(
            workspace_factory=ws_factory,
            task=task,
            single_llm=single_llm,
            orchestrator_llm=orchestrator_llm,
            parallel_delegation=True,
        )

        self.assertIsInstance(cmp_res, ComparisonResult)
        self.assertEqual(len(created_workspaces), 2, "对比实验必须使用两个独立工作区，避免补丁互相污染")
        for ws in created_workspaces:
            self.assertIn("IDEMPOTENCY_TTL_SECONDS = 300", ws.files["src/billing/payment_gateway.py"])

        # 核心定量断言：主 Agent 峰值上下文大幅下降，污染率清零，噪声隔离率 > 80%
        self.assertLess(cmp_res.subagent_parent_peak_tokens, cmp_res.single_parent_peak_tokens)
        self.assertGreaterEqual(cmp_res.parent_peak_savings_ratio, 0.70)
        self.assertGreaterEqual(cmp_res.parent_total_savings_ratio, 0.75)

        sm: ContextMetrics = cmp_res.single_result.metrics
        dm: ContextMetrics = cmp_res.subagent_result.metrics
        self.assertGreaterEqual(sm.contamination_ratio, 0.70)
        self.assertEqual(dm.contamination_ratio, 0.0)
        self.assertGreaterEqual(cmp_res.contamination_reduction, 0.70)
        self.assertGreaterEqual(cmp_res.noise_shielded_ratio, 0.80)
        self.assertGreater(dm.raw_tool_tokens_absorbed, 1500)

        # 单 Agent 模式不允许看到 delegate_research
        self.assertNotIn("delegate_research", single_llm.requests[0]["tool_names"])
        self.assertIn("delegate_research", orchestrator_llm.requests[0]["tool_names"])

    def test_compare_on_custom_workspace_anti_hardcoding(self) -> None:
        # 反硬编码测试：全新领域（库存服务）、全新文件名与噪声内容
        custom_files: Dict[str, str] = {
            "logs/inventory.log": "\n".join(
                [f"INFO INV_HEARTBEAT_NOISE node={i} ok=true" for i in range(45)]
                + ["ERROR OVERSELL sku=SKU-77 reserved=100 limit=1"]
            ),
            "src/inventory/stock.py": "MAX_RESERVE_BATCH = 1\nMIN_RESERVE_BATCH = 1\n",
        }

        def custom_factory() -> FakeWorkspace:
            return FakeWorkspace(files=custom_files)

        single = ScriptedLLM([
            request_tools(
                tool_call("a1", "read_doc", {"path": "logs/inventory.log"}),
                tool_call("a2", "read_doc", {"path": "src/inventory/stock.py"}),
            ),
            request_tools(
                tool_call("a3", "write_patch", {
                    "path": "src/inventory/stock.py",
                    "old_text": "MAX_RESERVE_BATCH = 1",
                    "new_text": "MAX_RESERVE_BATCH = 50",
                }),
            ),
            final_answer("ok"),
        ])

        orch = ScriptedLLM(
            parent_script=[
                request_tools(tool_call("b1", "delegate_research", {"goal": "查库存日志", "scope": "logs"})),
                request_tools(
                    tool_call("b2", "write_patch", {
                        "path": "src/inventory/stock.py",
                        "old_text": "MAX_RESERVE_BATCH = 1",
                        "new_text": "MAX_RESERVE_BATCH = 50",
                    }),
                ),
                final_answer("ok"),
            ],
            subagent_scripts=[
                [
                    request_tools(
                        tool_call("sb1", "read_doc", {"path": "logs/inventory.log"}),
                        tool_call("sb2", "read_doc", {"path": "src/inventory/stock.py"}),
                    ),
                    json_final_answer({
                        "status": "ok",
                        "summary": "MAX_RESERVE_BATCH=1 触发 SKU-77 超卖错误，需改为 50。",
                        "findings": [{"file": "src/inventory/stock.py", "line": 1, "evidence": "MAX_RESERVE_BATCH = 1"}],
                        "open_questions": [],
                    }),
                ]
            ],
        )

        cmp_res = compare_single_vs_subagent(custom_factory, "修复库存批量预留上限", single, orch)

        self.assertLess(cmp_res.subagent_parent_peak_tokens, cmp_res.single_parent_peak_tokens)
        self.assertGreater(cmp_res.parent_peak_savings_ratio, 0.40)
        self.assertNotIn("INV_HEARTBEAT_NOISE", json.dumps(cmp_res.subagent_result.messages, ensure_ascii=False))
        self.assertIn("INV_HEARTBEAT_NOISE", json.dumps(cmp_res.single_result.messages, ensure_ascii=False))
        self.assertGreater(cmp_res.noise_shielded_ratio, 0.60)


if __name__ == "__main__":
    unittest.main()
