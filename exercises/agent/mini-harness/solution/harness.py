"""最小 Coding Agent Harness —— 参考实现。

包含四个核心组件：
  1. ACI 文件工具（read_file_lines、edit_file_exact）
  2. 权限策略与 Pre-Tool Hook（PermissionPolicy）
  3. 结构化历史压缩（estimate_tokens、compact_history）
  4. Harness 主循环（run_harness）
"""

from __future__ import annotations

import difflib
import fnmatch
import json
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

Message = Dict[str, Any]
Tools = Dict[str, Callable[..., Any]]
Summarizer = Callable[[str, List[Message]], str]
ConfirmFn = Callable[[Dict[str, Any]], bool]

_ACTION_PRIORITY: Dict[str, int] = {"deny": 3, "ask": 2, "allow": 1}


# ---------------------------------------------------------------------------
# 数据结构与辅助函数
# ---------------------------------------------------------------------------
class StepLimitExceeded(RuntimeError):
    """模型在 max_steps 次调用内都没有给出最终回复。"""

    def __init__(self, max_steps: int, messages: List[Message]):
        super().__init__(f"超过步数上限 {max_steps}：模型仍在请求工具调用")
        self.max_steps = max_steps
        self.messages = messages


@dataclass
class HarnessResult:
    """run_harness 的返回值。"""

    final_text: str                     # 模型最终回复的文本
    messages: List[Message]             # 结束时的消息历史（可能已经过压缩）
    steps: int                          # 调用 LLM 的总次数
    compactions: int                    # 自动触发历史压缩的次数
    denied_calls: List[Dict[str, Any]]  # 被策略或用户拒绝的工具调用记录


@dataclass(frozen=True)
class Decision:
    """权限策略评估结果。"""

    action: str  # "allow" | "ask" | "deny"
    reason: str  # 人类与模型可读的说明原因


@dataclass(frozen=True)
class PermissionRule:
    """单条权限规则。"""

    action: str                                 # "deny" | "ask" | "allow"
    tool: str = "*"                             # 工具名或 "*"
    reason: str = ""                            # 命中时的说明原因
    path_globs: Tuple[str, ...] = ()            # 敏感路径 glob，如 (".env", "secrets/*")
    command_patterns: Tuple[str, ...] = ()      # 危险命令正则，如 (r"\brm\s+-rf\b",)
    path_outside_prefixes: Tuple[str, ...] = () # 安全目录白名单前缀，如 ("src/", "tests/")


def default_coding_policy(
    safe_edit_dirs: Tuple[str, ...] = ("src/", "tests/"),
) -> "PermissionPolicy":
    """返回一个面向 Coding Agent 的默认权限策略。"""
    return PermissionPolicy(
        rules=[
            PermissionRule(
                action="deny",
                tool="*",
                path_globs=(".env", ".env.*", "secrets/*", "*.pem", "*.key"),
                reason="access to sensitive file is denied by policy",
            ),
            PermissionRule(
                action="deny",
                tool="run_shell",
                command_patterns=(
                    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f\b",
                    r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r\b",
                    r"\bcurl\b.*\|\s*(?:ba)?sh\b",
                    r"\bwget\b.*\|\s*(?:ba)?sh\b",
                ),
                reason="dangerous shell command is denied by policy",
            ),
            PermissionRule(
                action="ask",
                tool="edit_file_exact",
                path_outside_prefixes=safe_edit_dirs,
                reason="editing files outside safe directories requires confirmation",
            ),
            PermissionRule(
                action="ask",
                tool="run_shell",
                reason="shell command requires user confirmation",
            ),
            PermissionRule(
                action="allow",
                tool="read_file_lines",
                reason="read-only workspace tool is allowed",
            ),
            PermissionRule(
                action="allow",
                tool="edit_file_exact",
                reason="editing inside safe workspace directories is allowed",
            ),
        ]
    )


def clip_output(text: str, max_chars: int) -> str:
    """将过长的工具输出截断到 max_chars 字符，并附加明确的截断元信息。"""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return (
        text[:max_chars]
        + f"\n... [truncated: showing first {max_chars} of {len(text)} chars, "
        f"{omitted} chars omitted]"
    )


