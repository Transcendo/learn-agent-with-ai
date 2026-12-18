---
id: ex.rag.naive-to-hybrid
title: 从关键词检索到混合检索：BM25 + 向量 + RRF
topics: [rag.retrieval, rag.evaluation]
difficulty: 3
time_min: 60
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-11-17
---

## 目标

只用 Python 标准库，在一个 31 篇文档、10 条标注查询的小评测集上，从零实现并对比三种检索方法：

1. **BM25**：稀疏的关键词检索（sparse retrieval）
2. **玩具版稠密检索**：字符 n-gram TF-IDF 向量加余弦相似度，用来代替 embedding 模型
3. **混合检索（hybrid retrieval）**：用倒数排名融合（Reciprocal Rank Fusion, RRF）合并前两路结果

再用 **recall@k** 评测它们。完成后你应该能说清楚：两种检索各自擅长和失败的查询类型，为什么混合检索通常更稳，以及 RRF 为什么只看名次、不看分数。

## 背景

### 为什么要混合检索

| | BM25（关键词） | 稠密检索（向量） |
|---|---|---|
| 匹配方式 | 整词精确匹配，按 idf 加权 | 向量相似度，能匹配措辞不同的内容 |
| 擅长 | 稀有的专有名词、参数名、错误码、型号（`INT4`、`k1`、`HTTP 429`） | 同义改写、词形变化、拼写错误、口语化问法 |
| 典型失败 | 词形或说法不同就完全匹配不上（`hallucinate` 和 `hallucination`） | 字面相近的标识符分不开（`INT4` 和 `INT8`），稀有术语的权重被整句语义冲淡 |
| 成本 | 不需要训练，倒排索引很便宜 | 需要 embedding 模型和向量索引 |

两种方法的失败模式基本互补，所以生产系统常常两路并行，再融合结果。融合时有个麻烦：BM25 分数没有上界，余弦相似度却在 [-1, 1] 之间，两者不能直接相加。**RRF 只用名次**，每一路给文档加 `1 / (k + 名次)`，从而绕开了分数尺度不一致的问题。

### 本实验里的“稠密检索”是玩具版

实验要求离线运行、只用标准库，没法加载真正的 embedding 模型。因此 `dense_scores` 用**字符 n-gram（2-gram 和 3-gram）的 TF-IDF 向量加余弦相似度**来代替。请注意它和真实 embedding 的异同：

- **相同点**：都把文本变成向量，再用余弦相似度排序。字符 n-gram 能匹配“部分相同”的字面，例如 `reranking` 和 `reranker` 共享 `rer`、`era`、`ran`、`ank`，`chunk` 和 `chunking` 共享 `chu`、`hun`、`unk`。这能模拟 embedding 对词形变化、拼写错误的容忍度。
- **不同点**：它**没有真正的语义**。`显存` 和 `GPU 内存` 一个 n-gram 都不共享，它不会认为两者相似，而真实 embedding 会。它还会产生字面上的假相似，例如 `ranking` 和 `chunking` 共享 `nki`、`kin`、`ing`。

所以本实验的结论是“**模糊匹配 vs 精确匹配**”的互补，而不是完整的“语义 vs 关键词”。思路可以直接迁移：在真实系统中，把 `dense_scores` 换成 embedding 模型加 ANN 索引（如 HNSW），其余代码不需要改。

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `retrieval.py` | 8 个 TODO 函数，以及已提供的 `tokenize`、`normalize`、`rank_ids`、`search`、`evaluate` | **要** |
| `corpus.py` | 文档 `DOCS` 和标注查询 `QUERIES` | 不要改，端到端测试依赖它 |
| `compare.py` | 打印三种方法在每条查询上的前 3 名和 recall@3 | 不用，完成后运行 |
| `tests/` | 验收测试 | 不用 |

### 接口约定

所有打分函数都接受**原始文本**，返回与 `docs` 一一对应的分数列表。精确定义见各函数的文档字符串，测试按文档字符串中的公式逐位核对。

