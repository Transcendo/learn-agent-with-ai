"""最小 Agent 循环 —— 参考实现。

消息格式（刻意简化的“中性”格式，和 OpenAI / Anthropic 的格式都不完全相同）：

    {"role": "user", "content": str}
    {"role": "assistant", "content": str | None, "tool_calls": [ToolCall, ...]}
    {"role": "tool", "tool_call_id": str, "content": str}

ToolCall = {"id": str, "name": str, "arguments": dict}，见 fake_llm.py。
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List

Message = Dict[str, Any]
Tools = Dict[str, Callable[..., Any]]


class StepLimitExceeded(RuntimeError):
    """模型在 max_steps 次调用内都没有给出最终回复。"""

    def __init__(self, max_steps: int, messages: List[Message]):
        super().__init__(f"超过步数上限 {max_steps}：模型仍在请求工具调用")
        self.max_steps = max_steps
        self.messages = messages


@dataclass
class AgentResult:
    final_text: str          # 模型最终回复的文本
    messages: List[Message]  # 完整消息历史：user → assistant → tool … → 最后一条 assistant
    steps: int               # 一共调用了几次 LLM


def execute_tool_call(tools: Tools, call: Dict[str, Any]) -> str:
    """执行一个工具调用，返回要回填给模型的字符串；错误也变成字符串，永不抛出。"""
    name = call.get("name")
    if name not in tools:
        available = ", ".join(sorted(tools)) or "(none)"
        return f"ERROR: unknown tool '{name}'. Available tools: {available}"
    try:
        result = tools[name](**(call.get("arguments") or {}))
    except Exception as e:  # 只捕获 Exception：KeyboardInterrupt 等仍应终止程序
        return f"ERROR: {type(e).__name__}: {e}"
    return str(result)


def run_agent(llm: Callable[..., Dict[str, Any]], tools: Tools, task: str, max_steps: int = 8) -> AgentResult:
    """运行 Agent 循环，直到模型给出最终回复；最多调用 llm max_steps 次。"""
    messages: List[Message] = [{"role": "user", "content": task}]
    tool_names = list(tools)
    for step in range(1, max_steps + 1):
        response = llm(messages, tool_names)
        calls = response.get("tool_calls") or []
        # 模型自己的回复（包括它请求的工具调用）也要进入历史，否则下一轮它看不到自己做过什么
        messages.append({"role": "assistant", "content": response.get("content"), "tool_calls": calls})
        if not calls:  # 没有工具调用 → 最终回复
            return AgentResult(final_text=response.get("content") or "", messages=messages, steps=step)
        for call in calls:  # 按顺序执行；每个结果通过 tool_call_id 与调用对应
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": execute_tool_call(tools, call),
            })
    raise StepLimitExceeded(max_steps, messages)