def default_summarizer(task_goal: str, dropped_messages: List[Message]) -> str:
    """确定性的默认历史摘要器，把被压缩的旧轮次整理为结构化摘要块。"""
    results_by_id: Dict[str, str] = {
        str(m.get("tool_call_id")): str(m.get("content") or "")
        for m in dropped_messages
        if m.get("role") == "tool" and m.get("tool_call_id") is not None
    }
    completed: List[str] = []
    pending: List[str] = []

    def _add_unique(bucket: List[str], item: str) -> None:
        if item and item not in bucket:
            bucket.append(item)

    for msg in dropped_messages:
        if msg.get("is_compaction"):
            in_completed = False
            for line in str(msg.get("content") or "").splitlines():
                stripped = line.strip()
                if stripped == "## Completed Actions":
                    in_completed = True
                    continue
                if stripped.startswith("## "):
                    in_completed = False
                elif in_completed and stripped.startswith("- ") and "(no tool actions" not in stripped:
                    _add_unique(completed, stripped[2:].strip())
            continue

        if msg.get("role") != "assistant":
            continue
        calls = msg.get("tool_calls") or []
        if not calls and msg.get("content"):
            snippet = str(msg["content"]).splitlines()[0].strip()[:80]
            if snippet:
                _add_unique(completed, f"assistant note: {snippet}")
            continue

        for call in calls:
            name = str(call.get("name") or "unknown")
            args = call.get("arguments") or {}
            if "rel_path" in args:
                target = str(args["rel_path"])
            elif "path" in args:
                target = str(args["path"])
            elif "command" in args:
                target = str(args["command"])[:50]
            else:
                target = ", ".join(f"{k}={v!r}" for k, v in sorted(args.items()))[:50]

            res = results_by_id.get(str(call.get("id") or ""), "")
            first_line = res.splitlines()[0].strip()[:80] if res else ""
            if res.startswith("DENIED"):
                _add_unique(completed, f"{name}({target}) -> DENIED")
                _add_unique(pending, f"Work around denied action: {name}({target})")
            elif res.startswith("ERROR"):
                _add_unique(completed, f"{name}({target}) -> ERROR")
                _add_unique(pending, f"Retry or fix failed action {name}({target}): {first_line}")
            else:
                _add_unique(completed, f"{name}({target}) -> OK")

    completed_block = (
        "\n".join(f"- {item}" for item in completed)
        if completed
        else "- (no tool actions completed yet)"
    )
    pending_block = (
        "\n".join(f"- {item}" for item in pending)
        if pending
        else "- Continue working toward task goal and verify final changes"
    )
    return (
        "[COMPACTION SUMMARY]\n"
        f"## Task Goal\n{task_goal}\n\n"
        f"## Completed Actions\n{completed_block}\n\n"
        f"## Pending Items\n{pending_block}"
    )


def build_workspace_tools(
    root: Union[str, Path],
    shell_runner: Optional[Callable[[str], str]] = None,
) -> Tools:
    """将 ACI 文件工具绑定到指定工作区根目录，并可选注入受控 shell 执行器。"""
    workspace = Path(root)

    def _read_file_lines(
        rel_path: str,
        start_line: int = 1,
        end_line: Optional[int] = None,
        max_chars: int = 2000,
    ) -> str:
        return read_file_lines(
            workspace, rel_path, start_line=start_line, end_line=end_line, max_chars=max_chars
        )

    def _edit_file_exact(rel_path: str, old_str: str, new_str: str) -> str:
        return edit_file_exact(workspace, rel_path, old_str, new_str)

    tools: Tools = {
        "read_file_lines": _read_file_lines,
        "edit_file_exact": _edit_file_exact,
    }
    if shell_runner is not None:
        def _run_shell(command: str) -> str:
            return shell_runner(command)

        tools["run_shell"] = _run_shell
    return tools


# ---------------------------------------------------------------------------
# 1. ACI 文件工具
# ---------------------------------------------------------------------------
def _resolve_safe_path(root: Union[str, Path], rel_path: str) -> Optional[Path]:
    """将 rel_path 解析到 root 目录内部；越界（含绝对路径、..、符号链接逃逸）返回 None。"""
    if not rel_path or "\x00" in rel_path or Path(rel_path).is_absolute():
        return None
    root_resolved = Path(root).resolve()
    target = (root_resolved / rel_path).resolve()
    try:
        # 用 relative_to 而不是 str.startswith，避免 /tmp/ws_secret 绕过 /tmp/ws
        target.relative_to(root_resolved)
    except ValueError:
        return None
    return target