| 函数 | 要点 |
|---|---|
| `bm25_scores(query, docs, k1=1.5, b=0.75)` | `idf(t) = ln(1 + (N − df + 0.5) / (df + 0.5))`；`score = Σ idf · tf·(k1+1) / (tf + k1·(1 − b + b·|d|/avgdl))`，对 **set(查询词)** 求和 |
| `char_ngrams(text, ns=(2, 3))` | 先 `normalize`，再滑动窗口；先输出全部 2-gram，再输出全部 3-gram |
| `fit_idf(docs)` | `idf(g) = ln((1 + N) / (1 + df(g))) + 1`，df 按**文档数**统计 |
| `tfidf_vector(text, idf)` | 权重 = 出现次数 × idf，丢弃不在 `idf` 中的 n-gram |
| `cosine(u, v)` | 稀疏 dict 向量；任一向量为空或模长为 0 时返回 0.0 |
| `dense_scores(query, docs)` | `fit_idf(docs)` 后，对查询和每篇文档求 `tfidf_vector`，再算余弦 |
| `rrf_fuse(rankings, k=60)` | 返回 `[(doc_id, score), ...]`；名次从 1 开始；同分时按 `doc_id` 升序 |
| `recall_at_k(retrieved, relevant, k)` | 前 k 个中命中的相关文档数 ÷ 相关文档总数；`relevant` 为空时抛出 `ValueError` |

已提供的部分：

- `tokenize`：转小写，连续的英文字母或数字算一个词，**每个汉字单独算一个词**。没有中文分词器时这是最简单的做法。
- `search(method, query, docs, top_n=10)`：`bm25` 和 `dense` 只返回分数大于 0 的前 10 个文档；`hybrid` 对这两个前 10 列表做 RRF。
- `evaluate`：计算平均 recall@k。

### 数据集是怎么设计的

10 条查询中有 6 条两种方法都能答对，这和真实评测集一样。另外 4 条用来区分两种方法。完成实验后，运行 `python3 compare.py -v` 应该能看到下表（`#n` 表示相关文档在该方法中的名次，✓ 表示进入前 3）：

| 查询 | 类型 | BM25 | dense | hybrid | 原因 |
|---|---|---|---|---|---|
| `INT4 quantization 会掉多少精度？` | keyword | ✓ #1 | ✗ #6 | ✓ #1 | dense 的前 3 名（d11、d10、d07）分别含 `quantize`、`quantized`、`quantizer`，和查询里的 `quantization` 共享大量 n-gram，但它们讲的是一般的量化方法。只有 d09 讲 INT4。BM25 中 `int4` 只出现在 d09，idf 很高，一下就能命中。 |
| `k1 对 ranking 有什么影响？` | keyword | ✓ #1 | ✗ #5 | ✓ #1 | `k1` 只贡献两三个 n-gram，信号很弱。`ranking` 让 dense 找到了 `rank`（d03）、`reranker`（d04），甚至 `chunking`（d29，属于字面上的假相似）。 |
| `LLM 为什么会 hallucinate？` | fuzzy | ✗ #6 | ✓ #1 | ✓ #2 | 文档写的是 `hallucination`，BM25 整词匹配不上，只能靠精确出现的 `LLM` 和“会、为、么”等常见字排序。dense 通过 `hallucinat` 这些共享 n-gram 找到了 d16。 |
| `chunk size 设多大合适？` | fuzzy | ✗ #7 | ✓ #1 | ✓ #3 | 文档写的是 `chunking`。BM25 只能按单字匹配“设、多、大、合、适”，结果 d14 中的“适合”也被算作命中（字的顺序相反，但单字都对得上）。dense 靠 `chu`、`hun`、`unk` 找到了 d29。 |

汇总：**BM25 recall@3 = 0.80，dense = 0.80，hybrid = 1.00**。

为什么 RRF 能把两边的优点合起来？以第一条查询为例，d09 在 BM25 中排第 1、在 dense 中排第 6，融合分数是 `1/61 + 1/66 ≈ 0.0315`。dense 的第 1 名 d11 根本不在 BM25 的候选里，融合分数只有 `1/61 ≈ 0.0164`。**RRF 偏爱两路都排得不错的文档**，压低只被一路看好的文档。

