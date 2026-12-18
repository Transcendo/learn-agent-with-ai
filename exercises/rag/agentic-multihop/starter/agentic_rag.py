"""Agentic 多跳检索闭环 —— 你要完成的文件。

本文件分为两部分：
- 【已提供】数据结构（Chunk、EvidenceAssessment、HopRecord、MultihopResult）与辅助函数
  （normalize_query、extract_grounded_citations）
- 【TODO】4 个核心函数：
  1. decompose_query
  2. assess_evidence
  3. dedupe_and_merge
  4. run_agentic_rag

请阅读各函数文档字符串中的精确约定，逐个实现并运行测试。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Set


@dataclass
class Chunk:
    """单条检索证据块。（已提供）"""

    doc_id: str
    title: str
    content: str
    score: float
    found_at_hop: int = 0


@dataclass
class EvidenceAssessment:
    """单跳证据自评结果。（已提供）"""

    sufficient: bool
    missing_info: str = ""
    rewritten_query: Optional[str] = None


@dataclass
class HopRecord:
    """单跳执行轨迹记录。（已提供）"""

    hop: int
    queries: List[str]
    new_doc_ids: List[str]
    sufficient: bool
    reason: str
    rewritten_query: Optional[str] = None


@dataclass
class MultihopResult:
    """Agentic 多跳检索闭环的最终返回结果。（已提供）"""

    question: str
    answer: str
    abstained: bool
    stop_reason: str  # "sufficient" | "repeated_query" | "no_rewritten_query" | "max_hops_exceeded"
    hops_used: int
    evidence: List[Chunk]
    citations: List[str]
    missing_info: str
    trace: List[HopRecord]


_CITATION_RE = re.compile(r"\[([A-Za-z0-9_-]+)\]")


def normalize_query(query: str) -> str:
    """规范化查询字符串，用于去重与重复查询检测。（已提供）

    转小写、合并连续空白字符，并去掉首尾空白。
    """
    return " ".join(query.lower().split())


def extract_grounded_citations(answer: str, evidence: Sequence[Chunk]) -> List[str]:
    """从答案中提取 [doc_id] 引用，仅保留实际存在于 evidence 中的 ID（保序去重）。（已提供）"""
    valid_ids = {chunk.doc_id for chunk in evidence}
    seen: Set[str] = set()
    citations: List[str] = []
    for doc_id in _CITATION_RE.findall(answer):
        if doc_id in valid_ids and doc_id not in seen:
            seen.add(doc_id)
            citations.append(doc_id)
    return citations


# ---------------------------------------------------------------------------
# TODO 1: 子查询拆解与清洗
# ---------------------------------------------------------------------------

def decompose_query(
    reasoner: Any,
    question: str,
    max_subqueries: int = 3,
) -> List[str]:
    """将复杂问题拆解为有序、去重且长度受限的初始子查询列表。

    规则：
    1. 若 max_subqueries < 1，抛出 ValueError。
    2. 调用 reasoner.decompose(question) 获取原始子查询列表。
    3. 去除每条子查询首尾空白，丢弃空字符串；按 normalize_query(q) 去重并保持原顺序。
    4. 最多保留前 max_subqueries 条。
    5. 兜底：若清洗后为空，且 question.strip() 非空，则返回 [question.strip()]；否则返回 []。
    """
    # TODO: 实现子查询拆解、去重、限长与空结果兜底
    raise NotImplementedError("TODO: 实现 decompose_query")


# ---------------------------------------------------------------------------
# TODO 2: 证据自评与零证据保护
# ---------------------------------------------------------------------------

def assess_evidence(
    reasoner: Any,
    question: str,
    retrieved_chunks: Sequence[Chunk],
) -> EvidenceAssessment:
    """调用推理器自评当前证据池是否足以回答原问题，并做一致性与安全规范化。

    规则：
    1. 调用 reasoner.grade_evidence(question, list(retrieved_chunks))，
       返回值是包含 sufficient / missing_info / rewritten_query 键的字典。
    2. 零证据保护：若 retrieved_chunks 为空，无论推理器返回什么，sufficient 必须强制为 False。
    3. 字段清洗：missing_info 去首尾空白；rewritten_query 为 None 或纯空白时规范化为 None。
    4. 一致性约束：
       - sufficient 为 True 时：missing_info 置为 ""，rewritten_query 置为 None；
       - sufficient 为 False 时：若 missing_info 为空，填入默认说明 "当前检索证据不足，无法回答原问题"。
    """
    # TODO: 实现证据自评结果解析、零证据保护与一致性规范化
    raise NotImplementedError("TODO: 实现 assess_evidence")


# ---------------------------------------------------------------------------
# TODO 3: 跨跳证据去重与合并
# ---------------------------------------------------------------------------

def dedupe_and_merge(
    pool: Sequence[Chunk],
    new_chunks: Sequence[Chunk],
    max_chunks: int = 6,
) -> List[Chunk]:
    """按 doc_id 合并已有证据池与本跳新检索结果，防止跨跳重复块膨胀。

    规则：
    1. 不修改传入的 pool、new_chunks 列表或其内部的 Chunk 对象（可用 dataclasses.replace 拷贝）。
    2. 若 max_chunks <= 0，直接返回 []。
    3. 同一 doc_id 出现多次（跨跳或同跳多个子查询命中同一文档）时：
       - 保留 score 最高的记录（分数相同时保留先出现的记录）；
       - found_at_hop 保留最早发现它的正跳数（即两者均为正数时取较小值，否则取非零值）。
    4. 合并后按 (-score, found_at_hop, doc_id) 确定性排序，并截断至最多 max_chunks 条。
    """
    # TODO: 实现跨跳去重合并、保留最高分与最早跳数、排序与截断
    raise NotImplementedError("TODO: 实现 dedupe_and_merge")


# ---------------------------------------------------------------------------
# TODO 4: Agentic 多跳检索主循环与跳数熔断
# ---------------------------------------------------------------------------

def run_agentic_rag(
    question: str,
    retriever: Any,
    reasoner: Any,
    max_hops: int = 3,
    top_k: int = 3,
    max_chunks: int = 6,
) -> MultihopResult:
    """运行 Agentic 多跳检索闭环。

    流程：
    1. 校验 max_hops >= 1 且 top_k >= 1，否则抛出 ValueError。
    2. 调用 decompose_query(reasoner, question) 得到第 1 跳的待执行子查询。
       若为空，直接熔断拒答（hops_used=0, stop_reason="no_rewritten_query"）。
    3. 最多循环 max_hops 跳（hop 从 1 到 max_hops）：
       a. 逐条执行本跳未执行过的子查询 retriever.search(q, top_k=top_k)，
          用 normalize_query(q) 维护已执行查询集合 seen_queries，
          并为检索到的每个 Chunk 标记 found_at_hop=hop（使用 replace 避免修改原对象）。
       b. 调用 dedupe_and_merge(pool, hop_chunks, max_chunks=max_chunks) 更新证据池，
          计算本跳新进入证据池的 new_doc_ids（此前 pool 中不存在、合并后存在于 pool 中的 doc_id）。
       c. 调用 assess_evidence(reasoner, question, pool) 自评证据是否充分。
       d. 若 sufficient 为 True：
          - 追加 HopRecord（sufficient=True）
          - 调用 reasoner.synthesize(question, pool) 生成答案
          - 用 extract_grounded_citations(answer, pool) 提取有效引用
          - 提前终止并返回 MultihopResult(abstained=False, stop_reason="sufficient", ...)
       e. 若 sufficient 为 False，按以下顺序检查熔断条件：
          1) hop == max_hops → stop_reason = "max_hops_exceeded"
          2) assessment.rewritten_query is None → stop_reason = "no_rewritten_query"
          3) normalize_query(assessment.rewritten_query) in seen_queries → stop_reason = "repeated_query"
          任一条件命中即追加 HopRecord（sufficient=False）并返回熔断结果：
          - abstained=True, citations=[], missing_info=assessment.missing_info
          - answer 必须明确包含缺失信息说明，且绝对不能调用 reasoner.synthesize（防止幻觉）
       f. 否则追加 HopRecord（sufficient=False, reason=assessment.missing_info,
          rewritten_query=assessment.rewritten_query），将 [assessment.rewritten_query] 设为下一跳查询。
    """
    # TODO: 实现多跳循环、提前收敛、重复查询停滞检测、跳数上限熔断与轨迹记录
    raise NotImplementedError("TODO: 实现 run_agentic_rag")