def read_file_lines(
    root: Union[str, Path],
    rel_path: str,
    start_line: int = 1,
    end_line: Optional[int] = None,
    max_chars: int = 2000,
) -> str:
    """按 1-based 闭区间 [start_line, end_line] 读取工作区内的文件并附加行号。"""
    target = _resolve_safe_path(root, rel_path)
    if target is None:
        return f"ERROR: path traversal denied — '{rel_path}' escapes workspace root"
    if not target.is_file():
        return f"ERROR: file not found: {rel_path}"
    if start_line < 1:
        return f"ERROR: start_line must be >= 1, got {start_line}"
    if end_line is not None and end_line < start_line:
        return f"ERROR: end_line ({end_line}) must be >= start_line ({start_line})"

    lines = target.read_text(encoding="utf-8").splitlines()
    total = len(lines)
    if total == 0:
        return f"{rel_path} (empty file)"
    if start_line > total:
        return f"ERROR: start_line {start_line} exceeds file length ({total} lines)"

    actual_end = total if end_line is None else min(end_line, total)
    numbered = "\n".join(
        f"{lineno}: {line}"
        for lineno, line in enumerate(lines[start_line - 1 : actual_end], start=start_line)
    )
    if max_chars > 0 and len(numbered) > max_chars:
        omitted = len(numbered) - max_chars
        return (
            numbered[:max_chars]
            + f"\n... [truncated: showing first {max_chars} of {len(numbered)} chars, "
            f"{omitted} chars omitted; narrow start_line/end_line to read more]"
        )
    return numbered


def edit_file_exact(
    root: Union[str, Path],
    rel_path: str,
    old_str: str,
    new_str: str,
) -> str:
    """用精确字符串替换编辑工作区内的文件（仅允许恰好匹配 1 次）。"""
    target = _resolve_safe_path(root, rel_path)
    if target is None:
        return f"ERROR: path traversal denied — '{rel_path}' escapes workspace root"
    if not target.is_file():
        return f"ERROR: file not found: {rel_path}"
    if not old_str:
        return "ERROR: old_str must not be empty"

    content = target.read_text(encoding="utf-8")
    count = content.count(old_str)
    if count == 0:
        return (
            f"ERROR: old_str not found in {rel_path}; "
            "read the file first and match exact text including indentation"
        )
    if count > 1:
        return (
            f"ERROR: old_str matched {count} times in {rel_path}; "
            "provide more surrounding context so it matches exactly once"
        )

    updated = content.replace(old_str, new_str, 1)
    target.write_text(updated, encoding="utf-8")

    diff_lines = list(
        difflib.unified_diff(
            content.splitlines(),
            updated.splitlines(),
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            lineterm="",
            n=1,
        )
    )
    if diff_lines:
        return f"OK: edited {rel_path}\n" + "\n".join(diff_lines)
    return f"OK: edited {rel_path} (no diff)"


# ---------------------------------------------------------------------------
# 2. 权限策略与 Pre-Tool Hook
# ---------------------------------------------------------------------------
def _normalize_rel_path(raw_path: str) -> str:
    """将路径规范化为 POSIX 形式，消除反斜杠、冗余斜杠与 .. 段。"""
    cleaned = raw_path.replace("\\", "/").strip()
    if not cleaned:
        return ""
    norm = posixpath.normpath(cleaned)
    while norm.startswith("./"):
        norm = norm[2:]
    return "" if norm == "." else norm


def _matches_path_globs(norm_path: str, globs: Tuple[str, ...]) -> bool:
    if not norm_path:
        return False
    basename = posixpath.basename(norm_path)
    parts = [p for p in norm_path.split("/") if p]
    for pattern in globs:
        if fnmatch.fnmatch(norm_path, pattern):
            return True
        if "/" not in pattern:
            if fnmatch.fnmatch(basename, pattern) or any(fnmatch.fnmatch(p, pattern) for p in parts):
                return True
        elif fnmatch.fnmatch("/" + norm_path, "*/" + pattern):
            return True
    return False


