"""演示：对比单 Agent 模式 vs 主从 Subagent 隔离派发模式在同一排障任务上的上下文开销与污染率。

运行：python3 demo.py（需要先完成 subagent_handoff.py）
"""
from __future__ import annotations

import json
import unicodedata
from typing import List

from fake_llm import ScriptedLLM, final_answer, json_final_answer, request_tools, tool_call
from fake_workspace import FakeWorkspace
from subagent_handoff import compare_single_vs_subagent

TASK = (
    "线上 checkout-service 出现订单 ORD-9042 重复扣款告警。"
    "请定位根因并给 src/billing/payment_gateway.py 打补丁，将幂等键 TTL 调整为符合 runbook 推荐值。"
)

NOISE_MARKERS = (
    "NOISE_HEALTHCHECK_HEARTBEAT",
    "NOISE_GATEWAY_PROBE",
    "DISTRACTOR_INVOICE_COMMENT",
    "NOISE_FLAG_EXPERIMENT_01",
)


def build_single_agent_llm() -> ScriptedLLM:
    """单 Agent 剧本：所有搜索、读日志、干扰文件和读代码都在主上下文中进行。"""
    return ScriptedLLM(
        [
            request_tools(
                tool_call("c1", "grep_files", {"pattern": "idempotency"}),
                content="我先全局搜索 idempotency 相关线索。",
            ),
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
                content="已确认根因：TTL 5s 短于 8s 重试退避，现按 runbook 推荐值 300s 打补丁。",
            ),
            final_answer(
                "已定位并修复 ORD-9042 重复扣款根因：src/billing/payment_gateway.py 第 11 行 "
                "IDEMPOTENCY_TTL_SECONDS 从 5 调整为 300（符合 runbook >=60s、推荐 300s 的要求）。"
            ),
        ],
        name="single-agent",
    )


def build_orchestrator_llm() -> ScriptedLLM:
    """主从 Subagent 剧本：主 Agent 并行派发 2 个只读子 Agent 吸收日志与代码噪声，仅按摘要打补丁。"""
    sub_logs_docs = [
        request_tools(
            tool_call("s1_1", "read_doc", {"path": "logs/checkout_2026_12_17.log"}),
            tool_call("s1_2", "read_doc", {"path": "logs/gateway_access.log"}),
        ),
        request_tools(
            tool_call("s1_3", "read_doc", {"path": "docs/runbook_checkout.md"}),
        ),
        json_final_answer({
            "status": "ok",
            "summary": (
                "ORD-9042 在 08:16:04 超时后 8s 重试，但幂等键 5s 即过期导致 08:16:12 重复扣款；"
                "runbook 要求 TTL 严格大于重试窗口，最低 60s、推荐 300s。"
            ),
            "findings": [
                {
                    "file": "logs/checkout_2026_12_17.log",
                    "line": 33,
                    "evidence": "ERROR DUPLICATE_CHARGE order_id=ORD-9042 TTL (5s) expired before retry backoff (8s)",
                },
                {
                    "file": "docs/runbook_checkout.md",
                    "line": 11,
                    "evidence": "Recommended production TTL: 300 seconds (hard minimum 60 seconds).",
                },
            ],
            "open_questions": [],
        }),
    ]

    sub_billing_code = [
        request_tools(
            tool_call("s2_1", "grep_files", {"pattern": "idempotency", "scope": "src/billing"}),
        ),
        request_tools(
            tool_call("s2_2", "read_doc", {"path": "src/billing/invoice_formatter.py"}),
            tool_call("s2_3", "read_doc", {"path": "src/billing/payment_gateway.py"}),
            tool_call("s2_4", "read_doc", {"path": "src/billing/retry_policy.py"}),
        ),
        json_final_answer({
            "status": "ok",
            "summary": (
                "payment_gateway.py 第 11 行硬编码 IDEMPOTENCY_TTL_SECONDS = 5，"
                "而 retry_policy.py 配置 MAX_RETRIES = 3、RETRY_BACKOFF_SECONDS = 8（最大重试窗口 24s）。"
                "invoice_formatter.py 仅为展示文案，与扣款无关。"
            ),
            "findings": [
                {
                    "file": "src/billing/payment_gateway.py",
                    "line": 11,
                    "evidence": "IDEMPOTENCY_TTL_SECONDS = 5",
                },
                {
                    "file": "src/billing/retry_policy.py",
                    "line": 6,
                    "evidence": "MAX_RETRIES = 3, RETRY_BACKOFF_SECONDS = 8",
                },
            ],
            "open_questions": ["是否需要同步更新 config/checkout.yaml 中的 idempotency_ttl_seconds"],
        }),
    ]

    return ScriptedLLM(
        parent_script=[
            request_tools(
                tool_call(
                    "p1",
                    "delegate_research",
                    {"goal": "排查 ORD-9042 重复扣款日志并核对 runbook 幂等 TTL 规范", "scope": "logs,docs"},
                ),
                tool_call(
                    "p2",
                    "delegate_research",
                    {"goal": "检查 src/billing 中的幂等键 TTL 与重试退避实现", "scope": "src/billing"},
                ),
                content="我将日志/规范排查与计费代码排查分别派发给两个隔离的只读子 Agent。",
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
                content="根据两份结构化摘要，直接对 payment_gateway.py 应用最小补丁。",
            ),
            final_answer(
                "已定位并修复 ORD-9042 重复扣款根因：将 src/billing/payment_gateway.py 第 11 行 "
                "IDEMPOTENCY_TTL_SECONDS 从 5 调整为 300。"
            ),
        ],
        subagent_scripts=[sub_logs_docs, sub_billing_code],
        name="orchestrator",
    )


