"""结构化输出严格 Schema 校验与定向错误回填修复循环 —— 你要完成的文件。

需要实现四个函数（搜索 TODO）：
1. validate_schema         严格 JSON Schema 子集校验 + 业务规则校验
2. parse_and_classify      识别拒答 / 截断 / 语法错误 / Schema 或语义错误四类失败
3. build_repair_feedback   生成带字段路径（如 $.items[1].amount）或截断提示的定向修复指令
4. run_schema_repair_loop  带拒答快退、截断预算递增、重试上限与兜底回调的修复循环

ErrorKind、ValidationError、ParseResult、RepairResult 已经写好，直接使用即可。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import math
import re
from typing import Any, Callable, Dict, List, Optional

Message = Dict[str, Any]
BusinessValidator = Callable[[Any], List[str]]
FallbackHandler = Callable[["ParseResult"], Any]


class ErrorKind(str, Enum):
    """结构化输出失败的四类根因。（已提供）"""

    TRUNCATED = "TRUNCATED"
    REFUSAL = "REFUSAL"
    SYNTAX_ERROR = "SYNTAX_ERROR"
    SCHEMA_OR_SEMANTIC_ERROR = "SCHEMA_OR_SEMANTIC_ERROR"


@dataclass(frozen=True)
class ValidationError:
    """单条结构化校验错误。（已提供）"""

    path: str      # JSONPath 风格路径，如 "$"、"$.items[1].amount"
    kind: str      # 错误类别，如 "type" / "required" / "additionalProperties" / "enum" / "minimum" / "maximum" / "minLength" / "maxLength" / "business_rule" / "syntax" / "truncated" / "refusal"
    message: str   # 面向模型修复与排障的简洁说明

    def format_line(self) -> str:
        """格式化为定向修复提示中的单行描述，例如 `$.items[1].amount: must be >= 0`。"""
        return f"{self.path}: {self.message}"


@dataclass
class ParseResult:
    """parse_and_classify 的返回值。（已提供）"""

    ok: bool
    data: Any = None
    error_kind: Optional[ErrorKind] = None
    errors: List[ValidationError] = field(default_factory=list)


@dataclass
class RepairResult:
    """run_schema_repair_loop 的返回值。（已提供）"""

    ok: bool                                                     # 仅当模型输出通过全部校验时为 True
    status: str                                                  # "ok" | "refusal" | "fallback" | "exhausted"
    data: Any = None                                             # 校验通过的数据，或 status="fallback" 时的兜底数据
    error_kind: Optional[ErrorKind] = None                       # 失败时的最后一次错误分类；成功时为 None
    attempts: int = 0                                            # 实际调用 LLM 的次数
    errors: List[ValidationError] = field(default_factory=list)  # 最后一次校验错误列表；成功时为空
    messages: List[Message] = field(default_factory=list)        # 完整对话历史


def validate_schema(
    data: Any,
    schema: Dict[str, Any],
    path: str = "$",
    business_validator: Optional[BusinessValidator] = None,
) -> List[ValidationError]:
    """按严格 JSON Schema 子集校验 data，并可选执行自定义业务规则校验。

    需要支持的 Schema 关键字：
    - type: 字符串或字符串列表（支持 "object", "array", "string", "integer", "number", "boolean", "null"）
      注意：Python 中 isinstance(True, int) 为 True！必须严格区分 bool 与 integer/number。
      若 type 不匹配，应立即返回当前节点的 type 错误，避免级联产生无意义的子错误。
    - enum: 值必须在允许列表中（同样注意 Python 中 True == 1、False == 0 的陷阱！）
    - minimum / maximum: 数值上下界（仅对非 bool 的 int/float 生效）
    - minLength / maxLength: 字符串长度上下界（仅对 str 生效）
    - required: 必填字段列表（仅对 dict 生效），缺失时 path 为 f"{path}.{field}"，kind="required"
    - additionalProperties: 为 False 时禁止 properties 之外的多余键（path 为 f"{path}.{key}"，kind="additionalProperties"）
    - properties: 对已出现的已知字段递归校验，子路径为 f"{path}.{key}"
    - items: 对数组每个元素递归校验，子路径为 f"{path}[{idx}]"

    业务规则校验（business_validator）：
    - 仅在 Schema 校验全部通过（errors 为空）后才调用 business_validator(data)，
      避免在缺字段或类型错误时触发 KeyError / TypeError。
    - business_validator(data) 返回错误描述列表 List[str]，每条转为
      ValidationError(path=path, kind="business_rule", message=msg)。

    返回：
    - 按 (e.path, e.kind, e.message) 确定性排序后的 List[ValidationError]；全部通过时返回 []。
    """
    # TODO: 实现严格 JSON Schema 子集校验与业务规则校验
    raise NotImplementedError("TODO: 实现 validate_schema")


def parse_and_classify(
    raw_text: str,
    stop_reason: str,
    schema: Dict[str, Any],
    business_validator: Optional[BusinessValidator] = None,
    allow_fence_extract: bool = False,
) -> ParseResult:
    """解析模型原始输出并把失败精确归类为四类之一。

    判定优先级（非常关键！）：
    1. stop_reason == "refusal" -> ErrorKind.REFUSAL（绝不能继续解析或盲目重试）
    2. stop_reason == "max_tokens" -> ErrorKind.TRUNCATED
       （必须在 json.loads 之前判断！否则截断的半截 JSON 会被误判为 SYNTAX_ERROR）
    3. 解析 JSON：
       - 默认 allow_fence_extract=False：严格直接 json.loads(raw_text)，Markdown 代码块应判为 SYNTAX_ERROR
       - allow_fence_extract=True：若包含 ```json ... ``` 或 ``` ... ``` 代码块，先提取块内文本再 json.loads
       - 解析失败 -> ErrorKind.SYNTAX_ERROR
    4. 调用 validate_schema(data, schema, path="$", business_validator=business_validator)：
       - 有错误 -> ParseResult(ok=False, data=None, error_kind=ErrorKind.SCHEMA_OR_SEMANTIC_ERROR, errors=errors)
       - 无错误 -> ParseResult(ok=True, data=data, error_kind=None, errors=[])
    """
    # TODO: 实现四类错误分类与解析
    raise NotImplementedError("TODO: 实现 parse_and_classify")


def build_repair_feedback(
    parse_result: ParseResult,
    next_max_tokens: Optional[int] = None,
) -> str:
    """根据 ParseResult 构造简洁、定向的修复提示词，作为下一轮 user 消息回填给模型。

    要求：
    - TRUNCATED：明确指出输出因 max_tokens 被截断，若给出 next_max_tokens 则包含新预算，
      要求输出完整且精简的 JSON
    - SYNTAX_ERROR：包含具体 JSON 解析报错（err.format_line()），要求只输出纯 JSON、不要 Markdown 代码块
    - SCHEMA_OR_SEMANTIC_ERROR：逐条列出所有 err.format_line()（如 `$.items[1].amount: must be >= 0`），
      要求修复对应路径后重新输出合法 JSON
    """
    # TODO: 实现定向错误回填提示词构造
    raise NotImplementedError("TODO: 实现 build_repair_feedback")


def run_schema_repair_loop(
    llm: Callable[..., Dict[str, Any]],
    prompt: str,
    schema: Dict[str, Any],
    *,
    system_prompt: Optional[str] = None,
    business_validator: Optional[BusinessValidator] = None,
    max_retries: int = 2,
    initial_max_tokens: int = 256,
    max_tokens_cap: int = 1024,
    allow_fence_extract: bool = False,
    fallback: Optional[FallbackHandler] = None,
) -> RepairResult:
    """运行结构化输出校验与定向错误回填修复循环。

    参数说明：
        llm: 可调用对象，调用方式为 llm(messages, max_tokens=current_max_tokens)
        prompt: 初始用户提示词
        schema: 目标 JSON Schema
        system_prompt: 可选系统提示词；提供时作为第一条 system 消息
        business_validator: 可选业务规则校验回调 (data) -> list[str]
        max_retries: 初次失败后的最大重试次数（总调用次数上限为 1 + max_retries；max_retries=0 表示不重试）
        initial_max_tokens: 首次调用的 max_tokens 预算（上限受 max_tokens_cap 约束）
        max_tokens_cap: 截断重试时 max_tokens 递增的硬上限
        allow_fence_extract: 是否允许从 Markdown 代码块提取 JSON
        fallback: 重试耗尽后的可选兜底回调 fallback(last_parse_result) -> Any

    核心流程：
        1. 若 max_retries < 0，抛出 ValueError。
        2. 初始化消息历史（可选 system + user）与 current_max_tokens = min(initial_max_tokens, max_tokens_cap)。
        3. 循环 attempt = 1 .. max_retries + 1：
           a. 调用 response = llm(messages, max_tokens=current_max_tokens)
           b. 把模型回复作为 {"role": "assistant", "content": raw_text} 追加进 messages
           c. 调用 parse_and_classify(...)
           d. 若 ok：返回 RepairResult(ok=True, status="ok", data=..., attempts=attempt, messages=messages)
           e. 若 error_kind == ErrorKind.REFUSAL：立即中止（不重试、不触发 fallback），
              返回 RepairResult(ok=False, status="refusal", error_kind=ErrorKind.REFUSAL, attempts=attempt, ...)
           f. 若还有剩余重试机会（attempt <= max_retries）：
              - 若为 TRUNCATED：把 current_max_tokens 翻倍且不超过 max_tokens_cap，
                调用 build_repair_feedback(outcome, next_max_tokens=current_max_tokens)
              - 否则保持 current_max_tokens 不变，调用 build_repair_feedback(outcome)
              - 把修复提示作为 {"role": "user", "content": feedback} 追加进 messages
        4. 重试耗尽：
           - 若提供 fallback：调用 fallback(last_outcome)，返回 status="fallback"（ok=False，保留 error_kind/errors）
           - 否则返回 status="exhausted"（ok=False，data=None，保留 error_kind/errors）
    """
    # TODO: 实现结构化输出修复循环
    raise NotImplementedError("TODO: 实现 run_schema_repair_loop")
