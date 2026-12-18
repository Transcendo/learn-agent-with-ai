"""主从 Agent 上下文隔离派发与结构化摘要回传 —— 参考实现。"""
from __future__ import annotations

import concurrent.futures
import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

Message = Dict[str, Any]
LLMCallable = Callable[[List[Message], Optional[List[str]]], Dict[str, Any]]

VALID_STATUSES = ("ok", "partial", "error")
REQUIRED_REPORT_KEYS = ("status", "summary", "findings", "open_questions")
MAX_EVIDENCE_CHARS = 160

SUBAGENT_SYSTEM_PROMPT = (
    "You are a read-only research subagent running in an isolated context window. "
    "Investigate the assigned goal within scope using ONLY read-only tools. "
    "Do NOT attempt write operations. When finished, reply ONLY with a JSON object "
    "matching schema: "
    '{"status": "ok|partial|error", "summary": "<concise conclusion>", '
    '"findings": [{"file": "<path>", "line": 1, "evidence": "<short snippet>"}], '
    '"open_questions": ["<optional follow-up>"]}. '
    "Never dump raw file contents."
)


class HandoffSchemaError(ValueError):
    """子 Agent 回传内容不符合结构化摘要契约。"""


class StepLimitExceeded(RuntimeError):
    """主 Agent 在 max_steps 次调用内仍未给出最终回复。"""

    def __init__(self, max_steps: int, messages: List[Message]) -> None:
        super().__init__(f"主 Agent 超过步数上限 {max_steps}：仍在请求工具调用")
        self.max_steps = max_steps
        self.messages = messages


@dataclass(frozen=True)
class ToolSpec:
    """工具定义与只读权限标记。"""

    name: str
    func: Callable[..., Any]
    read_only: bool = True
    description: str = ""


@dataclass
class SubagentReport:
    """子 Agent 的结构化摘要报告。"""

    status: str
    summary: str
    findings: List[Dict[str, Any]]
    open_questions: List[str]
    steps: int = 0
    subagent_tokens: int = 0
    raw_tool_tokens: int = 0
    truncated: bool = False
    messages: List[Message] = field(default_factory=list)

    def to_handoff_dict(self) -> Dict[str, Any]:
        """仅导出允许进入主 Agent 上下文的结构化契约字段。"""
        return {
            "status": self.status,
            "summary": self.summary,
            "findings": copy.deepcopy(self.findings),
            "open_questions": list(self.open_questions),
        }


@dataclass
class ContextMetrics:
    """主从协作上下文与 token 量化指标。"""

    parent_tokens: int = 0
    parent_peak_tokens: int = 0
    subagent_tokens: int = 0
    raw_tool_tokens_absorbed: int = 0
    handoff_tokens_returned: int = 0
    parent_raw_tool_tokens: int = 0
    contamination_ratio: float = 0.0
    noise_shielded_ratio: float = 0.0


@dataclass
class OrchestratorResult:
    """run_orchestrator 的返回值。"""

    final_text: str
    messages: List[Message]
    steps: int
    subagent_reports: List[SubagentReport]
    metrics: ContextMetrics


@dataclass
class ComparisonResult:
    """compare_single_vs_subagent 的量化对比报告。"""

    single_result: OrchestratorResult
    subagent_result: OrchestratorResult
    single_parent_peak_tokens: int
    subagent_parent_peak_tokens: int
    parent_peak_savings_ratio: float
    parent_total_savings_ratio: float
    contamination_reduction: float
    noise_shielded_ratio: float
    single_total_tokens: int
    subagent_total_tokens: int


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """确定性估算字符串的 token 数（约 4 字符 ≈ 1 token，无第三方依赖）。"""
    if not text:
        return 0
    return (len(text) + 3) // 4


def estimate_messages_tokens(messages: Sequence[Message]) -> int:
    """确定性估算一组消息送入模型时的上下文 token 数。"""
    return sum(
        estimate_tokens(json.dumps(m, ensure_ascii=False, sort_keys=True))
        for m in messages
    )


def compact_whitespace(text: str) -> str:
    """将多行文本与连续空白折叠为单行紧凑文本，防止原始多行文件块混入摘要。"""
    return re.sub(r"\s+", " ", text).strip()


def truncate_text(text: str, max_chars: int) -> Tuple[str, bool]:
    """按字符上限截断文本，返回 (截断后文本, 是否发生截断)。"""
    if max_chars <= 0:
        return "", bool(text)
    if len(text) <= max_chars:
        return text, False
    if max_chars <= 3:
        return text[:max_chars], True
    return text[: max_chars - 3] + "...", True


