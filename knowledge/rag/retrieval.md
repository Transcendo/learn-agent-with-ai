---
id: rag.retrieval
title: 向量检索与混合检索
level: L2
prerequisites: [basics.embeddings, rag.overview]
tags: [dense-retrieval, bm25, hybrid-search, rrf, ann, hnsw, ivf, metadata-filter]
interview_weight: high
sources:
  - id: src.paper-dpr
  - id: src.wiki-okapi-bm25
  - id: src.paper-rrf
  - id: src.paper-beir
  - id: src.paper-hnsw
  - id: src.paper-faiss
  - id: src.claude-cookbooks
    path: capabilities/contextual-embeddings/guide.ipynb
  - id: src.rag-techniques
    path: all_rag_techniques/fusion_retrieval.ipynb
related_questions: [q.rag.0007, q.rag.0008, q.rag.0009, q.rag.0023, q.sysdesign.0017]
related_exercises: [ex.rag.naive-to-hybrid, ex.rag.debug-recall-collapse]
status: reviewed
updated: 2026-12-18
---

## TL;DR

检索负责把查询变成一个按相关性排好序的候选 chunk 列表。**稠密检索**（dense retrieval）用向量相似度捕捉语义；**稀疏检索**（sparse retrieval，典型代表是 BM25）精确匹配词项。两者的错误模式互补，所以生产中常用**混合检索**（hybrid search）：两路并行召回，再用 RRF 等方法融合排名。

## 为什么需要它

- **措辞不同、语义相同**：例如“怎么退款”和“退货流程说明”。关键词几乎不重合，稠密检索能找到，BM25 往往找不到。
- **必须精确匹配的词**：错误码 `ERR-4031`、产品型号、人名、内部缩写、新出现的术语。embedding 模型可能从未见过这些词，向量相似度不可靠，这时 BM25 更稳。
- **领域外泛化**：BEIR 基准的结论是，BM25 是稳健的零样本基线，而稠密模型在训练领域之外的表现常常不如预期。
- **规模**：知识库可能有上亿个块，需要近似最近邻（ANN）索引，才能在毫秒级返回结果。

## 核心原理

**1. 稠密检索（双编码器，bi-encoder）**

- 查询和文档**分别**经过编码器得到向量（DPR 是经典做法）。文档向量可以离线预先计算。
- 相关性用余弦相似度或点积衡量。向量归一化后，两者等价。
- 查询和文档必须使用**同一个模型**编码。部分模型要求给查询和文档加不同的前缀或指令，用错会影响效果。

**2. BM25（稀疏检索）**

```text
score(q, d) = Σ_{t ∈ q}  IDF(t) · tf(t,d) · (k1 + 1) / ( tf(t,d) + k1 · (1 − b + b · |d| / avgdl) )
IDF(t)      = ln( (N − n(t) + 0.5) / (n(t) + 0.5) + 1 )
```

- **IDF**：包含该词的文档越少，这个词的权重越高。`n(t)` 是包含 t 的文档数，N 是文档总数，`|d|` 是文档 d 的词数，avgdl 是全部文档的平均词数。IDF 中的 `+1` 保证权重非负（原始 Robertson–Spärck Jones 形式在 n(t) > N/2 时为负）。
- **tf 饱和**（k1）：词频增加带来的得分增长逐渐趋于平缓，避免同一个词重复很多次就刷高分数。
- **长度归一化**（b）：长文档天然包含更多词，需要按长度做惩罚，b = 0 表示不做归一化，b = 1 表示完全按长度归一化。k1 通常取 1.2–2.0（Lucene / Elasticsearch 默认 1.2，本仓库实验用 1.5），b 常取 0.75。
- 查询中重复出现的词：本仓库实验按去重后的查询词求和；有些实现会再乘一个查询词频项，短查询下差别不大。
- 中文需要先分词，分词质量直接影响召回效果。没有分词器时，最简单的做法是把每个汉字当作一个词（本仓库实验就是这样做的），代价是会出现“适合”和“合适”这类单字层面的误匹配。

