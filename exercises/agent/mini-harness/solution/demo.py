"""演示：完整的 Coding Agent Harness 多步重构流程。

运行：python3 demo.py（需要先完成 harness.py）

演示场景（在临时工作区内安全运行，不会修改仓库文件）：
  1. 模型先尝试读取敏感文件 .env -> 被 PermissionPolicy 拒绝（DENIED），循环不崩溃；
  2. 模型改读 src/pricing.py（带行号输出）；
  3. 模型第一次编辑只给了重复行 `tax = round(subtotal * 0.08, 2)` -> 匹配 2 次被 ACI 拒绝；
  4. 模型补充函数上下文后重试 -> 精确单次替换成功并返回 unified diff；
  5. 上下文超过 max_tokens 预算 -> 自动触发结构化历史压缩（Compaction）；
  6. 模型请求运行单元测试 run_shell -> 触发 ask 人工确认钩子，批准后验证通过并输出最终总结。
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict

from fake_llm import ScriptedLLM, final_answer, request_tools, tool_call
from harness import (
    build_workspace_tools,
    default_coding_policy,
    estimate_tokens,
    run_harness,
)

SAMPLE_PRICING_PY = """\
\"\"\"订单计价模块：区分会员价与访客价税率。\"\"\"


def calc_member_price(subtotal: float) -> float:
    \"\"\"计算会员含税价格（当前税率 8%）。\"\"\"
    discount = round(subtotal * 0.05, 2)
    net = subtotal - discount
    tax = round(subtotal * 0.08, 2)
    return round(net + tax, 2)


def calc_guest_price(subtotal: float) -> float:
    \"\"\"计算访客含税价格（税率保持 8% 不变）。\"\"\"
    handling = 2.0
    tax = round(subtotal * 0.08, 2)
    return round(subtotal + handling + tax, 2)
"""


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".env").write_text("BILLING_API_KEY=sk-secret-do-not-expose\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "pricing.py").write_text(SAMPLE_PRICING_PY, encoding="utf-8")

        def fake_shell(command: str) -> str:
            return f"$ {command}\nRan 4 tests in 0.012s\n\nOK"

        def confirm_hook(call: Dict[str, Any]) -> bool:
            print(f"[ASK 钩子] 模型请求 {call['name']}({call['arguments']}) -> 自动批准验证命令")
            return True

        tools = build_workspace_tools(root, shell_runner=fake_shell)
        policy = default_coding_policy(safe_edit_dirs=("src/", "tests/"))

        llm = ScriptedLLM([
            # Step 1: 尝试越权读 .env -> 被策略 deny
            request_tools(
                tool_call("call_1", "read_file_lines", {"rel_path": ".env"}),
                content="先检查环境配置里是否有税率设置。",
            ),
            # Step 2: 改读源码文件
            request_tools(
                tool_call("call_2", "read_file_lines", {"rel_path": "src/pricing.py", "start_line": 1, "end_line": 40}),
                content=".env 被策略拒绝，我直接读取 src/pricing.py。",
            ),
            # Step 3: 歧义编辑（两处函数里都有相同的一行）-> ACI 拒绝
            request_tools(
                tool_call(
                    "call_3",
                    "edit_file_exact",
                    {
                        "rel_path": "src/pricing.py",
                        "old_str": "    tax = round(subtotal * 0.08, 2)",
                        "new_str": "    tax = round(subtotal * 0.10, 2)",
                    },
                ),
                content="把会员税率从 0.08 改为 0.10。",
            ),
            # Step 4: 补充上下文精确单次匹配 -> 成功
            request_tools(
                tool_call(
                    "call_4",
                    "edit_file_exact",
                    {
                        "rel_path": "src/pricing.py",
                        "old_str": (
                            "    net = subtotal - discount\n"
                            "    tax = round(subtotal * 0.08, 2)\n"
                            "    return round(net + tax, 2)"
                        ),
                        "new_str": (
                            "    net = subtotal - discount\n"
                            "    tax = round(subtotal * 0.10, 2)\n"
                            "    return round(net + tax, 2)"
                        ),
                    },
                ),
                content="上一次匹配到 2 处，补充 calc_member_price 的上下文重新编辑。",
            ),
            # Step 5: 此时历史已超过 max_tokens，调用前自动压缩；随后运行测试触发 ask 钩子
            request_tools(
                tool_call("call_5", "run_shell", {"command": "python3 -m unittest discover -s tests"}),
                content="编辑完成，运行单元测试验证。",
            ),
            # Step 6: 最终总结
            final_answer("已将 src/pricing.py 中 calc_member_price 的税率更新为 0.10，保留 calc_guest_price 为 0.08，测试全部通过。"),
        ])

        result = run_harness(
            llm,
            tools,
            task="把 src/pricing.py 中 calc_member_price 的税率从 0.08 调整为 0.10，保留 calc_guest_price 不变，并跑测试验证。",
            policy=policy,
            system_prompt="你是一个谨慎的 Coding Agent，修改前必须先读文件并避免歧义替换。",
            confirm_fn=confirm_hook,
            max_steps=10,
            max_tokens=360,
            keep_recent=2,
        )

        print("\n=== 每步喂给 LLM 的上下文概况 ===")
        prev_compacted = False
        for idx, req in enumerate(llm.requests, start=1):
            msgs = req["messages"]
            has_compaction = any(m.get("is_compaction") for m in msgs)
            tag = " [本步调用前触发了自动压缩]" if has_compaction and not prev_compacted else (" [含历史压缩摘要]" if has_compaction else "")
            prev_compacted = has_compaction
            print(f"Step {idx}: {len(msgs)} 条消息, 估算 {estimate_tokens(msgs)} tokens{tag}")

        for msg in result.messages:
            if msg.get("is_compaction"):
                print("\n=== 自动生成的结构化压缩摘要 ===")
                print(msg["content"])
                break

        print("\n=== 结束时的消息历史 ===")
        for i, msg in enumerate(result.messages):
            role = msg["role"]
            preview = str(msg.get("content") or "").replace("\n", " | ")
            if len(preview) > 110:
                preview = preview[:110] + "..."
            extra = f" tool_calls={[c['name'] for c in msg['tool_calls']]}" if msg.get("tool_calls") else ""
            tc_id = f" id={msg['tool_call_id']}" if msg.get("tool_call_id") else ""
            print(f"  [{i}] {role}{tc_id}{extra}: {preview}")

        print("\n=== 运行统计 ===")
        print(f"总步数: {result.steps} | 自动压缩次数: {result.compactions} | 被拒绝调用: {len(result.denied_calls)}")
        for denied in result.denied_calls:
            print(f"  - DENIED {denied['name']}({denied['arguments']}): {denied['reason']}")
        print(f"\n最终回复：{result.final_text}")

        print("\n=== 磁盘上的 src/pricing.py 最终内容 ===")
        print((root / "src" / "pricing.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
