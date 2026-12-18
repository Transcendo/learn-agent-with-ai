"""最小 Coding Agent Harness —— 你要完成的文件。

共 6 个 TODO（按推荐实现顺序排列）：
  1. read_file_lines       —— ACI 按行号读取文件（防路径穿越 + 截断元信息）
  2. edit_file_exact       —— ACI 精确单次匹配替换（拒绝空串 / 0 次 / 多次歧义匹配）
  3. PermissionPolicy.evaluate —— 权限策略评估（严格优先级 deny > ask > allow，默认拒绝）
  4. estimate_tokens       —— 确定性 token 估算（含 tool_calls 开销）
  5. compact_history       —— 结构化历史压缩（保留 system、初始目标，且绝不拆散 tool_calls 与 tool 结果）
  6. run_harness           —— Harness 主循环（预压缩、权限钩子、输出截断、步数上限）

辅助数据结构与工具（Decision、PermissionRule、default_coding_policy、default_summarizer、
clip_output、build_workspace_tools、StepLimitExceeded、HarnessResult）已经提供。

消息格式（中性格式，与 ex.agent.mini-loop 兼容）：
    {"role": "system", "content": str}
    {"role": "user", "content": str}
    {"role": "assistant", "content": str | None, "tool_calls": [ToolCall, ...]}
    {"role": "tool", "tool_call_id": str, "content": str}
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


# ---------------------------------------------------------------------------
# 已提供的数据结构与辅助函数
# ---------------------------------------------------------------------------
class StepLimitExceeded(RuntimeError):
    """模型在 max_steps 次调用内都没有给出最终回复。（已提供）"""

    def __init__(self, max_steps: int, messages: List[Message]):
        super().__init__(f"超过步数上限 {max_steps}：模型仍在请求工具调用")
        self.max_steps = max_steps
        self.messages = messages


@dataclass
class HarnessResult:
    """run_harness 的返回值。（已提供）"""

    final_text: str                     # 模型最终回复的文本
    messages: List[Message]             # 结束时的消息历史（可能已经过压缩）
    steps: int                          # 调用 LLM 的总次数
    compactions: int                    # 自动触发历史压缩的次数
    denied_calls: List[Dict[str, Any]]  # 被策略或用户拒绝的工具调用记录


@dataclass(frozen=True)
class Decision:
    """权限策略评估结果。（已提供）"""

    action: str  # "allow" | "ask" | "deny"
    reason: str  # 人类与模型可读的说明原因


@dataclass(frozen=True)
class PermissionRule:
    """单条权限规则。（已提供）

    一条规则的所有非空条件必须同时满足才算命中（逻辑 AND）：
      - tool: 工具名精确匹配，或 "*" 匹配任意工具
      - path_globs: 非空时，规范化 args 中的路径（优先取 "rel_path"，否则取 "path"），
        只要匹配任一 glob 即满足（不含 "/" 的模式同时匹配文件名/路径段，例如 ".env" 可匹配 "config/.env"）
      - path_outside_prefixes: 非空时，路径为空、绝对路径、以 ".." 逃逸、
        或不在这些安全目录前缀下（如 ("src/", "tests/")）时满足
      - command_patterns: 非空时，对 args["command"] 做忽略大小写的正则 re.search，
        命中任一模式即满足
    """

    action: str                                 # "deny" | "ask" | "allow"
    tool: str = "*"                             # 工具名或 "*"
    reason: str = ""                            # 命中时的说明原因
    path_globs: Tuple[str, ...] = ()            # 敏感路径 glob，如 (".env", "secrets/*")
    command_patterns: Tuple[str, ...] = ()      # 危险命令正则，如 (r"\brm\s+-rf\b",)
    path_outside_prefixes: Tuple[str, ...] = () # 安全目录白名单前缀，如 ("src/", "tests/")


def default_coding_policy(
    safe_edit_dirs: Tuple[str, ...] = ("src/", "tests/"),
) -> "PermissionPolicy":
    """返回一个面向 Coding Agent 的默认权限策略。（已提供）

    - deny: 敏感文件（.env、secrets/*、*.pem、*.key）与高危 shell 命令（rm -rf、curl | sh 等）
    - ask:  在安全子目录（默认 src/、tests/）之外执行 edit_file_exact，以及所有 run_shell
    - allow: 工作区内的只读工具 read_file_lines，以及安全目录内的 edit_file_exact
    - 未命中任何规则的未知工具：默认拒绝（default deny）
    """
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
    """将过长的工具输出截断到 max_chars 字符，并附加明确的截断元信息。（已提供）"""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return (
        text[:max_chars]
        + f"\n... [truncated: showing first {max_chars} of {len(text)} chars, "
        f"{omitted} chars omitted]"
    )


def default_summarizer(task_goal: str, dropped_messages: List[Message]) -> str:
    """确定性的默认历史摘要器，把被压缩的旧轮次整理为结构化摘要块。（已提供）

    包含三个固定分段：Task Goal / Completed Actions / Pending Items。
    若 dropped_messages 中包含早先的压缩摘要（is_compaction=True），会继承其中的已完成项。
    """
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
    """将 ACI 文件工具绑定到指定工作区根目录，并可选注入受控 shell 执行器。（已提供）"""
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
# 1. ACI 文件工具（TODO 1 & TODO 2）
# ---------------------------------------------------------------------------
def read_file_lines(
    root: Union[str, Path],
    rel_path: str,
    start_line: int = 1,
    end_line: Optional[int] = None,
    max_chars: int = 2000,
) -> str:
    """按 1-based 闭区间 [start_line, end_line] 读取工作区内的文件并附加行号。

    必须满足的 ACI 不变量：
      1. 路径穿越防护：解析 root 与目标路径（含消除 ".."、绝对路径、符号链接逃逸，
         且不能落入兄弟目录前缀陷阱如 /tmp/ws_secret）；一旦越界，返回以 "ERROR:"
         开头的错误字符串，绝不读取 root 之外的文件。
      2. 文件与范围校验：
         - 文件不存在或不是普通文件 -> 返回 "ERROR: file not found: ..."
         - start_line < 1 -> 返回 "ERROR: ..."
         - end_line is not None 且 end_line < start_line -> 返回 "ERROR: ..."
         - 空文件可返回提示信息（如 "<rel_path> (empty file)"）；
           非空文件但 start_line > 总行数 -> 返回 "ERROR: ..."
         - end_line 超出总行数时自动钳位到文件末尾（这是 coding agent 的正常用法）。
      3. 行号格式：每行格式为 "<行号>: <原行内容>"，用 "\\n" 拼接（例如 "1: def f():"）。
      4. 长度截断：若结果长度超过 max_chars，截断并附带明确的截断元信息
         （需包含 "truncated" 及省略/总字符数信息，引导模型缩小 start_line/end_line）。
    """
    # TODO 1: 实现路径穿越检查、1-based 闭区间读取与 max_chars 截断
    raise NotImplementedError("TODO: 实现 read_file_lines")


def edit_file_exact(
    root: Union[str, Path],
    rel_path: str,
    old_str: str,
    new_str: str,
) -> str:
    """用精确字符串替换编辑工作区内的文件（仅允许恰好匹配 1 次）。

    必须满足的 ACI 不变量：
      1. 路径穿越防护：越界时返回 "ERROR: ..."，绝不读取或修改 root 之外的文件。
      2. 文件不存在或不是普通文件 -> 返回 "ERROR: file not found: ..."。
      3. 空串拒绝：old_str 为空字符串时返回 "ERROR: ..."，绝不修改文件。
      4. 0 次匹配拒绝：content.count(old_str) == 0 时，返回包含 "not found" 的
         "ERROR: ..." 字符串，绝不修改文件。
      5. 歧义匹配拒绝（核心 ACI 不变量）：content.count(old_str) > 1 时，
         返回以 "ERROR:" 开头、包含实际匹配次数（如 "matched 3 times"）并提示补充上下文的
         字符串，绝不修改文件。
      6. 精确单次替换：恰好匹配 1 次时，仅替换该处并写回文件，返回以 "OK" 开头、
         包含文件路径 rel_path 及简洁 diff / 变更确认的字符串。
    """
    # TODO 2: 实现路径穿越检查、单次精确匹配校验与文件写回
    raise NotImplementedError("TODO: 实现 edit_file_exact")


# ---------------------------------------------------------------------------
# 2. 权限策略与 Pre-Tool Hook（TODO 3）
# ---------------------------------------------------------------------------
class PermissionPolicy:
    """声明式工具权限策略（支持 deny / ask / allow 与严格优先级）。"""

    def __init__(self, rules: Optional[List[PermissionRule]] = None):
        valid = {"deny", "ask", "allow"}
        for rule in rules or []:
            if rule.action not in valid:
                raise ValueError(f"非法权限动作 {rule.action!r}，仅支持 {sorted(valid)}")
        self.rules: List[PermissionRule] = list(rules or [])

    def evaluate(self, tool_name: str, args: Optional[Dict[str, Any]] = None) -> Decision:
        """评估一次工具调用的权限决策。

        必须满足的规则：
          1. 无论 self.rules 的注册顺序如何，严格按优先级裁决：
             deny > ask > allow。
          2. 没有任何规则命中时，默认拒绝（default deny）：
             返回 Decision("deny", ...)。
          3. 路径匹配前先做 POSIX 规范化（把 "\\" 转 "/"，用 posixpath.normpath
             消除 "./" 与 "src/../.env" 这类绕过手法）。
          4. path_outside_prefixes 判定安全目录前缀时要防止前缀边界绕过
             （例如 "src_evil/a.py" 不属于安全目录 "src/"）。
          5. command_patterns 对 args["command"] 做忽略大小写的 re.search。
        """
        # TODO 3: 实现规则匹配与 deny > ask > allow 严格优先级裁决
        raise NotImplementedError("TODO: 实现 PermissionPolicy.evaluate")


# ---------------------------------------------------------------------------
# 3. 结构化历史压缩（TODO 4 & TODO 5）
# ---------------------------------------------------------------------------
def estimate_tokens(messages: List[Message]) -> int:
    """确定性地估算消息列表的 token 总数。

    要求：
      - 空列表返回 0。
      - 确定性、单调递增：消息越多、文本越长、tool_calls 参数越长，估算值越大。
      - 同时计入每条消息的 content 与 tool_calls（可用 json.dumps 序列化），
        近似按字符数 / 4 加上每条消息的固定开销（例如 +4）。
    """
    # TODO 4: 实现确定性 token 估算
    raise NotImplementedError("TODO: 实现 estimate_tokens")


def compact_history(
    messages: List[Message],
    max_tokens: int,
    keep_recent: int = 4,
    summarizer: Optional[Summarizer] = None,
) -> List[Message]:
    """当消息总 token 超过 max_tokens 时，压缩较早的对话轮次。

    必须满足的不变量：
      1. 若 estimate_tokens(messages) <= max_tokens，直接返回 list(messages)（不压缩）。
      2. 保留固定前缀：
         - 若存在开头的 system 消息，原样保留；
         - 原样保留第一条 user 消息（即原始任务目标）。
      3. 将其余消息（body）切分为 dropped（较早轮次）与 recent（最近约 keep_recent 条）：
         - **绝不能拆散 assistant(tool_calls) 与其紧随的 tool 结果消息！**
         - 切分点如果落在 role == "tool" 的消息上，需向前对齐到对应的 assistant 消息；
           若向前会退到 0 导致 dropped 为空，则尝试向右跳过第一个完整原子组，
           确保既不产生孤立 tool 消息，又能在存在多个原子组时真正完成压缩。
         - 若 body 仅剩单个不可切分的原子组（dropped 为空），原样返回 list(messages)。
      4. 使用 (summarizer or default_summarizer)(task_goal, dropped) 生成结构化摘要，
         以一条消息 {"role": "user", "content": summary_text, "is_compaction": True}
         插入在固定前缀与 recent 之间。
    """
    # TODO 5: 实现保持工具调用配对完整性的结构化历史压缩
    raise NotImplementedError("TODO: 实现 compact_history")


# ---------------------------------------------------------------------------
# 4. Harness 主循环（TODO 6）
# ---------------------------------------------------------------------------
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
    """运行 Coding Agent Harness 主循环。

    参数：
        llm: 假模型或 LLM 回调，llm(messages, tool_names) -> response
        tools: 工具名 -> Python 可调用对象
        task: 用户任务描述
        policy: 权限策略；为 None 时使用 default_coding_policy()
        system_prompt: 可选系统提示词，非空时作为 messages[0]
        confirm_fn: 当策略判定 "ask" 时调用 confirm_fn(call) -> bool；
                    为 None（无头模式）时视为拒绝
        max_steps: 最多调用 LLM 的次数，超限抛出 StepLimitExceeded
        max_tokens: 每次调用 LLM 前的上下文 token 预算，超限时自动调用 compact_history
        keep_recent: 历史压缩时尽量保留的最近消息数
        max_tool_output_chars: 单次工具输出最大字符数（超过用 clip_output 截断）
        summarizer: 可选自定义摘要函数，透传给 compact_history

    每一步（step = 1 .. max_steps）：
      1. 预压缩检查：若 estimate_tokens(messages) > max_tokens，调用 compact_history；
         仅当历史确实发生变化时，更新 messages 且 compactions += 1。
      2. 调用 llm(messages, list(tools))，把 assistant 回复追加进 messages。
      3. 若回复没有 tool_calls，返回 HarnessResult。
      4. 对每个 tool_call 按顺序执行 Pre-Tool Hook：
         - policy.evaluate(name, args)：
           * "deny": 不执行工具，记录到 denied_calls，回填 "DENIED: <reason>"
           * "ask": 调用 confirm_fn(call)（若 confirm_fn 为 None 则视为 False）；
                    拒绝时不执行工具，记录到 denied_calls，回填 "DENIED by user: <reason>"；
                    同意时继续执行工具
           * "allow": 执行工具
         - 工具执行需防御未知工具与运行时异常（返回 "ERROR: ..."，绝不崩溃），
           并用 clip_output(raw_output, max_tool_output_chars) 截断过长输出。
         - 将结果追加为 {"role": "tool", "tool_call_id": call["id"], "content": output}。
      5. 用完 max_steps 次调用仍未得到最终回复，抛出 StepLimitExceeded(max_steps, messages)。
    """
    # TODO 6: 组装预压缩、权限钩子、工具执行与输出截断的完整 Harness 循环
    raise NotImplementedError("TODO: 实现 run_harness")