**3. 混合检索与倒数排名融合（Reciprocal Rank Fusion，RRF）**

两路的分数尺度完全不同：BM25 没有上界，余弦相似度的分布又取决于具体模型，所以不能直接相加。RRF 只使用**名次**：

```text
RRF(d) = Σ_r  1 / (k + rank_r(d))      rank 从 1 开始；d 不在第 r 路结果中时，这一路贡献 0
```

```python
from collections import defaultdict

def rrf(rankings, k=60):                       # k=60 是原论文使用的取值
    scores = defaultdict(float)
    for ranking in rankings:                   # 每一路：按相关性降序排列的 doc_id 列表
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] += 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))   # 同分按 doc_id 升序，保证结果确定
```

k 越大，头部名次之间的差距被抹得越平。同时出现在多路结果中的文档会获得更高的分数。反过来，只被一路召回、而且排名不靠前的相关文档，RRF 也很难把它提上来；每一路的截断深度 top-N 同样会影响融合结果。

```mermaid
flowchart LR
  Q["查询"] --> DE["稠密检索 top-N"]
  Q --> SP["BM25 top-N"]
  DE --> F["RRF 融合"]
  SP --> F
  F --> RR["重排 → top-k"]
```

**4. 近似最近邻（ANN）索引**

| 索引 | 原理 | 主要参数 | 特点 |
|---|---|---|---|
| Flat | 暴力计算全部距离 | — | 精确，可作为评估 ANN 召回的基准；耗时随数据量线性增长 |
| HNSW | 多层近邻图，从上层粗略定位，逐层贪心搜索 | M、efConstruction、efSearch | 召回高、延迟低；内存占用大，删除操作麻烦 |
| IVF | 先用 k-means 聚类，查询时只搜索最近的 nprobe 个簇 | nlist、nprobe | 内存较省；召回率对 nprobe 敏感 |
| PQ / 标量量化 | 把向量压缩成短码 | 子空间数、位数 | 大幅节省内存，但有精度损失，常配合原始向量做二次排序 |

## 关键细节与变体

- **学习型稀疏表示**（如 SPLADE）：用模型为词项学习权重，并做词项扩展，兼顾倒排索引的效率和一定的语义能力。
- **多向量 / 延迟交互**（ColBERT）：为每个 token 保留一个向量，精度更高，但存储量也更大（→ `rag.rerank`）。
- **加权融合**：先把各路分数归一化（min-max 或 z-score），再按权重线性相加。这种方法能保留分数强度信息，但需要标注数据来调整权重。
- **元数据过滤**（三种方式各有问题）：
  - 后过滤（先 ANN 取 top-N，再按条件过滤）：过滤条件很严格时，可能剩下不足 k 条。
  - 先过滤（先选出符合条件的子集，再在子集里检索）：结果准确，但子集很大时接近暴力搜索。
  - 遍历中过滤（在图搜索过程中跳过不符合条件的节点）：条件很严格时，可走的路径变少，召回率下降。
  - 不同引擎的实现差异很大，要查清具体行为并实测。
- **多样性**：最大边际相关性（Maximal Marginal Relevance，MMR）在相关性和与已选结果的差异之间做权衡，减少近似重复的块。
- **Contextual BM25**：为块补充上下文后，同时用于向量索引和 BM25 索引（见 `rag.chunking` 和 Claude Cookbooks 的 contextual-embeddings 示例）。

## 工程实践与权衡

