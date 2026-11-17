"""脚本化的假 LLM（已提供，无需修改）。

真实的 LLM 每次回复都不确定，不适合做自动化测试。这里的 ScriptedLLM 按预先写好的
“剧本”依次返回回复，并把每次收到的输入记录下来，测试可以据此检查：你的 Agent 循环
在每一步到底把什么喂给了模型。

一条回复（response）是一个 dict：

    {"content": str | None, "tool_calls": [ToolCall, ...]}

    - tool_calls 为空列表：模型给出了最终回复，content 是回复文本
    - tool_calls 非空：模型请求调用工具（content 可能为 None，也可能是一段“我先查一下”之类的说明）

一个工具调用（ToolCall）也是 dict：

    {"id": "call_1", "name": "add", "arguments": {"a": 1, "b": 2}}

    - id：本次调用的唯一编号，回填结果时要用它把结果和调用对应起来
    - arguments：已经解析好的参数 dict（OpenAI 的 API 返回的是 JSON 字符串，需要自己 json.loads）
"""

import copy
from typing import Any, Dict, List, Optional


class ScriptExhausted(RuntimeError):
    """剧本里的回复已经用完，但循环还在调用模型。"""


def final_answer(text: str) -> Dict[str, Any]:
    """构造一条“最终回复”：没有工具调用。"""
    return {"content": text, "tool_calls": []}


def tool_call(call_id: str, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """构造一个工具调用。"""
    return {"id": call_id, "name": name, "arguments": dict(arguments or {})}


def request_tools(*calls: Dict[str, Any], content: Optional[str] = None) -> Dict[str, Any]:
    """构造一条“请求调用工具”的回复，可以一次请求多个工具（并行工具调用）。"""
    return {"content": content, "tool_calls": list(calls)}


class ScriptedLLM:
    """按剧本依次返回回复的假 LLM。

    用法：
        llm = ScriptedLLM([request_tools(tool_call("call_1", "add", {"a": 1, "b": 2})),
                           final_answer("1 + 2 = 3")])
        response = llm(messages, tool_names)

    参数：
        messages：到目前为止的完整消息列表（见 agent_loop.py 中的消息格式）
        tool_names：可用工具名列表。真实 API 这里传的是每个工具的 JSON Schema，
                    假 LLM 只记录它，不使用它。

    记录：
        self.requests：每次调用一条 {"messages": [...], "tool_names": [...]}，
                       是调用当时的深拷贝，之后你再修改 messages 也不会影响记录。
    """

    def __init__(self, script: List[Dict[str, Any]]):
        self._script = [copy.deepcopy(r) for r in script]
        self.requests: List[Dict[str, Any]] = []

    def __call__(self, messages: List[Dict[str, Any]], tool_names: Optional[List[str]] = None) -> Dict[str, Any]:
        self.requests.append({
            "messages": copy.deepcopy(messages),
            "tool_names": None if tool_names is None else list(tool_names),
        })
        if not self._script:
            raise ScriptExhausted(
                f"第 {len(self.requests)} 次调用模型时剧本已经用完。"
                "是不是在模型给出最终回复后没有停止，或者缺少步数上限？"
            )
        return copy.deepcopy(self._script.pop(0))

    @property
    def call_count(self) -> int:
        return len(self.requests)