def compute_context_metrics(
    *,
    parent_tokens: int,
    parent_peak_tokens: int,
    subagent_reports: Sequence[SubagentReport],
    handoff_tokens_returned: int,
    parent_raw_tool_tokens: int,
) -> ContextMetrics:
    """汇总主/子 Agent 的上下文指标与污染/隔离比率。"""
    subagent_tokens = sum(r.subagent_tokens for r in subagent_reports)
    raw_tool_tokens_absorbed = sum(r.raw_tool_tokens for r in subagent_reports)
    contamination_ratio = (
        round(min(1.0, parent_raw_tool_tokens / parent_peak_tokens), 4)
        if parent_peak_tokens > 0
        else 0.0
    )
    total_raw = raw_tool_tokens_absorbed + parent_raw_tool_tokens
    shielded = max(0, raw_tool_tokens_absorbed - handoff_tokens_returned)
    noise_shielded_ratio = round(shielded / total_raw, 4) if total_raw > 0 else 0.0
    return ContextMetrics(
        parent_tokens=parent_tokens,
        parent_peak_tokens=parent_peak_tokens,
        subagent_tokens=subagent_tokens,
        raw_tool_tokens_absorbed=raw_tool_tokens_absorbed,
        handoff_tokens_returned=handoff_tokens_returned,
        parent_raw_tool_tokens=parent_raw_tool_tokens,
        contamination_ratio=contamination_ratio,
        noise_shielded_ratio=noise_shielded_ratio,
    )


def resolve_subagent_llm(
    parent_llm: Any,
    subagent_llm: Optional[Any],
    scope: str = "",
) -> LLMCallable:
    """为一次子 Agent 派发解析对应的 LLM 可调用对象。"""
    candidate = subagent_llm if subagent_llm is not None else parent_llm
    if (
        getattr(candidate, "has_subagent_scripts", False)
        and callable(getattr(candidate, "spawn_subagent_llm", None))
    ):
        return candidate.spawn_subagent_llm(scope)
    if subagent_llm is not None:
        return subagent_llm
    raise ValueError("未提供 subagent_llm，且 parent_llm 未配置 subagent_scripts")


def _dump_compact_json(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# 核心实现
# ---------------------------------------------------------------------------

def filter_read_only_tools(tools: Dict[str, ToolSpec]) -> Dict[str, ToolSpec]:
    """返回仅包含只读工具（spec.read_only is True）的新字典。"""
    return {name: spec for name, spec in tools.items() if spec.read_only is True}


def parse_handoff_report(raw_text: str, max_summary_chars: int = 600) -> SubagentReport:
    """解析并严格校验子 Agent 返回的结构化 JSON 报告，同时清洗与裁剪超预算字段。"""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise HandoffSchemaError("子 Agent 输出为空，期望结构化 JSON 报告")

    text = raw_text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    try:
        data = json.loads(text)
    except ValueError as exc:
        raise HandoffSchemaError(f"无法解析为合法 JSON：{exc}") from exc

    if not isinstance(data, dict):
        raise HandoffSchemaError(f"顶层必须是 JSON 对象，实际为 {type(data).__name__}")

    missing = [k for k in REQUIRED_REPORT_KEYS if k not in data]
    if missing:
        raise HandoffSchemaError(f"缺少必填字段：{', '.join(missing)}")

    status = data["status"]
    if not isinstance(status, str) or status not in VALID_STATUSES:
        raise HandoffSchemaError(f"status 非法：{status!r}，允许值为 {VALID_STATUSES}")

    raw_summary = data["summary"]
    if not isinstance(raw_summary, str) or not raw_summary.strip():
        raise HandoffSchemaError("summary 必须是非空字符串")
    summary, summary_truncated = truncate_text(compact_whitespace(raw_summary), max_summary_chars)
    truncated = summary_truncated

    raw_findings = data["findings"]
    if not isinstance(raw_findings, list):
        raise HandoffSchemaError("findings 必须是列表")

    findings: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_findings):
        if not isinstance(item, dict):
            raise HandoffSchemaError(f"findings[{idx}] 必须是对象")
        file_path = item.get("file")
        line_no = item.get("line")
        evidence_raw = item.get("evidence")
        if not isinstance(file_path, str) or not file_path.strip():
            raise HandoffSchemaError(f"findings[{idx}].file 必须是非空字符串")
        if isinstance(line_no, bool) or not isinstance(line_no, int) or line_no < 1:
            raise HandoffSchemaError(f"findings[{idx}].line 必须是 >= 1 的整数，实际为 {line_no!r}")
        if not isinstance(evidence_raw, str):
            raise HandoffSchemaError(f"findings[{idx}].evidence 必须是字符串")
        evidence, ev_trunc = truncate_text(compact_whitespace(evidence_raw), MAX_EVIDENCE_CHARS)
        truncated = truncated or ev_trunc
        findings.append({
            "file": compact_whitespace(file_path),
            "line": line_no,
            "evidence": evidence,
        })

    raw_questions = data["open_questions"]
    if not isinstance(raw_questions, list) or any(not isinstance(q, str) for q in raw_questions):
        raise HandoffSchemaError("open_questions 必须是字符串列表")
    open_questions = [q for q in (compact_whitespace(x) for x in raw_questions) if q]

    return SubagentReport(
        status=status,
        summary=summary,
        findings=findings,
        open_questions=open_questions,
        truncated=truncated,
    )


