"""主从 Agent 上下文隔离派发与结构化摘要回传 —— 你要完成的文件。

需要实现 6 个函数（搜索 TODO）：
1. filter_read_only_tools      —— 剥离所有写工具，构造最小权限只读子集
2. parse_handoff_report        —— 严格校验子 Agent 输出的 JSON 摘要契约并裁剪超预算内容
3. format_handoff_payload      —— 仅序列化允许跨边界回传的 4 个字段，并在字符预算内保持合法 JSON
4. run_subagent                —— 在全新隔离上下文中运行只读探索子 Agent，步数耗尽时优雅降级为 partial
5. run_orchestrator            —— 主 Agent 循环：提供 delegate_research 委派能力、支持并行派发并统计上下文指标
6. compare_single_vs_subagent  —— 在同一任务上对比单 Agent 与主从 Subagent 模式的峰值上下文与污染率

数据结构、异常类、token 估算与辅助函数已经提供，直接使用即可。
"""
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
    """子 Agent 回传内容不符合结构化摘要契约。（已提供）"""


class StepLimitExceeded(RuntimeError):
    """主 Agent 在 max_steps 次调用内仍未给出最终回复。（已提供）"""

    def __init__(self, max_steps: int, messages: List[Message]) -> None:
        super().__init__(f"主 Agent 超过步数上限 {max_steps}：仍在请求工具调用")
        self.max_steps = max_steps
        self.messages = messages


@dataclass(frozen=True)
class ToolSpec:
    """工具定义与只读权限标记。（已提供）"""

    name: str
    func: Callable[..., Any]
    read_only: bool = True
    description: str = ""


@dataclass
class SubagentReport:
    """子 Agent 的结构化摘要报告。（已提供）

    注意：`messages` 仅用于审计与可观测性 trace，严禁原样塞回主 Agent 的上下文窗口。
    跨越主从边界时只能通过 `to_handoff_dict()` 导出 4 个受控字段。
    """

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
    """主从协作上下文与 token 量化指标。（已提供）

    字段说明：
        parent_tokens:            主 Agent 全部轮次送入模型的累计上下文 token 数
        parent_peak_tokens:       主 Agent 单次调用的最大上下文 token 数（窗口峰值压力）
        subagent_tokens:          所有子 Agent 全部轮次送入模型的累计 token 数
        raw_tool_tokens_absorbed: 子 Agent 在隔离上下文中吸收的原始检索/读文件输出 token 数
        handoff_tokens_returned:  子 Agent 压缩后实际回传给主 Agent 的结构化摘要 token 数
        parent_raw_tool_tokens:   主 Agent 自己直接调用只读工具读入上下文的原始输出 token 数
        contamination_ratio:      主 Agent 峰值上下文被原始检索输出污染的比例（越低越干净）
        noise_shielded_ratio:     原始检索噪声被隔离在主 Agent 上下文之外的比例（越高隔离越充分）
    """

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
    """run_orchestrator 的返回值。（已提供）"""

    final_text: str
    messages: List[Message]
    steps: int
    subagent_reports: List[SubagentReport]
    metrics: ContextMetrics


@dataclass
class ComparisonResult:
    """compare_single_vs_subagent 的量化对比报告。（已提供）"""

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
# 已提供的辅助函数（Token 估算、文本压缩截断、指标计算、子 Agent LLM 解析）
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
    """汇总主/子 Agent 的上下文指标与污染/隔离比率。（已提供）"""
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
    """为一次子 Agent 派发解析对应的 LLM 可调用对象。（已提供）"""
    candidate = subagent_llm if subagent_llm is not None else parent_llm
    if (
        getattr(candidate, "has_subagent_scripts", False)
        and callable(getattr(candidate, "spawn_subagent_llm", None))
    ):
        return candidate.spawn_subagent_llm(scope)
    if subagent_llm is not None:
        return subagent_llm
    raise ValueError("未提供 subagent_llm，且 parent_llm 未配置 subagent_scripts")


# ---------------------------------------------------------------------------
# 以下 6 个函数需要你实现（搜索 TODO）
# ---------------------------------------------------------------------------

def filter_read_only_tools(tools: Dict[str, ToolSpec]) -> Dict[str, ToolSpec]:
    """返回仅包含只读工具（spec.read_only is True）的新字典，不得修改入参 tools。

    任何写入工具（如 write_patch、delete_file 或任意自定义 read_only=False 工具）
    都必须被剔除，确保子 Agent 遵循最小权限原则。
    """
    # TODO: 实现只读工具白名单过滤
    raise NotImplementedError("TODO: 实现 filter_read_only_tools")