def _is_outside_prefixes(norm_path: str, prefixes: Tuple[str, ...]) -> bool:
    if not norm_path or norm_path.startswith("/") or norm_path == ".." or norm_path.startswith("../"):
        return True
    for raw_prefix in prefixes:
        prefix = _normalize_rel_path(raw_prefix).rstrip("/")
        if not prefix:
            continue
        if norm_path == prefix or norm_path.startswith(prefix + "/"):
            return False
    return True


def _rule_matches(rule: PermissionRule, tool_name: str, args: Dict[str, Any]) -> bool:
    if rule.tool != "*" and rule.tool != tool_name:
        return False

    raw_path = args.get("rel_path")
    if raw_path is None:
        raw_path = args.get("path")
    norm_path = _normalize_rel_path(str(raw_path)) if raw_path is not None else ""

    if rule.path_globs and not _matches_path_globs(norm_path, rule.path_globs):
        return False
    if rule.path_outside_prefixes and not _is_outside_prefixes(norm_path, rule.path_outside_prefixes):
        return False
    if rule.command_patterns:
        command = str(args.get("command") or "")
        if not command or not any(re.search(pat, command, re.IGNORECASE) for pat in rule.command_patterns):
            return False
    return True


class PermissionPolicy:
    """声明式工具权限策略（严格优先级：deny > ask > allow，默认拒绝）。"""

    def __init__(self, rules: Optional[List[PermissionRule]] = None):
        valid = set(_ACTION_PRIORITY)
        for rule in rules or []:
            if rule.action not in valid:
                raise ValueError(f"非法权限动作 {rule.action!r}，仅支持 {sorted(valid)}")
        self.rules: List[PermissionRule] = list(rules or [])

    def evaluate(self, tool_name: str, args: Optional[Dict[str, Any]] = None) -> Decision:
        """评估工具调用权限，严格按 deny > ask > allow 裁决，未命中任何规则时默认拒绝。"""
        safe_args = dict(args or {})
        best: Optional[PermissionRule] = None
        for rule in self.rules:
            if not _rule_matches(rule, tool_name, safe_args):
                continue
            if best is None or _ACTION_PRIORITY[rule.action] > _ACTION_PRIORITY[best.action]:
                best = rule
                if best.action == "deny":
                    break
        if best is None:
            return Decision("deny", f"tool '{tool_name}' is not allowed by policy (default deny)")
        reason = best.reason or f"matched {best.action} rule for '{tool_name}'"
        return Decision(best.action, reason)


