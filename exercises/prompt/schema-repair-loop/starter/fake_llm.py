"""脚本化的假 LLM（已提供，无需修改）。

真实的 LLM 输出具有随机性，不适合做确定性的自动化测试。这里的 ScriptedLLM 按预先
写好的“剧本”依次返回回复，并记录每一次收到的消息历史和 max_tokens 预算，便于测试
验证你的修复循环：

- 在出错后是否把定向错误反馈放进了消息历史
- 遇到 max_tokens 截断时是否调高了 max_tokens（且不超过上限）
- 遇到 refusal 拒答时是否立即停止、不浪费重试

一条回复（response）是一个 dict：

    {
        "content": str,          # 模型生成的原始文本
        "stop_reason": str,      # "stop" | "max_tokens" | "refusal"
    }

剧本中的每一项既可以是静态的 response dict，也可以是动态函数
`fn(messages, max_tokens) -> response`，方便测试根据实际传入的 max_tokens 返回不同结果。
"""

from __future__ import annotations

import copy
import json
from typing import Any, Callable, Dict, List, Optional, Union

Message = Dict[str, Any]
Response = Dict[str, Any]
ScriptStep = Union[Response, Callable[[List[Message], int], Response]]


class ScriptExhausted(RuntimeError):
    """剧本里的回复已经用完，但修复循环仍在继续调用模型。"""


def ok_reply(content: str) -> Response:
    """构造一条正常结束（stop_reason='stop'）的原始文本回复。"""
    return {"content": content, "stop_reason": "stop"}


def json_reply(payload: Any) -> Response:
    """把 Python 对象序列化为合法 JSON 字符串，构造正常结束的回复。"""
    return {"content": json.dumps(payload, ensure_ascii=False), "stop_reason": "stop"}


def truncated_reply(partial_content: str) -> Response:
    """构造一条因 max_tokens 被截断（stop_reason='max_tokens'）的回复。"""
    return {"content": partial_content, "stop_reason": "max_tokens"}


def refusal_reply(reason: str = "I cannot fulfill this request due to safety policy.") -> Response:
    """构造一条模型安全拒答（stop_reason='refusal'）的回复。"""
    return {"content": reason, "stop_reason": "refusal"}


class ScriptedLLM:
    """按剧本依次返回回复的假 LLM。

    用法：
        llm = ScriptedLLM([
            ok_reply('{"count": "bad"}'),
            json_reply({"count": 3}),
        ])
        response = llm(messages, max_tokens=256)

    记录：
        self.requests：每次调用一条 {"messages": [...], "max_tokens": int}，
                       均为调用当时的深拷贝，后续修改 messages 不会影响已记录的快照。
    """

    def __init__(self, script: List[ScriptStep]):
        self._script: List[ScriptStep] = [
            step if callable(step) else copy.deepcopy(step) for step in script
        ]
        self.requests: List[Dict[str, Any]] = []

    def __call__(
        self,
        messages: List[Message],
        max_tokens: int = 256,
        schema: Optional[Dict[str, Any]] = None,
    ) -> Response:
        snapshot_messages = copy.deepcopy(messages)
        record: Dict[str, Any] = {
            "messages": snapshot_messages,
            "max_tokens": max_tokens,
        }
        if schema is not None:
            record["schema"] = copy.deepcopy(schema)
        self.requests.append(record)

        if not self._script:
            raise ScriptExhausted(
                f"第 {len(self.requests)} 次调用模型时剧本已经用完。"
                "请检查是否在成功或拒答后忘记退出，或者重试上限存在差一错误。"
            )
        step = self._script.pop(0)
        if callable(step):
            return copy.deepcopy(step(snapshot_messages, max_tokens))
        return copy.deepcopy(step)

    @property
    def call_count(self) -> int:
        return len(self.requests)