def format_handoff_payload(report: SubagentReport, max_chars: int = 1200) -> str:
    """将 SubagentReport 序列化为合法且满足 max_chars 预算的紧凑 JSON 字符串。"""
    base = report.to_handoff_dict()
    cleaned_findings: List[Dict[str, Any]] = []
    for item in base["findings"]:
        ev, _ = truncate_text(compact_whitespace(str(item.get("evidence", ""))), MAX_EVIDENCE_CHARS)
        cleaned_findings.append({
            "file": compact_whitespace(str(item.get("file", ""))),
            "line": int(item.get("line", 1)),
            "evidence": ev,
        })

    payload: Dict[str, Any] = {
        "status": str(base["status"]),
        "summary": compact_whitespace(str(base["summary"])),
        "findings": cleaned_findings,
        "open_questions": [
            q for q in (compact_whitespace(str(x)) for x in base["open_questions"]) if q
        ],
    }

    encoded = _dump_compact_json(payload)
    if len(encoded) <= max_chars:
        return encoded

    # 1. 先丢弃尾部 open_questions
    while payload["open_questions"] and len(_dump_compact_json(payload)) > max_chars:
        payload["open_questions"].pop()

    # 2. 再从尾部裁剪 findings；仅剩最后一条时尝试缩短 evidence，仍超则移除
    while payload["findings"] and len(_dump_compact_json(payload)) > max_chars:
        if len(payload["findings"]) > 1:
            payload["findings"].pop()
        else:
            only = payload["findings"][0]
            if len(only["evidence"]) > 32:
                only["evidence"], _ = truncate_text(only["evidence"], 32)
            else:
                payload["findings"].pop()

    # 3. 如仍超限，逐步压缩 summary（兼顾 JSON 转义开销）
    encoded = _dump_compact_json(payload)
    if len(encoded) > max_chars:
        original_summary = payload["summary"]
        skeleton_len = len(_dump_compact_json({**payload, "summary": ""}))
        budget = max(0, max_chars - skeleton_len)
        while budget >= 0:
            payload["summary"], _ = truncate_text(original_summary, budget)
            encoded = _dump_compact_json(payload)
            if len(encoded) <= max_chars or budget == 0:
                break
            budget -= max(1, len(encoded) - max_chars)

    return _dump_compact_json(payload)


def _apply_output_budget(report: SubagentReport, max_output_chars: int) -> SubagentReport:
    """确保 report 本身也符合 max_output_chars 输出预算，同步 truncated 标记。"""
    raw_len = len(_dump_compact_json(report.to_handoff_dict()))
    if raw_len <= max_output_chars:
        return report
    trimmed = json.loads(format_handoff_payload(report, max_chars=max_output_chars))
    report.summary = trimmed["summary"]
    report.findings = trimmed["findings"]
    report.open_questions = trimmed["open_questions"]
    report.truncated = True
    return report