- **分别评估每一路**：在评测集上分别计算稠密检索、BM25 和融合结果的 recall@k，确认混合检索确实带来增益。
- **embedding 模型选型**：考虑语言（中文能力）、领域、最大输入长度、向量维度（影响存储和延迟）。公开排行榜只能作参考，最终要在自己的数据上评测。领域差异大时，可以用领域内的问答对和难负例（hard negatives）微调模型。
- **更换模型必须全量重建**：不同模型的向量空间互不兼容，旧文档向量和新查询向量不能混用。
- **容量估算**：内存 ≈ 向量数 × 维度 × 每维字节数。例如 100 万个 768 维 float32 向量，约 3 GB（1e6 × 768 × 4 B），还要加上索引结构本身的开销。
- **ANN 调参**：用 Flat 精确检索的结果作为参照，测量 ANN 的召回率，在召回、延迟、内存三者之间找平衡点。
- **权限和多租户**：在检索层强制过滤或按租户分区，不要依赖生成阶段做过滤。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：尺度未校准直接相加，或 RRF 写错成 0-based + 覆写(=)且不去重
def fuse_bad_raw(bm25_hits, dense_hits):
    # 隐患1：BM25 无上界(0~25)，余弦仅 [0,1]，直接相加等于完全退化成纯 BM25
    scores = {d: s for d, s in bm25_hits}
    for d, s in dense_hits: scores[d] = scores.get(d, 0.0) + s
    return sorted(scores.items(), key=lambda kv: -kv[1])

def rrf_bad(rankings, k=60):
    scores = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking):            # 隐患2：0-based 排名偏移
            scores[cid] = 1.0 / (k + rank)              # 隐患3：覆写而非 +=，BM25 #1 被 Dense #9 覆盖！
    return sorted(scores.items(), key=lambda kv: -kv[1])

# Production Pattern：1-based 排名 + 单路去重 + 跨路加权累加(+=) + 确定性平局排序
def rrf_prod(rankings, weights=None, k=60):
    weights = weights or [1.0] * len(rankings)
    scores = {}
    for ranking, w in zip(rankings, weights):
        seen = set()                                    # 防单路内重复 ID 重复加分
        for rank, cid in enumerate(ranking, start=1):
            if cid in seen: continue
            seen.add(cid)
            scores[cid] = scores.get(cid, 0.0) + w / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
