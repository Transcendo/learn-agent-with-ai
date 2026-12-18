"""结构化输出严格 Schema 校验与定向错误回填修复循环 —— 参考实现。"""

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

_FENCE_RE = re.compile(r"```(?:json)?[ \t]*\r?\n?(.*?)```", re.IGNORECASE | re.DOTALL)


class ErrorKind(str, Enum):
    """结构化输出失败的四类根因。"""

    TRUNCATED = "TRUNCATED"
    REFUSAL = "REFUSAL"
    SYNTAX_ERROR = "SYNTAX_ERROR"
    SCHEMA_OR_SEMANTIC_ERROR = "SCHEMA_OR_SEMANTIC_ERROR"


@dataclass(frozen=True)
class ValidationError:
    """单条结构化校验错误。"""

    path: str
    kind: str
    message: str

    def format_line(self) -> str:
        """格式化为定向修复提示中的单行描述，例如 `$.items[1].amount: must be >= 0`。"""
        return f"{self.path}: {self.message}"


@dataclass
class ParseResult:
    """parse_and_classify 的返回值。"""

    ok: bool
    data: Any = None
    error_kind: Optional[ErrorKind] = None
    errors: List[ValidationError] = field(default_factory=list)


@dataclass
class RepairResult:
    """run_schema_repair_loop 的返回值。"""

    ok: bool
    status: str
    data: Any = None
    error_kind: Optional[ErrorKind] = None
    attempts: int = 0
    errors: List[ValidationError] = field(default_factory=list)
    messages: List[Message] = field(default_factory=list)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return _is_int(value)
    if expected == "number":
        return _is_number(value)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise ValueError(f"unsupported JSON Schema type: {expected!r}")


def _json_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _json_equal(a: Any, b: Any) -> bool:
    """区分 bool 与 int/float 的 JSON 语义相等比较（避免 Python 中 True == 1）。"""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return a == b


def _validate_node(data: Any, schema: Dict[str, Any], path: str, errors: List[ValidationError]) -> None:
    if "type" in schema:
        expected = schema["type"]
        allowed = [expected] if isinstance(expected, str) else list(expected)
        if not any(_matches_type(data, t) for t in allowed):
            expected_label = expected if isinstance(expected, str) else " | ".join(allowed)
            errors.append(
                ValidationError(
                    path=path,
                    kind="type",
                    message=f"expected type {expected_label}, got {_json_type_name(data)}",
                )
            )
            return

    if "enum" in schema:
        allowed_values = schema["enum"]
        if not any(_json_equal(data, candidate) for candidate in allowed_values):
            errors.append(
                ValidationError(
                    path=path,
                    kind="enum",
                    message=f"value {data!r} is not in allowed enum {allowed_values!r}",
                )
            )

    if _is_number(data):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(
                ValidationError(
                    path=path,
                    kind="minimum",
                    message=f"must be >= {schema['minimum']}, got {data}",
                )
            )
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(
                ValidationError(
                    path=path,
                    kind="maximum",
                    message=f"must be <= {schema['maximum']}, got {data}",
                )
            )

    if isinstance(data, str):
        if "minLength" in schema and len(data) < schema["minLength"]:
            errors.append(
                ValidationError(
                    path=path,
                    kind="minLength",
                    message=f"length must be >= {schema['minLength']}, got {len(data)}",
                )
            )
        if "maxLength" in schema and len(data) > schema["maxLength"]:
            errors.append(
                ValidationError(
                    path=path,
                    kind="maxLength",
                    message=f"length must be <= {schema['maxLength']}, got {len(data)}",
                )
            )

    if isinstance(data, dict):
        props = schema.get("properties") or {}
        for req_key in schema.get("required") or []:
            if req_key not in data:
                errors.append(
                    ValidationError(
                        path=f"{path}.{req_key}",
                        kind="required",
                        message=f"missing required field '{req_key}'",
                    )
                )
        if schema.get("additionalProperties") is False:
            for key in data:
                if key not in props:
                    errors.append(
                        ValidationError(
                            path=f"{path}.{key}",
                            kind="additionalProperties",
                            message=f"unexpected additional property '{key}'",
                        )
                    )
        for key, sub_schema in props.items():
            if key in data:
                _validate_node(data[key], sub_schema, f"{path}.{key}", errors)

    if isinstance(data, list) and isinstance(schema.get("items"), dict):
        item_schema = schema["items"]
        for idx, item in enumerate(data):
            _validate_node(item, item_schema, f"{path}[{idx}]", errors)


def validate_schema(
    data: Any,
    schema: Dict[str, Any],
    path: str = "$",
    business_validator: Optional[BusinessValidator] = None,
) -> List[ValidationError]:
    """按严格 JSON Schema 子集校验 data，并可选执行自定义业务规则校验。"""
    errors: List[ValidationError] = []
    _validate_node(data, schema, path, errors)

    if not errors and business_validator is not None:
        for msg in business_validator(data) or []:
            errors.append(ValidationError(path=path, kind="business_rule", message=str(msg)))

    errors.sort(key=lambda e: (e.path, e.kind, e.message))
    return errors


