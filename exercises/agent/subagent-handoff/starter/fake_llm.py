"""脚本化的假 LLM（已提供，无需修改）。

支持两种常见用法：
1. 单 Agent 剧本：
       llm = ScriptedLLM([
           request_tools(tool_call("c1", "grep_files", {"pattern": "TTL"})),
           final_answer("结论"),
       ])

2. 主从（Parent + Subagent）分离剧本：
       llm = ScriptedLLM(
           parent_script=[
               request_tools(tool_call("p1", "delegate_research", {"goal": "...", "scope": "src/billing"})),
               final_answer("已完成修复"),
           ],
           subagent_scripts=[
               [
                   request_tools(tool_call("s1", "read_doc", {"path": "src/billing/payment_gateway.py"})),
                   json_final_answer({"status": "ok", "summary": "...", "findings": [], "open_questions": []}),
               ],
           ],
       )

每次主 Agent 通过 delegate_research 派发子 Agent 时，可调用
``llm.spawn_subagent_llm(scope)`` 获取一个独立的子 Agent ScriptedLLM 实例；
所有子 Agent 的真实请求轨迹都会记录在 ``llm.subagent_runs`` 中，方便测试断言
上下文隔离、工具权限边界与 token 消耗。
"""
from __future__ import annotations

import copy
import json
import threading
from typing import Any, Dict, List, Optional, Union


class ScriptExhausted(RuntimeError):
    """剧本里的回复已经用完，但 Agent 循环仍在调用模型。"""


def final_answer(text: str) -> Dict[str, Any]:
    """构造一条“最终回复”：没有工具调用。"""
    return {"content": text, "tool_calls": []}


def json_final_answer(payload: Dict[str, Any]) -> Dict[str, Any]:
    """构造一条结构化 JSON 最终回复（常用于子 Agent 回传 SubagentReport）。"""
    return final_answer(json.dumps(payload, ensure_ascii=False))


def tool_call(call_id: str, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """构造一个工具调用。"""
    return {"id": call_id, "name": name, "arguments": dict(arguments or {})}


def request_tools(*calls: Dict[str, Any], content: Optional[str] = None) -> Dict[str, Any]:
    """构造一条“请求调用工具”的回复，支持单次或同轮并行多个调用。"""
    return {"content": content, "tool_calls": list(calls)}


SubagentScripts = Union[
    List[List[Dict[str, Any]]],
    Dict[str, List[Dict[str, Any]]],
]


class ScriptedLLM:
    """按剧本依次返回回复的假 LLM，支持独立的主/子 Agent 剧本与请求录制。

    记录属性：
        requests: 每次调用本 LLM 时的 {"messages": [...], "tool_names": [...]} 深拷贝
        parent_requests: requests 的别名，便于主从模式下阅读测试代码
        subagent_runs: 通过 spawn_subagent_llm 派生的全部子 Agent ScriptedLLM 实例
    """

    def __init__(
        self,
        script: Optional[List[Dict[str, Any]]] = None,
        *,
        parent_script: Optional[List[Dict[str, Any]]] = None,
        subagent_scripts: Optional[SubagentScripts] = None,
        name: str = "llm",
    ) -> None:
        if script is not None and parent_script is not None:
            raise ValueError("不能同时传入 script 和 parent_script")
        chosen = parent_script if parent_script is not None else (script or [])
        self._script: List[Dict[str, Any]] = [copy.deepcopy(r) for r in chosen]
        self._subagent_scripts: Optional[SubagentScripts] = (
            copy.deepcopy(subagent_scripts) if subagent_scripts is not None else None
        )
        self.name = name
        self.requests: List[Dict[str, Any]] = []
        self.subagent_runs: List[ScriptedLLM] = []
        self._lock = threading.Lock()

    def __call__(
        self,
        messages: List[Dict[str, Any]],
        tool_names: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self.requests.append({
                "messages": copy.deepcopy(messages),
                "tool_names": None if tool_names is None else list(tool_names),
            })
            if not self._script:
                raise ScriptExhausted(
                    f"[{self.name}] 第 {len(self.requests)} 次调用模型时剧本已经用完。"
                    "请检查是否缺少终止条件、步数上限，或子 Agent 剧本数量不足。"
                )
            return copy.deepcopy(self._script.pop(0))

    @property
    def has_subagent_scripts(self) -> bool:
        """是否配置了子 Agent 剧本池。"""
        return self._subagent_scripts is not None

    @property
    def call_count(self) -> int:
        return len(self.requests)

    @property
    def parent_requests(self) -> List[Dict[str, Any]]:
        return self.requests

    def spawn_subagent_llm(self, scope: str = "") -> "ScriptedLLM":
        """为一次子 Agent 派发分配独立的 ScriptedLLM 实例（线程安全）。"""
        with self._lock:
            if self._subagent_scripts is None:
                raise ScriptExhausted(f"[{self.name}] 未配置 subagent_scripts，无法派生子 Agent LLM")

            if isinstance(self._subagent_scripts, list):
                if not self._subagent_scripts:
                    raise ScriptExhausted(
                        f"[{self.name}] 第 {len(self.subagent_runs) + 1} 次派生子 Agent 时剧本池已空"
                    )
                sub_script = self._subagent_scripts.pop(0)
            else:
                sub_script = self._match_dict_script(scope)

            idx = len(self.subagent_runs) + 1
            child = ScriptedLLM(sub_script, name=f"{self.name}:subagent#{idx}")
            self.subagent_runs.append(child)
            return child

    def _match_dict_script(self, scope: str) -> List[Dict[str, Any]]:
        assert isinstance(self._subagent_scripts, dict)
        if scope in self._subagent_scripts:
            return copy.deepcopy(self._subagent_scripts[scope])
        for key, val in self._subagent_scripts.items():
            if key and key in scope:
                return copy.deepcopy(val)
        if "" in self._subagent_scripts:
            return copy.deepcopy(self._subagent_scripts[""])
        raise ScriptExhausted(
            f"[{self.name}] subagent_scripts 中未找到匹配 scope={scope!r} 的剧本"
        )