反过来看，这也是它的局限。如果相关文档只出现在一路，并且排名不靠前，RRF 也救不回来。表中第三条查询（`hallucinate`）里，d16 只以第 2 名进入混合检索的前 3，余量很小。

## 步骤

1. 阅读 `corpus.py` 和 `retrieval.py` 的文档字符串，然后运行一次测试。此时应全部报 `NotImplementedError`。
2. 实现 `bm25_scores`，用 `python3 -m unittest tests.test_retrieval.TestBM25` 单独检查。
3. 依次实现 `char_ngrams`、`fit_idf`、`tfidf_vector`、`cosine`、`dense_scores`，用 `python3 -m unittest tests.test_retrieval.TestCharNgramTfidf` 检查。
4. 实现 `rrf_fuse` 和 `recall_at_k`，分别对应 `TestRRF` 和 `TestRecallAtK`。
5. 运行全部测试：`python3 -m unittest discover -s tests -t .`
6. 运行 `python3 compare.py -v`，对照上面的表格，找出 4 条区分性查询，并用自己的话解释每条的原因。

## 验收标准

- `tests/` 中的 28 个测试全部通过（包括 `TestEndToEnd`：混合检索的 recall@3 不低于任何单一方法，并且存在两种方法各自漏掉、由另一方法和混合检索找回的查询）
- `compare.py` 输出 `bm25 recall@3 = 0.80  dense recall@3 = 0.80  hybrid recall@3 = 1.00`
- 能口头回答：
  - BM25 中 `k1` 和 `b` 分别控制什么？`b = 0` 时会怎样？
  - RRF 为什么只用名次？`k` 越大，融合结果有什么变化？
  - 混合检索在什么情况下仍然会漏掉相关文档？可以怎么改进（加大候选深度 `top_n`、给各路加权、在后面接 reranker）？
  - recall@k 和 MRR、nDCG 有什么区别？只有 10 条查询的评测集，能得出“hybrid 更好”的结论吗？

## 提示（按需逐条给出）

1. BM25：先对所有文档 `tokenize`，得到 N、每篇文档的词数和 `avgdl`。用 `collections.Counter` 统计每篇的词频，df 则要先对每篇文档的词取 `set` 再计数。
2. 对查询词求和时用 `set(tokenize(query))`，测试 `test_repeated_query_terms_count_once` 会检查这一点。
3. `char_ngrams`：`s = normalize(text)`，然后写 `[s[i:i+n] for n in ns for i in range(len(s) - n + 1)]`。注意外层循环是 n，这样才能先输出全部 2-gram。
4. `fit_idf` 和 BM25 一样，df 统计的是“出现在几篇文档里”，同一篇文档里出现多次也只算一次。
5. `tfidf_vector`：`Counter(char_ngrams(text))` 的每一项乘以 `idf[g]`，跳过 `g not in idf` 的项。
6. `cosine`：点积只需要遍历较小的那个 dict，用 `v.get(key, 0.0)` 取值。任一模长为 0 时直接返回 0.0。
7. `rrf_fuse`：`for rank, doc_id in enumerate(ranking, start=1)` 累加到 dict，最后写 `sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))`。
8. 如果单元测试都通过，`TestEndToEnd` 却失败，回头核对 BM25 的 `|d|` 是否是**词数**，`avgdl` 是否是所有文档词数的平均值，以及两个 idf 公式中的 `+0.5` 和 `+1` 是否写对。

## 进阶（可选，适合面试追问）

- 把 `top_n` 改成 3 或 30、把 RRF 的 `k` 改成 1 或 600，观察 hybrid 的 recall 和排序怎么变化。
- 实现另一种融合方式：分别做 min-max 归一化后加权求和（`α·bm25 + (1−α)·dense`），并和 RRF 对比。想一想 α 应该怎么选。
- 增加 MRR 和 nDCG@k，看看三种方法的差距是否和 recall@3 一致。
- 现在每次查询都会重新统计 df，请改成先建倒排索引（inverted index），并说明查询复杂度的变化。
- 有条件的话，把 `dense_scores` 换成真实的 embedding 模型，再看看哪些查询的结论会改变（例如加入“显存”和“GPU 内存”这类同义改写查询）。
