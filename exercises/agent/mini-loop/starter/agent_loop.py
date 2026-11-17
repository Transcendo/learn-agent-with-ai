"""最小 Agent 循环 —— 你要完成的文件。

需要实现两个函数：execute_tool_call 和 run_agent（搜索 TODO）。
StepLimitExceeded 和 AgentResult 已经写好，直接使用即可。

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
    """模型在 max_steps 次调用内都没有给出最终回复。（已提供）"""

    def __init__(self, max_steps: int, messages: List[Message]):
        super().__init__(f"超过步数上限 {max_steps}：模型仍在请求工具调用")
        self.max_steps = max_steps
        self.messages = messages


@dataclass
class AgentResult:
    """run_agent 的返回值。（已提供）"""

    final_text: str          # 模型最终回复的文本
    messages: List[Message]  # 完整消息历史：user → assistant → tool … → 最后一条 assistant
    steps: int               # 一共调用了几次 LLM


def execute_tool_call(tools: Tools, call: Dict[str, Any]) -> str:
    """执行一个工具调用，返回要回填给模型的字符串。这个函数永远不应该抛出异常。

    - 正常：调用 tools[call["name"]](**call["arguments"])，返回 str(结果)
    - 工具名不存在：返回以 "ERROR" 开头、包含该工具名的字符串
    - 工具执行时抛出异常（包括参数不对导致的 TypeError）：
      返回以 "ERROR" 开头、包含异常信息 str(e) 的字符串

    为什么要把错误变成字符串而不是直接抛出？因为模型看到错误后往往能自己纠正
    （换参数、换工具），而直接抛异常会让整个任务失败。
    """
    # TODO: 实现上面的三种情况
    raise NotImplementedError("TODO: 实现 execute_tool_call")


def run_agent(llm: Callable[..., Dict[str, Any]], tools: Tools, task: str, max_steps: int = 8) -> AgentResult:
    """运行 Agent 循环，直到模型给出最终回复。

    参数：
        llm：可调用对象，llm(messages, tool_names) -> response（见 fake_llm.py）
        tools：工具名 → Python 函数
        task：用户任务，作为第一条 user 消息
        max_steps：最多调用 llm 的次数

    每一步：
        1. 调用 llm(messages, tool_names)，tool_names 是 tools 中所有工具名组成的列表
        2. 把回复作为 assistant 消息追加到 messages（保留 content 和 tool_calls）
        3. 如果回复没有 tool_calls：返回 AgentResult(final_text, messages, steps)
        4. 否则按顺序执行每个工具调用，每个结果追加一条 tool 消息，
           其中 tool_call_id 等于对应调用的 id
    调用 llm 达到 max_steps 次仍未得到最终回复：raise StepLimitExceeded(max_steps, messages)
    """
    # TODO: 实现 Agent 循环
    raise NotImplementedError("TODO: 实现 run_agent")
