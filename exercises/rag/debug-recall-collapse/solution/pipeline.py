"""CloudMesh 离线混合检索 RAG 管道 —— 参考修复实现。

修复了 v2.4 引入的 3 处生产缺陷：
1. `chunk_markdown` : 结构感知 Markdown 切分（保留标题层级上下文、保持代码块原子性、表格整表或按行重复表头）
2. `rrf_fuse`       : 1-based 名次与跨路累加（+=），避免后一路覆盖前一路高排名
3. `rewrite_query`  : 确定性多轮实体承接与指代消解，同时保证独立新话题不被历史噪声污染
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

Vector = Dict[str, float]

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*|[a-z0-9]+|[\u4e00-\u9fff]")
_NON_TEXT_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_TITLE_ENTITY_RE = re.compile(r"^#\s+([A-Z][a-zA-Z0-9_-]{2,})\b", re.M)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?;；\n])")

_SERVICE_NOUN_ENTITY_RE = re.compile(
    r"(?<![a-zA-Z0-9_])([A-Z][a-zA-Z0-9_-]{2,})\s*(?:API\s*)?"
    r"(?:网关|服务|引擎|调度器|系统|平台|中心|模块|组件|集群|接口|缓存|日志|SDK)"
)
_TITLECASE_WORD_RE = re.compile(r"(?<![a-zA-Z0-9_])([A-Z][a-z]{2,})(?![a-zA-Z0-9_])")
_NON_ENTITY_TITLECASE = {
    "Python",
    "Http",
    "Https",
    "Json",
    "Yaml",
    "Raft",
    "Enterprise",
    "Business",
    "Standard",
    "Basic",
    "Trial",
    "Growth",
    "Dedicated",
    "Starter",
    "Free",
    "Pro",
    "Sovereign",
    "Follower",
    "Leader",
    "Keep",
    "Alive",
    "Full",
    "Disk",
    "Debug",
    "Info",
    "Warn",
    "Error",
    "Critical",
    "Retry",
    "After",
}
_COREF_TOKENS: Tuple[str, ...] = (
    "刚才提到的服务",
    "前面提到的服务",
    "刚才提到的",
    "前面提到的",
    "上面提到的",
    "刚才那个",
    "这个服务",
    "该服务",
    "上述服务",
    "这个网关",
    "该网关",
    "这个引擎",
    "该引擎",
    "这个调度器",
    "该调度器",
    "这个系统",
    "该系统",
    "这个组件",
    "该组件",
    "这个模块",
    "该模块",
    "这个接口",
    "该接口",
    "这个平台",
    "该平台",
    "它们",
    "它",
)


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Chunk:
    """切分后的检索文档块。"""

    chunk_id: str
    doc_id: str
    heading_path: str
    text: str


@dataclass(frozen=True)
class EvidenceSpec:
    """离线评测的证据规格（基于文档 ID 与关键原文锚点，不依赖易变的 chunk_id）。"""

    doc_id: str
    must_contain: Tuple[str, ...]


@dataclass(frozen=True)
class EvalCase:
    """单条离线评测用例。"""

    case_id: str
    category: str
    query: str
    history: Tuple[Dict[str, str], ...]
    evidences: Tuple[EvidenceSpec, ...]
    note: str = ""


# ---------------------------------------------------------------------------
# 文本预处理与双路检索器
# ---------------------------------------------------------------------------

def tokenize(text: str) -> List[str]:
    """BM25 切词：转小写，保留带下划线的错误码/参数名为完整词项，每个汉字单独算一词。"""
    return _TOKEN_RE.findall(text.lower())


def normalize(text: str) -> str:
    """字符 n-gram 规范化：转小写，将标点、下划线和空白统一替换为单个空格。"""
    return _NON_TEXT_RE.sub(" ", text.lower()).strip()


def char_ngrams(text: str, ns: Tuple[int, ...] = (2, 3)) -> List[str]:
    """生成滑动窗口字符 n-gram，用于离线模拟稠密向量检索。"""
    s = normalize(text)
    return [s[i:i + n] for n in ns for i in range(len(s) - n + 1)]


class BM25Index:
    """预计算的 BM25 稀疏检索索引。"""

    def __init__(self, chunks: Sequence[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.chunk_ids = [c.chunk_id for c in chunks]
        self.doc_tokens = [tokenize(c.text) for c in chunks]
        self.n = len(chunks)
        self.avgdl = (sum(len(t) for t in self.doc_tokens) / self.n) if self.n else 0.0
        self.tfs = [Counter(tokens) for tokens in self.doc_tokens]
        self.df: Counter = Counter()
        for tokens in self.doc_tokens:
            self.df.update(set(tokens))

    def search(self, query: str, top_n: int = 15) -> List[str]:
        if self.n == 0:
            return []
        q_terms = set(tokenize(query))
        if not q_terms:
            return []
        scored: List[Tuple[float, int, str]] = []
        for idx, (cid, tokens, tf) in enumerate(zip(self.chunk_ids, self.doc_tokens, self.tfs)):
            norm = self.k1 * (1.0 - self.b + self.b * len(tokens) / self.avgdl) if self.avgdl > 0 else self.k1
            score = 0.0
            for term in q_terms:
                f = tf.get(term, 0)
                if f == 0:
                    continue
                idf = math.log(1.0 + (self.n - self.df[term] + 0.5) / (self.df[term] + 0.5))
                score += idf * f * (self.k1 + 1.0) / (f + norm)
            if score > 0.0:
                scored.append((score, idx, cid))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [cid for _, _, cid in scored[:top_n]]


class DenseIndex:
    """离线近似稠密检索索引（字符 n-gram TF-IDF + 归一化余弦相似度）。"""

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.chunk_ids = [c.chunk_id for c in chunks]
        self.n = len(chunks)
        df: Counter = Counter()
        raw_grams = [char_ngrams(c.text) for c in chunks]
        for grams in raw_grams:
            df.update(set(grams))
        self.idf: Dict[str, float] = {
            g: math.log((1.0 + self.n) / (1.0 + c)) + 1.0 for g, c in df.items()
        }
        self.vectors: List[Vector] = []
        self.norms: List[float] = []
        for grams in raw_grams:
            vec = {g: c * self.idf[g] for g, c in Counter(grams).items() if g in self.idf}
            norm = math.sqrt(sum(w * w for w in vec.values()))
            self.vectors.append(vec)
            self.norms.append(norm)

    def search(self, query: str, top_n: int = 15) -> List[str]:
        if self.n == 0:
            return []
        q_vec = {g: c * self.idf[g] for g, c in Counter(char_ngrams(query)).items() if g in self.idf}
        q_norm = math.sqrt(sum(w * w for w in q_vec.values()))
        if q_norm == 0.0:
            return []
        scored: List[Tuple[float, int, str]] = []
        for idx, (cid, vec, norm) in enumerate(zip(self.chunk_ids, self.vectors, self.norms)):
            if norm == 0.0:
                continue
            small, large = (q_vec, vec) if len(q_vec) <= len(vec) else (vec, q_vec)
            dot = sum(w * large.get(k, 0.0) for k, w in small.items())
            sim = dot / (q_norm * norm)
            if sim > 0.0:
                scored.append((sim, idx, cid))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [cid for _, _, cid in scored[:top_n]]


# ---------------------------------------------------------------------------
# 核心检索流水线组件（已修复）
# ---------------------------------------------------------------------------

def _split_long_paragraph(paragraph: str, budget: int) -> List[str]:
    """当单段正文超过 budget 时，优先在句子边界拆分。"""
    if budget <= 0 or len(paragraph) <= budget:
        return [paragraph]
    sentences = [s for s in _SENTENCE_SPLIT_RE.split(paragraph) if s]
    parts: List[str] = []
    buf = ""
    for sent in sentences:
        if len(sent) > budget:
            if buf:
                parts.append(buf.strip())
                buf = ""
            for start in range(0, len(sent), budget):
                piece = sent[start:start + budget].strip()
                if piece:
                    parts.append(piece)
        elif not buf:
            buf = sent
        elif len(buf) + len(sent) <= budget:
            buf += sent
        else:
            parts.append(buf.strip())
            buf = sent
    if buf.strip():
        parts.append(buf.strip())
    return parts


def chunk_markdown(doc_id: str, text: str, max_chars: int = 480) -> List[Chunk]:
    """结构感知 Markdown 切分：保留标题上下文、保持代码块原子性、表格按行切分并重复表头。"""
    if not text or not text.strip():
        return []

    lines = text.splitlines()
    chunks: List[Chunk] = []
    headings: List[Tuple[int, str]] = []
    prose_paragraphs: List[str] = []
    current_para_lines: List[str] = []

    def current_heading_path() -> str:
        return " > ".join(title for _, title in headings)

    def current_prefix() -> str:
        path = current_heading_path()
        return f"[章节: {path}]\n" if path else ""

    def emit(body: str) -> None:
        cleaned = body.strip()
        if not cleaned:
            return
        path = current_heading_path()
        prefix = current_prefix()
        chunks.append(
            Chunk(
                chunk_id=f"{doc_id}#c{len(chunks)}",
                doc_id=doc_id,
                heading_path=path,
                text=f"{prefix}{cleaned}",
            )
        )

    def flush_current_para() -> None:
        if current_para_lines:
            para = "\n".join(current_para_lines).strip()
            if para:
                prose_paragraphs.append(para)
            current_para_lines.clear()

    def flush_prose() -> None:
        flush_current_para()
        if not prose_paragraphs:
            return
        prefix_len = len(current_prefix())
        budget = max(80, max_chars - prefix_len) if max_chars > 0 else 480
        expanded: List[str] = []
        for para in prose_paragraphs:
            expanded.extend(_split_long_paragraph(para, budget))
        prose_paragraphs.clear()

        buf = ""
        for piece in expanded:
            if not buf:
                buf = piece
            elif len(buf) + 2 + len(piece) <= budget:
                buf = f"{buf}\n\n{piece}"
            else:
                emit(buf)
                buf = piece
        if buf:
            emit(buf)

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()

        # 1. 围栏代码块：原子保留，不从中间切断
        if stripped.startswith("```"):
            flush_prose()
            fence_marker = stripped[:3]
            code_lines = [line]
            i += 1
            while i < n:
                code_lines.append(lines[i])
                if lines[i].strip().startswith(fence_marker):
                    i += 1
                    break
                i += 1
            emit("\n".join(code_lines))
            continue

        # 2. Markdown 标题：维护层级路径
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            flush_prose()
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, title))
            i += 1
            continue

        # 3. Markdown 表格：小表原子保留；大表按行拆分并每块重复表头与分隔行
        if stripped.startswith("|") and i + 1 < n and _TABLE_SEP_RE.match(lines[i + 1].strip()):
            flush_prose()
            header_line = line.strip()
            sep_line = lines[i + 1].strip()
            i += 2
            data_rows: List[str] = []
            while i < n and lines[i].strip().startswith("|"):
                data_rows.append(lines[i].strip())
                i += 1

            table_header = f"{header_line}\n{sep_line}"
            if not data_rows:
                emit(table_header)
                continue

            prefix_len = len(current_prefix())
            budget = max_chars if max_chars > 0 else 480
            full_table = f"{table_header}\n" + "\n".join(data_rows)
            if prefix_len + len(full_table) <= budget:
                emit(full_table)
            else:
                batch: List[str] = []
                for row in data_rows:
                    candidate_rows = batch + [row]
                    candidate_text = f"{table_header}\n" + "\n".join(candidate_rows)
                    if batch and prefix_len + len(candidate_text) > budget:
                        emit(f"{table_header}\n" + "\n".join(batch))
                        batch = [row]
                    else:
                        batch = candidate_rows
                if batch:
                    emit(f"{table_header}\n" + "\n".join(batch))
            continue

        # 4. 空行分隔段落
        if not stripped:
            flush_current_para()
            i += 1
            continue

        # 5. 普通正文行
        current_para_lines.append(line.strip())
        i += 1

    flush_prose()
    return chunks


def rrf_fuse(rankings: Sequence[Sequence[str]], k: int = 60) -> List[Tuple[str, float]]:
    """倒数排名融合（Reciprocal Rank Fusion）：1-based 名次、跨路累加、确定性排序。"""
    scores: Dict[str, float] = {}
    for ranking in rankings:
        seen = set()
        for rank, chunk_id in enumerate(ranking, start=1):
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


def _extract_entities(text: str, known_entities: Sequence[str]) -> List[str]:
    """按出现顺序抽取文本中的服务/组件实体名。"""
    hits: List[Tuple[int, str]] = []
    for ent in known_entities:
        if not ent:
            continue
        if re.fullmatch(r"[A-Za-z0-9_-]+", ent):
            pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(ent)}(?![A-Za-z0-9_])", re.IGNORECASE)
            for match in pattern.finditer(text):
                hits.append((match.start(), ent))
        else:
            idx = text.find(ent)
            if idx != -1:
                hits.append((idx, ent))

    if not hits:
        for match in _SERVICE_NOUN_ENTITY_RE.finditer(text):
            ent = match.group(1)
            if ent not in _NON_ENTITY_TITLECASE:
                hits.append((match.start(1), ent))
    if not hits:
        for match in _TITLECASE_WORD_RE.finditer(text):
            ent = match.group(1)
            if ent not in _NON_ENTITY_TITLECASE:
                hits.append((match.start(1), ent))

    hits.sort(key=lambda item: item[0])
    ordered: List[str] = []
    seen = set()
    for _, ent in hits:
        key = ent.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(ent)
    return ordered


def _find_active_entity(history: Sequence[Dict[str, str]], known_entities: Sequence[str]) -> Optional[str]:
    """从对话历史中定位最近活跃实体：优先逆序扫描 user 轮次，避免被助手旁引实体劫持。"""
    for msg in reversed(history):
        if msg.get("role") == "user":
            ents = _extract_entities(msg.get("content", ""), known_entities)
            if ents:
                return ents[-1]
    for msg in reversed(history):
        if msg.get("role") != "user":
            ents = _extract_entities(msg.get("content", ""), known_entities)
            if ents:
                return ents[0]
    return None


def rewrite_query(
    query: str,
    history: Sequence[Dict[str, str]],
    known_entities: Optional[Sequence[str]] = None,
) -> str:
    """多轮对话查询改写：消解指代与省略，同时保证独立新话题不被历史污染。"""
    q = query.strip()
    if not q or not history:
        return q

    known = tuple(known_entities) if known_entities else ()
    query_entities = _extract_entities(q, known)
    matched_coref = [tok for tok in _COREF_TOKENS if tok in q]

    # 当前问题已明确给出主体实体且不含未消解指代（话题切换/独立提问）：原样返回
    if query_entities and not matched_coref:
        return q

    active_entity = _find_active_entity(history, known)
    if not active_entity:
        return q

    if matched_coref:
        rewritten = q
        for tok in _COREF_TOKENS:
            if tok in rewritten:
                rewritten = rewritten.replace(tok, f"{active_entity} ")
        return re.sub(r"\s+", " ", rewritten).strip()

    # 省略主语的追问（既无显式实体，也无显式指代词，如“那内存超限触发 OOM 时怎么降级保活？”）
    return f"{active_entity} {q}"


# ---------------------------------------------------------------------------
# 端到端管道与 Recall@k 评测
# ---------------------------------------------------------------------------

def infer_entities_from_docs(docs: Dict[str, str]) -> Tuple[str, ...]:
    """从文档一级标题中自动提取服务/组件实体名（如 '# Phoenix API 网关' -> 'Phoenix'）。"""
    found: List[str] = []
    seen = set()
    for text in docs.values():
        for match in _TITLE_ENTITY_RE.finditer(text):
            ent = match.group(1)
            if ent.lower() not in seen:
                seen.add(ent.lower())
                found.append(ent)
    return tuple(found)


class RAGPipeline:
    """离线混合检索 RAG 管道。"""

    def __init__(
        self,
        docs: Dict[str, str],
        max_chars: int = 480,
        rrf_k: int = 60,
        candidate_n: int = 15,
        known_entities: Optional[Sequence[str]] = None,
    ) -> None:
        self.max_chars = max_chars
        self.rrf_k = rrf_k
        self.candidate_n = candidate_n
        inferred = infer_entities_from_docs(docs)
        self.known_entities: Tuple[str, ...] = tuple(known_entities) if known_entities is not None else inferred

        self.chunks: List[Chunk] = []
        for doc_id, text in docs.items():
            self.chunks.extend(chunk_markdown(doc_id, text, max_chars=max_chars))
        self.chunks_by_id: Dict[str, Chunk] = {c.chunk_id: c for c in self.chunks}
        self.bm25 = BM25Index(self.chunks)
        self.dense = DenseIndex(self.chunks)

    def retrieve_with_trace(
        self,
        query: str,
        history: Sequence[Dict[str, str]] = (),
        top_k: int = 5,
    ) -> Dict[str, Any]:
        """执行完整检索并返回各阶段诊断 trace，方便排障定位。"""
        rewritten = rewrite_query(query, history, known_entities=self.known_entities)
        bm25_top = self.bm25.search(rewritten, top_n=self.candidate_n)
        dense_top = self.dense.search(rewritten, top_n=self.candidate_n)
        fused = rrf_fuse([bm25_top, dense_top], k=self.rrf_k)
        top_chunks = [self.chunks_by_id[cid] for cid, _ in fused[:top_k] if cid in self.chunks_by_id]
        return {
            "original_query": query,
            "rewritten_query": rewritten,
            "bm25_top": bm25_top,
            "dense_top": dense_top,
            "fused_top": fused[:top_k],
            "chunks": top_chunks,
        }

    def retrieve(
        self,
        query: str,
        history: Sequence[Dict[str, str]] = (),
        top_k: int = 5,
    ) -> List[Chunk]:
        """返回与查询最相关的前 top_k 个检索块。"""
        return self.retrieve_with_trace(query, history=history, top_k=top_k)["chunks"]


def chunk_satisfies_evidence(chunk: Chunk, evidence: EvidenceSpec) -> bool:
    """判断单个检索块是否同时命中目标文档并包含全部必需证据片段。"""
    if chunk.doc_id != evidence.doc_id:
        return False
    lowered = chunk.text.lower()
    return all(anchor.lower() in lowered for anchor in evidence.must_contain)


def recall_at_k(
    retrieved: Sequence[Chunk],
    evidences: Sequence[EvidenceSpec],
    k: int = 5,
) -> float:
    """计算单条查询的 chunk 级证据 Recall@k。"""
    if not evidences:
        raise ValueError("evidences 不能为空：没有标注证据时 Recall@k 无定义")
    top_chunks = retrieved[:k]
    hits = sum(
        1 for ev in evidences if any(chunk_satisfies_evidence(chunk, ev) for chunk in top_chunks)
    )
    return hits / len(evidences)


def find_evidence_rank(retrieved: Sequence[Chunk], evidences: Sequence[EvidenceSpec]) -> Optional[int]:
    """返回首次满足证据的 1-based 排名，用于诊断输出。"""
    for rank, chunk in enumerate(retrieved, start=1):
        if any(chunk_satisfies_evidence(chunk, ev) for ev in evidences):
            return rank
    return None


def evaluate_pipeline(
    pipeline: RAGPipeline,
    cases: Sequence[EvalCase],
    k: int = 5,
) -> Dict[str, Any]:
    """在离线评测集上计算整体与分维度 Recall@k，并返回逐题 trace。"""
    per_case: List[Dict[str, Any]] = []
    by_category: Dict[str, List[float]] = {}
    for case in cases:
        trace = pipeline.retrieve_with_trace(case.query, history=case.history, top_k=k)
        score = recall_at_k(trace["chunks"], case.evidences, k=k)
        hit_rank = find_evidence_rank(trace["chunks"], case.evidences)
        by_category.setdefault(case.category, []).append(score)
        per_case.append(
            {
                "case_id": case.case_id,
                "category": case.category,
                "query": case.query,
                "rewritten_query": trace["rewritten_query"],
                "recall": score,
                "hit_rank": hit_rank,
                "bm25_top": trace["bm25_top"][:5],
                "dense_top": trace["dense_top"][:5],
                "top_chunk_ids": [c.chunk_id for c in trace["chunks"]],
                "top_chunks": trace["chunks"],
                "note": case.note,
            }
        )
    overall = sum(item["recall"] for item in per_case) / len(per_case) if per_case else 0.0
    category_summary = {
        cat: {
            "recall": sum(vals) / len(vals),
            "hits": sum(vals),
            "total": len(vals),
        }
        for cat, vals in by_category.items()
    }
    return {
        "k": k,
        "overall_recall": overall,
        "total_hits": sum(item["recall"] for item in per_case),
        "total_cases": len(per_case),
        "by_category": category_summary,
        "cases": per_case,
    }