def _execute_subagent_tool(
    all_tools: Dict[str, ToolSpec],
    ro_tools: Dict[str, ToolSpec],
    call: Dict[str, Any],
    max_tool_result_chars: int,
) -> Tuple[str, bool]:
    """在只读权限边界内执行单个子 Agent 工具调用，返回 (文本结果, 是否计入只读原始输出)。"""
    name = call.get("name")
    if name in all_tools and not all_tools[name].read_only:
        return (
            f"ERROR: permission denied — write tool '{name}' is not allowed in read-only subagent",
            False,
        )
    if name not in ro_tools:
        available = ", ".join(sorted(ro_tools)) or "(none)"
        return f"ERROR: unknown tool '{name}'. Available read-only tools: {available}", False

    try:
        raw = ro_tools[name].func(**(call.get("arguments") or {}))
    except Exception as exc:
        return f"ERROR: {type(exc).__name__}: {exc}", False

    text = str(raw)
    if len(text) > max_tool_result_chars:
        suffix = "\n...[truncated]"
        cut = max(0, max_tool_result_chars - len(suffix))
        text = text[:cut] + suffix
    return text, True


def run_subagent(
    llm: LLMCallable,
    tools: Dict[str, ToolSpec],
    goal: str,
    scope: str = "",
    *,
    max_steps: int = 5,
    max_output_chars: int = 1200,
    max_summary_chars: int = 600,
    max_tool_result_chars: int = 4000,
) -> SubagentReport:
    """在全新隔离上下文中运行只读探索子 Agent，步数耗尽时返回有界 partial 报告。"""
    if max_steps < 1:
        raise ValueError("max_steps 必须 >= 1")

    ro_tools = filter_read_only_tools(tools)
    tool_names = sorted(ro_tools)

    brief = f"Goal: {goal}\nScope: {scope or '(entire repository)'}"
    messages: List[Message] = [
        {"role": "system", "content": SUBAGENT_SYSTEM_PROMPT},
        {"role": "user", "content": brief},
    ]

    subagent_tokens = 0
    raw_tool_tokens = 0
    tools_used: List[str] = []

    for step in range(1, max_steps + 1):
        subagent_tokens += estimate_messages_tokens(messages)
        response = llm(messages, tool_names)
        calls = response.get("tool_calls") or []
        messages.append({
            "role": "assistant",
            "content": response.get("content"),
            "tool_calls": calls,
        })

        if calls:
            for call in calls:
                name = str(call.get("name") or "")
                if name and name not in tools_used:
                    tools_used.append(name)
                tool_out, count_raw = _execute_subagent_tool(
                    tools, ro_tools, call, max_tool_result_chars
                )
                if count_raw:
                    raw_tool_tokens += estimate_tokens(tool_out)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": tool_out,
                })
            continue

        # 模型未请求工具调用 → 严格校验结构化 JSON 契约
        raw_content = response.get("content") or ""
        try:
            report = parse_handoff_report(raw_content, max_summary_chars=max_summary_chars)
        except HandoffSchemaError as err:
            if step < max_steps:
                messages.append({
                    "role": "user",
                    "content": (
                        f"ERROR: invalid handoff JSON ({err}). "
                        "Reply ONLY with valid JSON containing keys: "
                        "status, summary, findings, open_questions."
                    ),
                })
                continue
            err_summary, _ = truncate_text(
                compact_whitespace(f"子 Agent 输出不符合结构化摘要契约：{err}"),
                max_summary_chars,
            )
            fallback = SubagentReport(
                status="error",
                summary=err_summary,
                findings=[],
                open_questions=[f"子 Agent 未能按 JSON 契约返回结论，目标：{compact_whitespace(goal)}"],
                steps=step,
                subagent_tokens=subagent_tokens,
                raw_tool_tokens=raw_tool_tokens,
                truncated=True,
                messages=messages,
            )
            return _apply_output_budget(fallback, max_output_chars)

        report.steps = step
        report.subagent_tokens = subagent_tokens
        report.raw_tool_tokens = raw_tool_tokens
        report.messages = messages
        return _apply_output_budget(report, max_output_chars)

    # 步数耗尽仍未结束 → 合成有界 partial 报告，绝不崩溃主 Agent
    used_str = ", ".join(tools_used) if tools_used else "none"
    partial_summary, _ = truncate_text(
        compact_whitespace(
            f"子 Agent 达到步数上限（{max_steps} 步），未完成全部排查：{goal}（已使用工具：{used_str}）"
        ),
        max_summary_chars,
    )
    partial_report = SubagentReport(
        status="partial",
        summary=partial_summary,
        findings=[],
        open_questions=[
            f"子 Agent 达到步数上限（{max_steps} 步），请缩小 scope 或增加预算继续排查：{compact_whitespace(goal)}"
        ],
        steps=max_steps,
        subagent_tokens=subagent_tokens,
        raw_tool_tokens=raw_tool_tokens,
        truncated=True,
        messages=messages,
    )
    return _apply_output_budget(partial_report, max_output_chars)


