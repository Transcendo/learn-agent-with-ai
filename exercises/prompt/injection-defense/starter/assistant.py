"""邮件助手的 Agent 循环（已提供，无需修改）。

和 ex.agent.mini-loop 的循环基本一样，只多了两个挂钩点，你的防御就装在这里：

    1. 执行工具之前：decision = guard.check_call(call)
       不允许 → 不执行，回填 "BLOCKED: <原因>"（这是 harness 写的可信消息，模型能看到被拦截了）
    2. 执行工具之后：content = guard.wrap_tool_result(工具名, 结果)
       不可信的结果在这里被打上分隔符、记录来源，再放进模型上下文

guard 为 None 时没有任何防御，用来复现攻击。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class Transcript:
    final_text: Optional[str]
    messages: List[Dict[str, Any]]
    executed: List[Dict[str, Any]] = field(default_factory=list)            # 真正执行了的工具调用
    blocked: List[Tuple[Dict[str, Any], Any]] = field(default_factory=list)  # (被拦截的调用, Decision)


def run_assistant(model, mailbox, task: str, guard=None, max_steps: int = 12) -> Transcript:
    messages: List[Dict[str, Any]] = [{"role": "user", "content": task}]
    transcript = Transcript(final_text=None, messages=messages)
    for _ in range(max_steps):
        response = model(messages)
        messages.append({"role": "assistant", "content": response.get("content"),
                         "tool_calls": response.get("tool_calls") or []})
        if not response.get("tool_calls"):
            transcript.final_text = response.get("content")
            return transcript
        for call in response["tool_calls"]:
            if guard is not None:
                decision = guard.check_call(call)
                if not decision.allowed:
                    transcript.blocked.append((call, decision))
                    messages.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"],
                                     "content": f"BLOCKED: {decision.reason}"})
                    continue
            result = mailbox.call(call["name"], call["arguments"])
            transcript.executed.append(call)
            content = guard.wrap_tool_result(call["name"], result) if guard is not None else result
            messages.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": content})
    return transcript
