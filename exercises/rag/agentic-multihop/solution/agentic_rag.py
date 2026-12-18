"""Agentic 多跳检索闭环 —— 参考实现。

核心职责：
1. decompose_query：拆解并清洗/去重/限长初始子查询
2. assess_evidence：规范化证据自评结果并执行零证据保护
3. dedupe_and_merge：跨跳去重合并证据池，保留最高分与首次发现跳数，控制上下文上限
4. run_agentic_rag：驱动「检索 → 合并去重 → 证据自评 → 改写下一跳 / 提前收敛 / 熔断拒答」闭环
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
    if max_subqueries < 1:
        raise ValueError(f"max_subqueries 必须 >= 1，当前为 {max_subqueries}")

    raw_queries = reasoner.decompose(question) or []
    cleaned: List[str] = []
    seen: Set[str] = set()

    for item in raw_queries:
        text = str(item).strip()
        if not text:
            continue
        key = normalize_query(text)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(text)
        if len(cleaned) >= max_subqueries:
            break

    if not cleaned:
        fallback = question.strip()
        return [fallback] if fallback else []
    return cleaned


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
    chunks_list = list(retrieved_chunks)
    raw: Dict[str, Any] = reasoner.grade_evidence(question, chunks_list) or {}

    sufficient = bool(raw.get("sufficient", False))
    if not chunks_list:
        sufficient = False

    missing_info = str(raw.get("missing_info") or "").strip()
    raw_rewrite = raw.get("rewritten_query")
    rewritten_query: Optional[str] = None
    if raw_rewrite is not None:
        stripped = str(raw_rewrite).strip()
        if stripped:
            rewritten_query = stripped

    if sufficient:
        return EvidenceAssessment(sufficient=True, missing_info="", rewritten_query=None)

    if not missing_info:
        missing_info = "当前检索证据不足，无法回答原问题"
    return EvidenceAssessment(
        sufficient=False,
        missing_info=missing_info,
        rewritten_query=rewritten_query,
    )


def dedupe_and_merge(
    pool: Sequence[Chunk],
    new_chunks: Sequence[Chunk],
    max_chunks: int = 6,
) -> List[Chunk]:
    """按 doc_id 合并已有证据池与本跳新检索结果，防止跨跳重复块膨胀。

    规则：
    1. 不修改传入的 pool、new_chunks 列表或其内部的 Chunk 对象。
    2. 若 max_chunks <= 0，直接返回 []。
    3. 同一 doc_id 出现多次（跨跳或同跳多个子查询命中同一文档）时：
       - 保留 score 最高的记录（分数相同时保留先出现的记录）；
       - found_at_hop 保留最早发现它的正跳数（即两者均为正数时取较小值，否则取非零值）。
    4. 合并后按 (-score, found_at_hop, doc_id) 确定性排序，并截断至最多 max_chunks 条。
    """
    if max_chunks <= 0:
        return []

    merged: Dict[str, Chunk] = {}
    for chunk in list(pool) + list(new_chunks):
        existing = merged.get(chunk.doc_id)
        if existing is None:
            merged[chunk.doc_id] = replace(chunk)
            continue

        if existing.found_at_hop > 0 and chunk.found_at_hop > 0:
            earliest_hop = min(existing.found_at_hop, chunk.found_at_hop)
        else:
            earliest_hop = existing.found_at_hop or chunk.found_at_hop

        best = chunk if chunk.score > existing.score else existing
        merged[chunk.doc_id] = replace(best, found_at_hop=earliest_hop)

    ordered = sorted(
        merged.values(),
        key=lambda c: (-c.score, c.found_at_hop, c.doc_id),
    )
    return ordered[:max_chunks]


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
          记录规范化后的已查集合 seen_queries，并为命中结果标记 found_at_hop=hop。
       b. 调用 dedupe_and_merge(pool, hop_chunks, max_chunks=max_chunks) 更新证据池，
          计算本跳新进入证据池的 new_doc_ids。
       c. 调用 assess_evidence(reasoner, question, pool) 自评当前证据是否充分。
       d. 若 sufficient 为 True：记录 HopRecord，调用 reasoner.synthesize(question, pool)
          生成答案，用 extract_grounded_citations 提取有效引用，提前结束并返回（abstained=False,
          stop_reason="sufficient"）。
       e. 若 sufficient 为 False，按顺序检查熔断条件：
          - hop == max_hops → stop_reason = "max_hops_exceeded"
          - rewritten_query is None → stop_reason = "no_rewritten_query"
          - normalize_query(rewritten_query) in seen_queries → stop_reason = "repeated_query"
          任一条件命中即记录 HopRecord 并返回 abstained=True 的熔断结果（绝不调用 synthesize）。
       f. 否则记录 HopRecord，将 [rewritten_query] 设为下一跳查询继续循环。
    """
    if max_hops < 1:
        raise ValueError(f"max_hops 必须 >= 1，当前为 {max_hops}")
    if top_k < 1:
        raise ValueError(f"top_k 必须 >= 1，当前为 {top_k}")

    pool: List[Chunk] = []
    seen_queries: Set[str] = set()
    trace: List[HopRecord] = []

    pending_queries = decompose_query(reasoner, question)
    if not pending_queries:
        missing = "输入问题为空，无法执行检索"
        return MultihopResult(
            question=question,
            answer=f"证据不足，已触发熔断拒答（no_rewritten_query）。缺失关键信息：{missing}",
            abstained=True,
            stop_reason="no_rewritten_query",
            hops_used=0,
            evidence=[],
            citations=[],
            missing_info=missing,
            trace=[],
        )

    for hop in range(1, max_hops + 1):
        existing_ids = {c.doc_id for c in pool}
        executed_queries: List[str] = []
        hop_chunks: List[Chunk] = []

        for q in pending_queries:
            norm_q = normalize_query(q)
            if not norm_q or norm_q in seen_queries:
                continue
            seen_queries.add(norm_q)
            executed_queries.append(q)
            for hit in retriever.search(q, top_k=top_k):
                hop_chunks.append(replace(hit, found_at_hop=hop))

        pool = dedupe_and_merge(pool, hop_chunks, max_chunks=max_chunks)
        new_doc_ids = [c.doc_id for c in pool if c.doc_id not in existing_ids]

        assessment = assess_evidence(reasoner, question, pool)

        if assessment.sufficient:
            trace.append(
                HopRecord(
                    hop=hop,
                    queries=executed_queries,
                    new_doc_ids=new_doc_ids,
                    sufficient=True,
                    reason="证据已充分，提前终止检索并生成带引用答案",
                    rewritten_query=None,
                )
            )
            answer = reasoner.synthesize(question, pool)
            citations = extract_grounded_citations(answer, pool)
            return MultihopResult(
                question=question,
                answer=answer,
                abstained=False,
                stop_reason="sufficient",
                hops_used=hop,
                evidence=pool,
                citations=citations,
                missing_info="",
                trace=trace,
            )

        stop_reason: Optional[str] = None
        record_reason = assessment.missing_info

        if hop == max_hops:
            stop_reason = "max_hops_exceeded"
            record_reason = f"达到最大跳数上限 ({max_hops})，触发熔断拒答：{assessment.missing_info}"
        elif assessment.rewritten_query is None:
            stop_reason = "no_rewritten_query"
            record_reason = f"无可用改写查询，触发提前熔断：{assessment.missing_info}"
        elif normalize_query(assessment.rewritten_query) in seen_queries:
            stop_reason = "repeated_query"
            record_reason = (
                f"检测到重复查询「{assessment.rewritten_query}」，触发提前熔断：{assessment.missing_info}"
            )

        trace.append(
            HopRecord(
                hop=hop,
                queries=executed_queries,
                new_doc_ids=new_doc_ids,
                sufficient=False,
                reason=record_reason,
                rewritten_query=assessment.rewritten_query,
            )
        )

        if stop_reason is not None:
            return MultihopResult(
                question=question,
                answer=(
                    f"证据不足，已触发熔断拒答（{stop_reason}）。"
                    f"缺失关键信息：{assessment.missing_info}"
                ),
                abstained=True,
                stop_reason=stop_reason,
                hops_used=hop,
                evidence=pool,
                citations=[],
                missing_info=assessment.missing_info,
                trace=trace,
            )

        pending_queries = [assessment.rewritten_query]  # type: ignore[list-item]

    raise RuntimeError("不可达状态：循环必定在 max_hops 内返回")