# ---------------------------------------------------------------------------
# 3. 结构化历史压缩
# ---------------------------------------------------------------------------
def estimate_tokens(messages: List[Message]) -> int:
    """确定性地估算消息列表的 token 数（近似：每条消息字符数 / 4 + 固定消息开销）。"""
    total = 0
    for msg in messages:
        payload = str(msg.get("content") or "")
        if msg.get("tool_calls"):
            payload += json.dumps(msg["tool_calls"], ensure_ascii=False, sort_keys=True)
        total += max(1, (len(payload) + 3) // 4) + 4
    return total


def compact_history(
    messages: List[Message],
    max_tokens: int,
    keep_recent: int = 4,
    summarizer: Optional[Summarizer] = None,
) -> List[Message]:
    """超预算时压缩较早轮次，保留 system、初始任务目标，且绝不拆散 tool_calls 与 tool 结果。"""
    if estimate_tokens(messages) <= max_tokens:
        return list(messages)

    # 1. 提取必须原样保留的固定前缀：[可选 system, 初始 user 任务目标]
    prefix_end = 0
    if prefix_end < len(messages) and messages[prefix_end].get("role") == "system":
        prefix_end += 1
    task_goal = ""
    if prefix_end < len(messages) and messages[prefix_end].get("role") == "user":
        task_goal = str(messages[prefix_end].get("content") or "")
        prefix_end += 1

    prefix = messages[:prefix_end]
    body = messages[prefix_end:]
    if not body:
        return list(messages)

    # 2. 计算切分点：不能把 tool 结果消息和其前面的 assistant(tool_calls) 拆开
    if keep_recent <= 0:
        split_idx = len(body)
    else:
        split_idx = max(0, len(body) - keep_recent)
        aligned_left = split_idx
        while aligned_left > 0 and body[aligned_left].get("role") == "tool":
            aligned_left -= 1
        if aligned_left > 0:
            split_idx = aligned_left
        else:
            aligned_right = split_idx
            while aligned_right < len(body) and body[aligned_right].get("role") == "tool":
                aligned_right += 1
            split_idx = aligned_right if aligned_right < len(body) else 0

    dropped = body[:split_idx]
    recent = body[split_idx:]
    if not dropped:
        return list(messages)

    summary_fn = summarizer or default_summarizer
    summary_text = summary_fn(task_goal, dropped)
    summary_msg: Message = {
        "role": "user",
        "content": summary_text,
        "is_compaction": True,
    }
    return list(prefix) + [summary_msg] + list(recent)


# ---------------------------------------------------------------------------
# 4. Harness 主循环
# ---------------------------------------------------------------------------
def _execute_tool_safely(tools: Tools, name: str, args: Dict[str, Any]) -> str:
    if name not in tools:
        available = ", ".join(sorted(tools)) or "(none)"
        return f"ERROR: unknown tool '{name}'. Available tools: {available}"
    try:
        return str(tools[name](**args))
    except Exception as exc:  # 只捕获 Exception，不吞 KeyboardInterrupt
        return f"ERROR: {type(exc).__name__}: {exc}"


def run_harness(
    llm: Callable[..., Dict[str, Any]],
    tools: Tools,
    task: str,
    policy: Optional[PermissionPolicy] = None,
    *,
    system_prompt: Optional[str] = None,
    confirm_fn: Optional[ConfirmFn] = None,
    max_steps: int = 12,
    max_tokens: int = 2000,
    keep_recent: int = 4,
    max_tool_output_chars: int = 1500,
    summarizer: Optional[Summarizer] = None,
) -> HarnessResult:
    """运行 Coding Agent Harness 主循环。"""
    active_policy = policy if policy is not None else default_coding_policy()
    messages: List[Message] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": task})

    tool_names = list(tools)
    compactions = 0
    denied_calls: List[Dict[str, Any]] = []

    for step in range(1, max_steps + 1):
        # 1. 调用模型前检查 token 预算并触发结构化压缩
        if estimate_tokens(messages) > max_tokens:
            compacted = compact_history(
                messages,
                max_tokens=max_tokens,
                keep_recent=keep_recent,
                summarizer=summarizer,
            )
            if compacted != messages:
                messages = compacted
                compactions += 1

        # 2. 调用 LLM 并记录 assistant 消息
        response = llm(messages, tool_names)
        calls = response.get("tool_calls") or []
        messages.append({
            "role": "assistant",
            "content": response.get("content"),
            "tool_calls": calls,
        })
        if not calls:
            return HarnessResult(
                final_text=response.get("content") or "",
                messages=messages,
                steps=step,
                compactions=compactions,
                denied_calls=denied_calls,
            )

        # 3. 逐个通过 Pre-Tool Hook 检查、执行工具并截断输出
        for call in calls:
            call_id = call["id"]
            name = str(call.get("name") or "")
            args = dict(call.get("arguments") or {})
            decision = active_policy.evaluate(name, args)

            if decision.action == "deny":
                output = f"DENIED: {decision.reason}"
                denied_calls.append({
                    "id": call_id,
                    "name": name,
                    "arguments": args,
                    "reason": decision.reason,
                })
            elif decision.action == "ask":
                approved = bool(confirm_fn(call)) if confirm_fn is not None else False
                if not approved:
                    reason = f"DENIED by user: {decision.reason}"
                    output = reason
                    denied_calls.append({
                        "id": call_id,
                        "name": name,
                        "arguments": args,
                        "reason": reason,
                    })
                else:
                    raw = _execute_tool_safely(tools, name, args)
                    output = clip_output(raw, max_tool_output_chars)
            else:
                raw = _execute_tool_safely(tools, name, args)
                output = clip_output(raw, max_tool_output_chars)

            messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": output,
            })

    raise StepLimitExceeded(max_steps, messages)