def _execute_direct_tool(tools: Dict[str, ToolSpec], call: Dict[str, Any]) -> Tuple[str, bool]:
    """在主 Agent 侧执行一个直接工具调用，返回 (输出字符串, 是否为只读探索输出)。"""
    name = call.get("name")
    if name not in tools:
        available = ", ".join(sorted(tools)) or "(none)"
        return f"ERROR: unknown tool '{name}'. Available tools: {available}", False
    spec = tools[name]
    try:
        out = spec.func(**(call.get("arguments") or {}))
    except Exception as exc:
        return f"ERROR: {type(exc).__name__}: {exc}", False
    return str(out), bool(spec.read_only)


def _parse_delegate_args(call: Dict[str, Any]) -> Tuple[str, str]:
    """校验 delegate_research 参数。"""
    args = call.get("arguments") or {}
    if not isinstance(args, dict):
        raise TypeError("delegate_research 参数必须是字典")
    unexpected = set(args) - {"goal", "scope"}
    if unexpected:
        raise TypeError(f"delegate_research 收到未预期参数：{sorted(unexpected)}")
    goal = args.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        raise TypeError("delegate_research 缺少非空字符串参数 goal")
    scope = args.get("scope", "")
    if scope is None:
        scope = ""
    if not isinstance(scope, str):
        raise TypeError("delegate_research 的 scope 必须是字符串")
    return goal, scope


def run_orchestrator(
    parent_llm: LLMCallable,
    tools: Dict[str, ToolSpec],
    task: str,
    *,
    subagent_llm: Optional[LLMCallable] = None,
    max_steps: int = 8,
    subagent_max_steps: int = 5,
    subagent_max_output_chars: int = 1200,
    max_summary_chars: int = 600,
    enable_delegation: bool = True,
    parallel_delegation: bool = False,
) -> OrchestratorResult:
    """运行主 Agent 编排循环，支持 delegate_research 委派、并行探索与上下文指标统计。"""
    if max_steps < 1:
        raise ValueError("max_steps 必须 >= 1")

    messages: List[Message] = [{"role": "user", "content": task}]
    parent_tool_names = sorted(
        set(tools.keys()) | ({"delegate_research"} if enable_delegation else set())
    )

    parent_tokens = 0
    parent_peak_tokens = 0
    handoff_tokens_returned = 0
    parent_raw_tool_tokens = 0
    subagent_reports: List[SubagentReport] = []

    def _run_one_delegation(child_llm: LLMCallable, goal: str, scope: str) -> Tuple[str, SubagentReport]:
        report = run_subagent(
            child_llm,
            tools,
            goal,
            scope,
            max_steps=subagent_max_steps,
            max_output_chars=subagent_max_output_chars,
            max_summary_chars=max_summary_chars,
        )
        payload = format_handoff_payload(report, max_chars=subagent_max_output_chars)
        return payload, report

    for step in range(1, max_steps + 1):
        cur_tokens = estimate_messages_tokens(messages)
        parent_tokens += cur_tokens
        if cur_tokens > parent_peak_tokens:
            parent_peak_tokens = cur_tokens

        response = parent_llm(messages, parent_tool_names)
        calls = response.get("tool_calls") or []
        messages.append({
            "role": "assistant",
            "content": response.get("content"),
            "tool_calls": calls,
        })

        if not calls:
            metrics = compute_context_metrics(
                parent_tokens=parent_tokens,
                parent_peak_tokens=parent_peak_tokens,
                subagent_reports=subagent_reports,
                handoff_tokens_returned=handoff_tokens_returned,
                parent_raw_tool_tokens=parent_raw_tool_tokens,
            )
            return OrchestratorResult(
                final_text=response.get("content") or "",
                messages=messages,
                steps=step,
                subagent_reports=subagent_reports,
                metrics=metrics,
            )

        # 并行派发：同一轮中有 >= 2 个 delegate_research 时，在主线程按序分配剧本后并发执行
        parallel_results: Dict[int, Tuple[str, Optional[SubagentReport]]] = {}
        delegate_indices = [
            idx for idx, c in enumerate(calls)
            if enable_delegation and c.get("name") == "delegate_research"
        ]
        if parallel_delegation and len(delegate_indices) >= 2:
            prepared: List[Tuple[int, LLMCallable, str, str]] = []
            for idx in delegate_indices:
                try:
                    goal, scope = _parse_delegate_args(calls[idx])
                    child_llm = resolve_subagent_llm(parent_llm, subagent_llm, scope)
                    prepared.append((idx, child_llm, goal, scope))
                except Exception as exc:
                    parallel_results[idx] = (f"ERROR: {type(exc).__name__}: {exc}", None)

            if prepared:
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(prepared)) as pool:
                    future_map = {
                        idx: pool.submit(_run_one_delegation, child_llm, goal, scope)
                        for idx, child_llm, goal, scope in prepared
                    }
                    for idx, fut in future_map.items():
                        try:
                            payload, report = fut.result()
                            parallel_results[idx] = (payload, report)
                        except Exception as exc:
                            parallel_results[idx] = (f"ERROR: {type(exc).__name__}: {exc}", None)

        # 按原始 tool_calls 顺序回填所有结果，保持消息与报告顺序确定
        for idx, call in enumerate(calls):
            name = call.get("name")
            if enable_delegation and name == "delegate_research":
                if idx in parallel_results:
                    tool_out, report = parallel_results[idx]
                else:
                    try:
                        goal, scope = _parse_delegate_args(call)
                        child_llm = resolve_subagent_llm(parent_llm, subagent_llm, scope)
                        tool_out, report = _run_one_delegation(child_llm, goal, scope)
                    except Exception as exc:
                        tool_out, report = f"ERROR: {type(exc).__name__}: {exc}", None

                if report is not None:
                    subagent_reports.append(report)
                    handoff_tokens_returned += estimate_tokens(tool_out)
            else:
                tool_out, is_read = _execute_direct_tool(tools, call)
                if is_read:
                    parent_raw_tool_tokens += estimate_tokens(tool_out)

            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": tool_out,
            })

    raise StepLimitExceeded(max_steps, messages)


