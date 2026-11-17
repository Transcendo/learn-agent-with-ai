"""从关键词检索到混合检索 —— 你要完成的文件。

本文件中的函数分两类：
- 【已提供】tokenize、normalize、rank_ids、search、evaluate
- 【TODO】bm25_scores、char_ngrams、fit_idf、tfidf_vector、cosine、dense_scores、rrf_fuse、recall_at_k

所有打分函数都接受原始文本，内部自行切分；返回的分数列表与 docs 一一对应。
"""

import math
import re
from collections import Counter
from typing import Dict, List, Sequence, Tuple

Vector = Dict[str, float]  # 稀疏向量：特征 → 权重

_TOKEN_RE = re.compile(r"[a-z0-9]+|[一-鿿]")
_NON_TEXT_RE = re.compile(r"[^a-z0-9一-鿿]+")


# ---------------------------------------------------------------------------
# 【已提供】文本预处理
# ---------------------------------------------------------------------------

def tokenize(text: str) -> List[str]:
    """BM25 用的切词：转小写；连续的英文字母或数字算一个词，每个汉字单独算一个词。

    >>> tokenize("BM25 的参数 k1")
    ['bm25', '的', '参', '数', 'k1']
    """
    return _TOKEN_RE.findall(text.lower())


def normalize(text: str) -> str:
    """字符 n-gram 用的规范化：转小写，把标点和空白统一替换成一个空格，去掉首尾空格。

    >>> normalize("Re-ranking，重排序！")
    're ranking 重排序'
    """
    return _NON_TEXT_RE.sub(" ", text.lower()).strip()


# ---------------------------------------------------------------------------
# 1. BM25（稀疏 / 关键词检索）
# ---------------------------------------------------------------------------

def bm25_scores(query: str, docs: Sequence[str], k1: float = 1.5, b: float = 0.75) -> List[float]:
    """返回 query 对每篇文档的 BM25 分数，顺序与 docs 相同。

    记 N = 文档数，df(t) = 包含词 t 的文档数，tf = 词 t 在文档 d 中出现的次数，
    |d| = 文档 d 的词数，avgdl = 所有文档的平均词数：

        idf(t)   = ln(1 + (N - df(t) + 0.5) / (df(t) + 0.5))
        score(d) = Σ_{t ∈ set(query 的词)} idf(t) · tf · (k1 + 1) / (tf + k1 · (1 - b + b · |d| / avgdl))

    注意：查询里重复出现的词只算一次（对 set 求和）；tf = 0 的词贡献为 0。
    """
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 bm25_scores")


# ---------------------------------------------------------------------------
# 2. 玩具“稠密”检索：字符 n-gram TF-IDF + 余弦相似度
# ---------------------------------------------------------------------------

def char_ngrams(text: str, ns: Tuple[int, ...] = (2, 3)) -> List[str]:
    """先 normalize(text)，再对每个 n ∈ ns 取所有长度为 n 的连续子串（滑动窗口，包含空格）。

    输出顺序：先所有 n=ns[0] 的 n-gram（从左到右），再所有 n=ns[1] 的，依此类推。
    字符串比 n 短时，该 n 不产生任何 n-gram。

    >>> char_ngrams("ab c", ns=(2,))
    ['ab', 'b ', ' c']
    """
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 char_ngrams")


def fit_idf(docs: Sequence[str]) -> Dict[str, float]:
    """在文档集上统计每个字符 n-gram 的 idf（平滑版本，与 scikit-learn 默认一致）：

        idf(g) = ln((1 + N) / (1 + df(g))) + 1

    返回 {n-gram: idf}，只包含在文档中出现过的 n-gram。
    """
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 fit_idf")


def tfidf_vector(text: str, idf: Dict[str, float]) -> Vector:
    """把文本变成稀疏 TF-IDF 向量：权重 = 该 n-gram 在文本中的出现次数 × idf。

    不在 idf 中的 n-gram（文档集里从未出现）直接丢弃。不做归一化（cosine 会处理）。
    """
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 tfidf_vector")


def cosine(u: Vector, v: Vector) -> float:
    """两个稀疏向量的余弦相似度；任一向量为空或模长为 0 时返回 0.0。"""
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 cosine")


def dense_scores(query: str, docs: Sequence[str]) -> List[float]:
    """返回 query 与每篇文档的余弦相似度：idf 由 fit_idf(docs) 得到，查询和文档都用 tfidf_vector 编码。"""
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 dense_scores")


# ---------------------------------------------------------------------------
# 3. 融合与评测
# ---------------------------------------------------------------------------

def rrf_fuse(rankings: Sequence[Sequence[str]], k: int = 60) -> List[Tuple[str, float]]:
    """倒数排名融合（Reciprocal Rank Fusion）。

    rankings 是若干个排好序的文档 ID 列表（第一个最相关，名次从 1 开始）。
    每个文档的融合分数 = Σ 1 / (k + 它在该列表中的名次)，没出现在某个列表中则该列表贡献 0。

    返回 [(doc_id, score), ...]，按 score 从高到低排序；分数相同时按 doc_id 字符串升序。
    """
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 rrf_fuse")


def recall_at_k(retrieved: Sequence[str], relevant: Sequence[str], k: int) -> float:
    """前 k 个检索结果中命中的相关文档数 / 相关文档总数。

    retrieved 不足 k 个时就用全部；relevant 为空时抛出 ValueError（recall 无定义）。
    """
    # TODO: 按文档字符串实现
    raise NotImplementedError("TODO: 实现 recall_at_k")


# ---------------------------------------------------------------------------
# 【已提供】把上面的部件拼成检索与评测流程
# ---------------------------------------------------------------------------

METHODS = ("bm25", "dense", "hybrid")


def rank_ids(scores: Sequence[float], doc_ids: Sequence[str]) -> List[str]:
    """按分数从高到低返回文档 ID；分数相同时保持 doc_ids 中的原始顺序。"""
    order = sorted(range(len(doc_ids)), key=lambda i: -scores[i])
    return [doc_ids[i] for i in order]


def search(method: str, query: str, docs: Dict[str, str], top_n: int = 10) -> List[str]:
    """用指定方法检索，返回前 top_n 个文档 ID。

    bm25 / dense 只返回分数大于 0 的文档（分数为 0 表示完全没有匹配）。
    hybrid = 对 BM25 和 dense 各自的前 top_n 个结果做 RRF 融合（生产中也通常只融合各路的候选集）。
    """
    ids = list(docs)
    texts = [docs[i] for i in ids]
    if method in ("bm25", "dense"):
        scores = bm25_scores(query, texts) if method == "bm25" else dense_scores(query, texts)
        matched = [(i, s) for i, s in zip(ids, scores) if s > 0]  # 分数为 0 说明完全没匹配上，不算召回
        return rank_ids([s for _, s in matched], [i for i, _ in matched])[:top_n]
    if method == "hybrid":
        fused = rrf_fuse([search("bm25", query, docs, top_n), search("dense", query, docs, top_n)])
        return [doc_id for doc_id, _ in fused][:top_n]
    raise ValueError(f"未知方法：{method}，可选 {METHODS}")


def evaluate(method: str, docs: Dict[str, str], queries: Sequence[dict], k: int = 3) -> float:
    """在标注查询集上计算平均 recall@k。queries 中每项形如 {"query": str, "relevant": [doc_id, ...]}。"""
    total = 0.0
    for q in queries:
        total += recall_at_k(search(method, q["query"], docs), q["relevant"], k)
    return total / len(queries)