def parse_handoff_report(raw_text: str, max_summary_chars: int = 600) -> SubagentReport:
    """解析并严格校验子 Agent 返回的结构化 JSON 报告。

    要求：
    1. 支持裸 JSON 或包裹在 ```json ... ``` / ``` ... ``` 代码块中的 JSON。
    2. 顶层必须是 dict，且必须包含 REQUIRED_REPORT_KEYS（status, summary, findings, open_questions）；
       未在契约中的额外字段（如 raw_dump）应被剥离，不进入 SubagentReport。
    3. 字段校验（任何不合法处抛出 HandoffSchemaError）：
       - status: 必须在 VALID_STATUSES ("ok", "partial", "error") 中
       - summary: 必须是非空字符串（去除空白后非空）
       - findings: 必须是 list，每项必须是 dict，包含：
           * file: 非空 str
           * line: int（注意排除 bool！Python 中 isinstance(True, int) 为 True）且 >= 1
           * evidence: str
       - open_questions: 必须是 list，每项为 str
    4. 清理与截断：
       - 使用 compact_whitespace 折叠 summary 与每条 evidence 中的多行换行（避免原始文件块混入）
       - summary 超过 max_summary_chars 时用 truncate_text 截断，并标记 truncated=True
       - 每条 evidence 超过 MAX_EVIDENCE_CHARS 时用 truncate_text 截断，并标记 truncated=True
       - 每条 open_questions 做 compact_whitespace 清洗，丢弃空字符串
    """
    # TODO: 实现严格 schema 校验与预算裁剪
    raise NotImplementedError("TODO: 实现 parse_handoff_report")