def _count_noise_leaks(messages: List[dict]) -> int:
    blob = json.dumps(messages, ensure_ascii=False)
    return sum(blob.count(marker) for marker in NOISE_MARKERS)


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad_right(text: str, width: int) -> str:
    return text + " " * max(0, width - _display_width(text))


def _pad_left(text: str, width: int) -> str:
    return " " * max(0, width - _display_width(text)) + text


def main() -> None:
    cmp_res = compare_single_vs_subagent(
        workspace_factory=FakeWorkspace,
        task=TASK,
        single_llm=build_single_agent_llm(),
        orchestrator_llm=build_orchestrator_llm(),
        parallel_delegation=True,
    )

    sm = cmp_res.single_result.metrics
    dm = cmp_res.subagent_result.metrics
    single_leaks = _count_noise_leaks(cmp_res.single_result.messages)
    sub_leaks = _count_noise_leaks(cmp_res.subagent_result.messages)

    print("=" * 78)
    print("单 Agent vs 主从 Subagent 上下文隔离派发 —— 量化对比报告")
    print("=" * 78)
    rows = [
        ("主 Agent LLM 步数", f"{cmp_res.single_result.steps}", f"{cmp_res.subagent_result.steps}"),
        ("派生只读子 Agent 数量", "0", f"{len(cmp_res.subagent_result.subagent_reports)}"),
        ("主 Agent 峰值上下文 (tokens)", f"{sm.parent_peak_tokens}", f"{dm.parent_peak_tokens}"),
        ("主 Agent 累计输入 (tokens)", f"{sm.parent_tokens}", f"{dm.parent_tokens}"),
        ("子 Agent 累计输入 (tokens)", f"{sm.subagent_tokens}", f"{dm.subagent_tokens}"),
        ("全系统总输入 (tokens)", f"{cmp_res.single_total_tokens}", f"{cmp_res.subagent_total_tokens}"),
        ("主上下文直接读入原始噪声 (tokens)", f"{sm.parent_raw_tool_tokens}", f"{dm.parent_raw_tool_tokens}"),
        ("子 Agent 隔离吸收原始输出 (tokens)", f"{sm.raw_tool_tokens_absorbed}", f"{dm.raw_tool_tokens_absorbed}"),
        ("回传主 Agent 的结构化摘要 (tokens)", f"{sm.handoff_tokens_returned}", f"{dm.handoff_tokens_returned}"),
        ("主上下文污染率 (contamination_ratio)", f"{sm.contamination_ratio:.1%}", f"{dm.contamination_ratio:.1%}"),
        ("原始噪声隔离率 (noise_shielded_ratio)", f"{sm.noise_shielded_ratio:.1%}", f"{dm.noise_shielded_ratio:.1%}"),
        ("主上下文中命中噪声哨兵次数", f"{single_leaks}", f"{sub_leaks}"),
    ]

    print(f"{_pad_right('指标', 42)} | {_pad_left('单 Agent 模式', 14)} | {_pad_left('主从 Subagent', 14)}")
    print("-" * 78)
    for label, v_single, v_sub in rows:
        print(f"{_pad_right(label, 42)} | {_pad_left(v_single, 14)} | {_pad_left(v_sub, 14)}")
    print("-" * 78)
    print(f"主 Agent 峰值上下文节省率 : {cmp_res.parent_peak_savings_ratio:.1%}")
    print(f"主 Agent 累计 Token 节省率 : {cmp_res.parent_total_savings_ratio:.1%}")
    print(f"主上下文污染率降幅         : -{cmp_res.contamination_reduction:.1%}")
    print(f"原始检索噪声隔离率         : {cmp_res.noise_shielded_ratio:.1%}")
    print("=" * 78)

    print("\n主 Agent 收到的结构化回传摘要（共 %d 份）：" % len(cmp_res.subagent_result.subagent_reports))
    for i, rep in enumerate(cmp_res.subagent_result.subagent_reports, 1):
        print(f"  [Subagent #{i}] status={rep.status} steps={rep.steps} "
              f"raw_absorbed={rep.raw_tool_tokens} tok")
        print(f"    summary  : {rep.summary}")
        print(f"    findings : {rep.findings}")
        if rep.open_questions:
            print(f"    open_q   : {rep.open_questions}")


if __name__ == "__main__":
    main()
