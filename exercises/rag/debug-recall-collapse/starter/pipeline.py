"""CloudMesh 离线混合检索 RAG 管道 —— v2.4 故障版本（排障沙盒起始代码）。

该模块实现了完整的离线混合检索流程：
1. `chunk_markdown` : 将 Markdown 技术文档切分为检索块（Chunk）
2. `BM25Index`      : 稀疏关键词检索（BM25）
3. `DenseIndex`     : 离线近似稠密检索（字符 n-gram TF-IDF + 余弦相似度）
4. `rrf_fuse`       : 倒数排名融合（Reciprocal Rank Fusion）
5. `rewrite_query`  : 多轮对话查询改写
6. `RAGPipeline`    : 端到端编排与评测入口

v2.4 上线后 Recall@5 从 0.85 暴跌至 0.42。请运行 `python3 demo.py` 和单元测试，
对照 `incident_report.txt` 定位并修复本文件中的 3 处生产缺陷。
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

Vector = Dict[str, float]

# 保留 snake_case / 错误码标识符（如 err_4092、phx_bypass_907）为完整词项，汉字按单字切分
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*|[a-z0-9]+|[\u4e00-\u9fff]")
_NON_TEXT_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_TITLE_ENTITY_RE = re.compile(r"^#\s+([A-Z][a-zA-Z0-9_-]{2,})\b", re.M)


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
# 文本预处理与双路检索器（正常运行，无需修改）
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
# 核心检索流水线组件（v2.4 升级改动区）
# ---------------------------------------------------------------------------

def chunk_markdown(doc_id: str, text: str, max_chars: int = 480) -> List[Chunk]:
    """将 Markdown 文档切分为检索块列表。

    预期契约：
    - 保留章节标题层级（heading_path）并将其作为上下文前缀注入每个块
    - 保持围栏代码块（```...```）原子完整，不在代码块中间截断
    - 保持 Markdown 表格结构完整：小表整体作为一块；大表超过 max_chars 时
      仅在数据行边界拆分，且每个子块都重复表头与分隔行
    - 普通正文按段落/自然边界打包，单块尽量不超过 max_chars
    """
    # v2.4: 统一改用固定字符窗口切分，简化 Markdown 入库逻辑
    cleaned = text.strip()
    if not cleaned:
        return []
    chunk_size = min(180, max_chars) if max_chars > 0 else 180
    overlap = 20 if chunk_size > 40 else 0
    step = max(1, chunk_size - overlap)
    chunks: List[Chunk] = []
    pos = 0
    idx = 0
    while pos < len(cleaned):
        piece = cleaned[pos:pos + chunk_size].strip()
        if piece:
            chunks.append(
                Chunk(
                    chunk_id=f"{doc_id}#c{idx}",
                    doc_id=doc_id,
                    heading_path="",
                    text=piece,
                )
            )
            idx += 1
        if pos + chunk_size >= len(cleaned):
            break
        pos += step
    return chunks


def rrf_fuse(rankings: Sequence[Sequence[str]], k: int = 60) -> List[Tuple[str, float]]:
    """倒数排名融合（Reciprocal Rank Fusion）。

    预期契约：
    - rankings 为多路检索按相关性降序排列的 chunk_id 列表
    - 名次从 1 开始计算：每路贡献 1 / (k + rank)
    - 同一文档出现在多路结果中时，融合分数应跨路累加（同一路内重复 ID 只计最高名次）
    - 返回 [(chunk_id, score), ...]，按 score 降序排列，同分按 chunk_id 升序
    """
    # v2.4: 合并 BM25 与稠密检索两路候选排名
    scores: Dict[str, float] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking):
            scores[chunk_id] = 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


def rewrite_query(
    query: str,
    history: Sequence[Dict[str, str]],
    known_entities: Optional[Sequence[str]] = None,
) -> str:
    """多轮对话查询改写：消解指代与省略，同时不污染独立新话题查询。

    预期契约：
    - 首轮查询（history 为空）原样返回（去除首尾空白）
    - 当前查询已明确包含实体且不含未消解指代时（如话题切换），原样返回，不混入旧话题噪声
    - 当前查询含指代词（如“它”“该服务”“这个网关”）或为省略主语的追问时，
      从最近对话历史（优先 user 轮次，按最近优先）提取活跃实体并补全到查询中
    """
    # v2.4: 拼接最近一条历史回复片段作为多轮上下文
    q = query.strip()
    if not q or not history:
        return q
    last_msg = history[-1].get("content", "").strip()
    if not last_msg:
        return q
    return f"{q} {last_msg[:60]}"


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
    """返回首次满足全部（或首个）证据的 1-based 排名，用于诊断输出。"""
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