def format_handoff_payload(report: SubagentReport, max_chars: int = 1200) -> str:
    """将 SubagentReport 序列化为允许进入主 Agent 上下文的紧凑 JSON 字符串。

    要求：
    1. 仅包含 report.to_handoff_dict() 中的 4 个受控键（status, summary, findings, open_questions），
       绝不包含 report.messages 或其他内部字段，且不得修改入参 report。
    2. 对 summary、evidence、open_questions 做单行折叠（compact_whitespace），防止原始文件块泄露。
    3. 严格满足 len(output) <= max_chars 且 output 必须是合法的 JSON（json.loads 可解析）。
       超预算时按优先级渐进裁剪（而不是粗暴切片破坏 JSON）：
       - 先截断/丢弃尾部 open_questions
       - 再压缩/丢弃尾部 findings（优先保留靠前的核心证据）
       - 最后如仍超限，用 truncate_text 压缩 summary 直至整体 JSON <= max_chars
    """
    # TODO: 实现预算感知的合法 JSON 序列化
    raise NotImplementedError("TODO: 实现 format_handoff_payload")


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
    """在全新的隔离上下文窗口中运行只读探索子 Agent。

    要求：
    1. 参数校验：max_steps < 1 时抛出 ValueError。
    2. 权限隔离：
       - 用 filter_read_only_tools(tools) 构造只读工具集 ro_tools
       - 传给 llm 的 tool_names 只能是 sorted(ro_tools)（绝不暴露写工具）
       - 执行工具调用时再次校验：若调用的是原 tools 中 read_only=False 的写工具，
         绝对不能执行其 func，而是回填以 "ERROR: permission denied" 开头的字符串；
         若工具未知或执行抛 Exception，同样回填以 "ERROR:" 开头的字符串（永不崩掉循环）。
    3. 上下文隔离：
       - 每次调用从全新的 messages 列表开始：[system(SUBAGENT_SYSTEM_PROMPT), user(包含 goal 与 scope 的委派说明)]
       - 绝不继承主 Agent 的任何历史消息。
    4. 预算与统计：
       - 每步调用 llm 前累计 subagent_tokens += estimate_messages_tokens(messages)
       - 只读工具返回字符串若超过 max_tool_result_chars，截断并附带 "\n...[truncated]" 后再写入 tool 消息
       - 累计 raw_tool_tokens += estimate_tokens(tool_content)
    5. 结构化回传与优雅降级：
       - 当模型不再请求工具调用时，用 parse_handoff_report 校验回复；
         * 校验通过：补全 steps / subagent_tokens / raw_tool_tokens / messages 后返回；
           注意结合 max_output_chars（如有需要可在返回前确保不超预算或由 format_handoff_payload 兜底）
         * 校验失败（HandoffSchemaError）：若还有剩余步数（step < max_steps），追加一条 user 纠错提示
           让子 Agent 在下一轮重试；若已到最后一步，不抛异常，返回 status="error" 的有界 SubagentReport
       - 当循环跑满 max_steps 仍未结束（例如最后一步仍在调用工具）：
         不抛 StepLimitExceeded，合成一个 status="partial" 的有界 SubagentReport
         （summary 不超过 max_summary_chars，findings=[]，open_questions 包含未完成说明，truncated=True），
         让主 Agent 优雅接管而不是崩溃。
    """
    # TODO: 实现只读隔离的子 Agent 执行循环
    raise NotImplementedError("TODO: 实现 run_subagent")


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
    """运行主 Agent 编排循环，支持直接工具调用与 delegate_research 子 Agent 委派。

    要求：
    1. 参数校验：max_steps < 1 时抛出 ValueError。
    2. 工具注册：
       - 直接工具来自 tools；
       - 当 enable_delegation=True 时，额外向主 Agent 暴露工具名 "delegate_research"
         （接受参数 goal: str, scope: str = ""）；
       - 传给 parent_llm 的 tool_names 按字母序排序（保持稳定前缀，缓存友好）。
    3. 委派执行（delegate_research）：
       - 通过 resolve_subagent_llm(parent_llm, subagent_llm, scope) 获取独立子 Agent LLM
       - 调用 run_subagent(...) 在隔离上下文中执行只读探索（传入原始 tools，由子 Agent 侧强制剥离写工具）
       - 记录返回的 SubagentReport 到 subagent_reports
       - 用 format_handoff_payload(report, max_chars=subagent_max_output_chars) 生成紧凑 JSON 字符串，
         作为 role="tool" 的 content 回填给主 Agent（绝不把子 Agent 的 messages 或原始工具输出塞进主上下文）
       - 累加 handoff_tokens_returned += estimate_tokens(payload)
    4. 并行委派（parallel_delegation=True）：
       - 当一轮回复中包含 >= 2 个 delegate_research 调用且 parallel_delegation=True 时，
         先在主线程按调用顺序解析各子 Agent LLM（保证剧本分配确定），再使用
         concurrent.futures.ThreadPoolExecutor 并发执行这些只读子 Agent；
       - 写工具（如 write_patch）仍在主线程顺序执行；
       - 最终追加到 parent messages 的 tool 消息和 subagent_reports 必须严格保持原始 tool_calls 顺序。
    5. 指标统计：
       - 每步调用 parent_llm 前计算 cur_tokens = estimate_messages_tokens(messages)，
         累加 parent_tokens += cur_tokens，更新 parent_peak_tokens = max(parent_peak_tokens, cur_tokens)
       - 主 Agent 直接调用 read_only=True 的工具时，累加 parent_raw_tool_tokens += estimate_tokens(out)
       - 结束时用 compute_context_metrics(...) 生成 ContextMetrics 并返回 OrchestratorResult
    6. 若用满 max_steps 仍未得到最终回复，抛出 StepLimitExceeded(max_steps, messages)。
    """
    # TODO: 实现主从编排循环、并行/串行委派与上下文指标统计
    raise NotImplementedError("TODO: 实现 run_orchestrator")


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
    """在两个独立的工作区副本上，量化对比单 Agent 与主从 Subagent 模式的上下文开销。

    要求：
    1. 分别调用 workspace_factory() 创建两个互不干扰的工作区 ws_single、ws_sub。
    2. 单 Agent 基线：用 run_orchestrator(..., enable_delegation=False) 运行 single_llm。
    3. 主从 Subagent 模式：用 run_orchestrator(..., enable_delegation=True) 运行 orchestrator_llm。
    4. 计算并返回 ComparisonResult：
       - single_parent_peak_tokens / subagent_parent_peak_tokens
       - parent_peak_savings_ratio = (single_peak - sub_peak) / single_peak（单峰值 > 0 时，保留 4 位小数）
       - parent_total_savings_ratio = (single_parent_tokens - sub_parent_tokens) / single_parent_tokens
       - contamination_reduction = round(single_contamination - sub_contamination, 4)
       - noise_shielded_ratio = sub_metrics.noise_shielded_ratio
       - single_total_tokens = single_metrics.parent_tokens
       - subagent_total_tokens = sub_metrics.parent_tokens + sub_metrics.subagent_tokens
    """
    # TODO: 实现单 Agent vs 主从 Subagent 量化对比
    raise NotImplementedError("TODO: 实现 compare_single_vs_subagent")