```

### 工程参考量级

以下为向量索引容量估算、检索延迟与 RRF 平滑常数的典型生产量级及可推导公式（非特定论文跑分）：

| 维度 | 典型工程量级 / 推导公式 | 实例估算与工程含义 |
|---|---|---|
| 原始向量存储 | $M_{\text{raw}} = N \times d \times b$（FP32=4 B，FP16=2 B，SQ8=1 B，Binary=0.125 B） | `1M × 1024d` FP32 ≈ `4.1 GB`；`500M × 1024d` FP16 ≈ `1.0 TB` |
| HNSW 内存总开销 | 原始向量 + 邻接图指针与元数据，通常为 $1.5\text{–}2.0 \times M_{\text{raw}}$ | `500M` 向量纯内存 HNSW 需 `1.5–2.0 TB RAM`，亿级规模需 SQ8/PQ/Binary 量化 + DiskANN 磁盘分层，将热内存压低 `4–8×` |
| 检索阶段 P95 延迟 | BM25 单分片 `5–30 ms`；HNSW 内存 `5–25 ms`；DiskANN `15–60 ms` | 两路并行扇出 + 前置 ACL 过滤 + RRF 融合通常控制在 `30–120 ms` |
| RRF 平滑常数 $k$ 的头部斜率 | 1-based 下第 1 名 `1/(k+1)`，第 2 名 `1/(k+2)` | `k=60` 时双路第 10 名（`2/70 ≈ 0.0286`）稳压单路第 1 名（`1/61 ≈ 0.0164`）；若误设 `k=1`，单路偶发第 1 名（`0.50`）碾压双路第 5 名（`0.33`），退化为单路主导 |
| 召回截断深度配比 | 单路 `top_n = 30–100` → RRF 融合后留 `30–100` 进精排 → 最终 `top_k = 5–10` | `top_n` 过小（如仅取 5）会让仅在单路排 6–15 名的跨路共识文档直接丢失 |

## 常见误区

- **向量检索一定比关键词检索好**：遇到专有名词、编号、领域外数据时，BM25 经常更好。
- **把 BM25 分数和余弦相似度直接相加**：两者的尺度不可比，结果会被其中一路主导。
- **余弦相似度阈值可以通用**：阈值会因模型和查询而异，需要在自己的数据上标定。
- **换了 embedding 模型，只重新计算查询向量**：文档向量也必须全部重新计算。
- **ANN 召回等于精确召回**：ANN 是近似算法，参数设置会直接影响召回率。

## 面试视角

- 高频问法：
  - “向量检索和 BM25 的原理与区别？为什么要用混合检索？”（→ `q.rag.0007`）
  - “两路检索结果怎么融合？写出 RRF 公式。”（→ `q.rag.0008`）
  - “千万级向量加权限过滤，怎么做索引选型和调优？”（→ `q.rag.0009`）
  - “混合检索 RRF 上线后出现精确错误码文档掉出 Top-5，如何排查并修复 0-based 排名与覆写缺陷？”（→ `q.rag.0023`）
  - “亿级文档实时增删、5 分钟 ACL 生效的混合检索 + GraphRAG 协同问答系统怎么做存储与前置过滤设计？”（→ `q.sysdesign.0017`）
- 回答框架：**双编码器机制 → BM25 三要素（IDF、tf 饱和、长度归一化） → 两者的错误模式互补 → 融合方式（RRF 与加权） → ANN 索引的召回、延迟、内存权衡 → 过滤与权限 → 用 recall@k 验证**。

## 动手

- **从零实现实验 `ex.rag.naive-to-hybrid`**（`exercises/rag/naive-to-hybrid/`，约 60 分钟，只用 Python 标准库）：在同一个评测集上分别实现 BM25 和一个玩具版稠密检索，再用 RRF 融合两路结果，对比各方案的 recall@k，亲眼看到“精确匹配”和“模糊匹配”各自失败的查询。注意：实验中的“稠密检索”是字符 n-gram TF-IDF 加余弦相似度，只能模拟 embedding 对词形变化和拼写错误的容忍，**没有真正的语义**（例如认不出“显存”和“GPU 内存”是一回事），换成真实 embedding 模型后结论可能不同。
- **生产故障排障沙盒 `ex.rag.debug-recall-collapse`**（`exercises/rag/debug-recall-collapse/`，约 60 分钟，对应实战编码题 `q.rag.0023`）：复现 `rrf_fuse` 中“0-based 排名 + 覆写 `=` 导致 BM25 #1 精确错误码文档反被 Dense #9 覆盖踢出 Top-5”的真实事故，运行 `python3 demo.py -v` 对比单路与融合 trace，并用 `python3 -m unittest tests.test_recall_collapse.TestRRFFusion` 验证修复效果。
- **延伸阅读**：RAG_Techniques 中的 `fusion_retrieval` notebook。

## 参考来源

- [Dense Passage Retrieval for Open-Domain Question Answering](https://arxiv.org/abs/2004.04906) — `src.paper-dpr`（双编码器稠密检索）
- [Okapi BM25 (Wikipedia)](https://en.wikipedia.org/wiki/Okapi_BM25) — `src.wiki-okapi-bm25`（公式与参数含义）
- [Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf) — `src.paper-rrf`（RRF 原始论文，k=60）
- [BEIR: A Heterogenous Benchmark for Zero-shot Evaluation of Information Retrieval Models](https://arxiv.org/abs/2104.08663) — `src.paper-beir`（BM25 是稳健的零样本基线）
- [Efficient and robust approximate nearest neighbor search using HNSW graphs](https://arxiv.org/abs/1603.09320) — `src.paper-hnsw`
- [The Faiss library](https://arxiv.org/abs/2401.08281) — `src.paper-faiss`（IVF、PQ 等索引及其权衡）
- [Claude Cookbooks · Contextual Embeddings](https://github.com/anthropics/claude-cookbooks/tree/main/capabilities/contextual-embeddings) — `src.claude-cookbooks`（Contextual BM25 与混合检索示例）
- [RAG_Techniques · fusion_retrieval](https://github.com/NirDiamant/RAG_Techniques/blob/main/all_rag_techniques/fusion_retrieval.ipynb) — `src.rag-techniques`
