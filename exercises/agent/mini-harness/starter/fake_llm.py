"""脚本化的假 LLM（已提供，无需修改）。

与 ex.agent.mini-loop 保持一致的极简协议：按预先写好的“剧本”依次返回回复，
并深拷贝记录每次调用收到的完整 messages 和 tool_names，供自动化测试检查
harness 在每一步实际喂给模型的上下文（包括权限拒绝回填、输出截断与历史压缩）。

回复（response）格式：
    {"content": str | None, "tool_calls": [ToolCall, ...]}

工具调用（ToolCall）格式：
    {"id": "call_1", "name": "read_file_lines", "arguments": {"rel_path": "src/app.py"}}
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional


class ScriptExhausted(RuntimeError):
    """剧本里的回复已经用完，但 harness 循环仍在调用模型。"""


def final_answer(text: str) -> Dict[str, Any]:
    """构造一条“最终回复”：没有工具调用。"""
    return {"content": text, "tool_calls": []}


def tool_call(call_id: str, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """构造一个工具调用。"""
    return {"id": call_id, "name": name, "arguments": dict(arguments or {})}


def request_tools(*calls: Dict[str, Any], content: Optional[str] = None) -> Dict[str, Any]:
    """构造一条“请求调用工具”的回复，支持单次请求多个工具调用。"""
    return {"content": content, "tool_calls": list(calls)}


class ScriptedLLM:
    """按剧本依次返回回复的假 LLM。

    记录：
        self.requests：每次调用一条 {"messages": [...], "tool_names": [...]}，
                       为调用当时的深拷贝，后续对 messages 的原地修改或压缩不会覆盖历史记录。
    """

    def __init__(self, script: List[Dict[str, Any]]):
        self._script = [copy.deepcopy(r) for r in script]
        self.requests: List[Dict[str, Any]] = []

    def __call__(
        self,
        messages: List[Dict[str, Any]],
        tool_names: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        self.requests.append({
            "messages": copy.deepcopy(messages),
            "tool_names": None if tool_names is None else list(tool_names),
        })
        if not self._script:
            raise ScriptExhausted(
                f"第 {len(self.requests)} 次调用模型时剧本已经用完。"
                "请检查是否在收到最终回复后正确退出，或是否设置了 max_steps 上限。"
            )
        return copy.deepcopy(self._script.pop(0))

    @property
    def call_count(self) -> int:
        return len(self.requests)