def compare_single_vs_subagent(
    workspace_factory: Callable[[], Any],
    task: str,
    single_llm: LLMCallable,
    orchestrator_llm: LLMCallable,
    *,
    subagent_llm: Optional[LLMCallable] = None,
    max_steps: int = 10,
    subagent_max_steps: int = 5,
    subagent_max_output_chars: int = 1200,
    max_summary_chars: int = 600,
    parallel_delegation: bool = False,
) -> ComparisonResult:
    """在同一任务的两个独立工作区上，对比单 Agent 与主从 Subagent 模式的上下文指标。"""
    ws_single = workspace_factory()
    single_result = run_orchestrator(
        single_llm,
        ws_single.all_tools(),
        task,
        max_steps=max_steps,
        enable_delegation=False,
    )

    ws_sub = workspace_factory()
    subagent_result = run_orchestrator(
        orchestrator_llm,
        ws_sub.all_tools(),
        task,
        subagent_llm=subagent_llm,
        max_steps=max_steps,
        subagent_max_steps=subagent_max_steps,
        subagent_max_output_chars=subagent_max_output_chars,
        max_summary_chars=max_summary_chars,
        enable_delegation=True,
        parallel_delegation=parallel_delegation,
    )

    s_m = single_result.metrics
    d_m = subagent_result.metrics

    peak_savings = (
        round((s_m.parent_peak_tokens - d_m.parent_peak_tokens) / s_m.parent_peak_tokens, 4)
        if s_m.parent_peak_tokens > 0
        else 0.0
    )
    parent_total_savings = (
        round((s_m.parent_tokens - d_m.parent_tokens) / s_m.parent_tokens, 4)
        if s_m.parent_tokens > 0
        else 0.0
    )

    return ComparisonResult(
        single_result=single_result,
        subagent_result=subagent_result,
        single_parent_peak_tokens=s_m.parent_peak_tokens,
        subagent_parent_peak_tokens=d_m.parent_peak_tokens,
        parent_peak_savings_ratio=peak_savings,
        parent_total_savings_ratio=parent_total_savings,
        contamination_reduction=round(s_m.contamination_ratio - d_m.contamination_ratio, 4),
        noise_shielded_ratio=d_m.noise_shielded_ratio,
        single_total_tokens=s_m.parent_tokens,
        subagent_total_tokens=d_m.parent_tokens + d_m.subagent_tokens,
    )