def _extract_json_candidate(raw_text: str, allow_fence_extract: bool) -> str:
    if not allow_fence_extract:
        return raw_text
    match = _FENCE_RE.search(raw_text)
    if match:
        return match.group(1).strip()
    return raw_text.strip()


def parse_and_classify(
    raw_text: str,
    stop_reason: str,
    schema: Dict[str, Any],
    business_validator: Optional[BusinessValidator] = None,
    allow_fence_extract: bool = False,
) -> ParseResult:
    """解析模型原始输出并把失败精确归类为四类之一。"""
    text = raw_text or ""
    if stop_reason == "refusal":
        detail = text.strip() or "no refusal reason provided"
        return ParseResult(
            ok=False,
            data=None,
            error_kind=ErrorKind.REFUSAL,
            errors=[ValidationError(path="$", kind="refusal", message=f"model refused request: {detail}")],
        )

    if stop_reason == "max_tokens":
        return ParseResult(
            ok=False,
            data=None,
            error_kind=ErrorKind.TRUNCATED,
            errors=[
                ValidationError(
                    path="$",
                    kind="truncated",
                    message="output truncated before completion (stop_reason=max_tokens)",
                )
            ],
        )

    candidate = _extract_json_candidate(text, allow_fence_extract=allow_fence_extract)
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        return ParseResult(
            ok=False,
            data=None,
            error_kind=ErrorKind.SYNTAX_ERROR,
            errors=[
                ValidationError(
                    path="$",
                    kind="syntax",
                    message=f"invalid JSON: {exc.msg} (line {exc.lineno}, col {exc.colno})",
                )
            ],
        )

    errors = validate_schema(data, schema, path="$", business_validator=business_validator)
    if errors:
        return ParseResult(
            ok=False,
            data=None,
            error_kind=ErrorKind.SCHEMA_OR_SEMANTIC_ERROR,
            errors=errors,
        )

    return ParseResult(ok=True, data=data, error_kind=None, errors=[])


def build_repair_feedback(
    parse_result: ParseResult,
    next_max_tokens: Optional[int] = None,
) -> str:
    """根据失败分类与错误列表，构造发回给模型的定向修复提示。"""
    kind = parse_result.error_kind
    if kind == ErrorKind.TRUNCATED:
        budget_note = (
            f" The max_tokens budget has been increased to {next_max_tokens}."
            if next_max_tokens is not None
            else ""
        )
        return (
            "Your previous response was truncated (stop_reason=max_tokens) before finishing valid JSON."
            f"{budget_note} "
            "Please return the complete, concise JSON matching the schema without extra commentary."
        )

    bullet_lines = "\n".join(f"- {err.format_line()}" for err in parse_result.errors)
    if kind == ErrorKind.SYNTAX_ERROR:
        return (
            "Your previous response failed JSON parsing (SYNTAX_ERROR):\n"
            f"{bullet_lines}\n"
            "Return ONLY raw valid JSON matching the schema, with no markdown code fences or extra text."
        )

    return (
        "Your previous JSON violated schema or business rules (SCHEMA_OR_SEMANTIC_ERROR):\n"
        f"{bullet_lines}\n"
        "Fix every listed field path and return ONLY valid JSON."
    )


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
    """运行结构化输出校验与定向错误回填修复循环。"""
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")

    messages: List[Message] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    current_max_tokens = min(initial_max_tokens, max_tokens_cap)
    total_attempts = max_retries + 1
    last_outcome = ParseResult(ok=False)

    for attempt in range(1, total_attempts + 1):
        response = llm(messages, max_tokens=current_max_tokens)
        raw_text = response.get("content") or ""
        stop_reason = response.get("stop_reason") or "stop"
        messages.append({"role": "assistant", "content": raw_text})

        outcome = parse_and_classify(
            raw_text,
            stop_reason,
            schema,
            business_validator=business_validator,
            allow_fence_extract=allow_fence_extract,
        )
        last_outcome = outcome

        if outcome.ok:
            return RepairResult(
                ok=True,
                status="ok",
                data=outcome.data,
                error_kind=None,
                attempts=attempt,
                errors=[],
                messages=messages,
            )

        if outcome.error_kind == ErrorKind.REFUSAL:
            return RepairResult(
                ok=False,
                status="refusal",
                data=None,
                error_kind=ErrorKind.REFUSAL,
                attempts=attempt,
                errors=outcome.errors,
                messages=messages,
            )

        if attempt < total_attempts:
            if outcome.error_kind == ErrorKind.TRUNCATED:
                current_max_tokens = min(current_max_tokens * 2, max_tokens_cap)
                feedback = build_repair_feedback(outcome, next_max_tokens=current_max_tokens)
            else:
                feedback = build_repair_feedback(outcome)
            messages.append({"role": "user", "content": feedback})

    if fallback is not None:
        return RepairResult(
            ok=False,
            status="fallback",
            data=fallback(last_outcome),
            error_kind=last_outcome.error_kind,
            attempts=total_attempts,
            errors=last_outcome.errors,
            messages=messages,
        )

    return RepairResult(
        ok=False,
        status="exhausted",
        data=None,
        error_kind=last_outcome.error_kind,
        attempts=total_attempts,
        errors=last_outcome.errors,
        messages=messages,
    )
