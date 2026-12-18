---
id: basics.embeddings
title: 向量表示与 Embedding
level: L1
prerequisites: [basics.neural-networks]
tags: [embedding, vector, cosine-similarity, contrastive-learning, bi-encoder, semantic-search]
interview_weight: high
sources:
  - id: src.paper-word2vec
  - id: src.paper-bert
  - id: src.paper-sbert
  - id: src.paper-mteb
  - id: src.paper-mrl
  - id: src.paper-clip
related_questions: [q.basics.0001, q.basics.0002, q.basics.0003]
related_exercises: []
status: reviewed
updated: 2026-11-17
---

## TL;DR

Embedding（向量表示/嵌入）把离散对象（词、句子、文档、图片）映射成一个稠密的实数向量，并且让**语义相近的对象在向量空间中距离也相近**。有了它，“找意思相近的内容”就变成了“找距离最近的向量”，这是语义检索、RAG 召回、聚类、推荐等应用的基础。

## 为什么需要它

计算机处理文本，最直接的表示是 one-hot：词表有多大，向量就有多少维，每个词只有一位是 1。这种表示有两个问题：维度极高且稀疏；任意两个词之间的距离都相同，表达不出“猫”和“狗”比“猫”和“汽车”更接近。

关键词匹配（如 BM25）也有类似局限：用户问“怎么退款”，文档写的是“退货流程”，字面不重合就召回不到。Embedding 基于**分布式假设**（出现在相似上下文中的词，意思也相近）从数据中学习表示，能捕捉同义、近义、改写等语义关系。

## 核心原理

**两个层面的 Embedding，不要混淆**：

1. **Token 嵌入**：LLM 内部的嵌入矩阵（词表大小 × d_model），每个 token ID 查表得到一个向量，作为 Transformer 的输入（见 `basics.transformer`），随模型一起训练。
2. **文本嵌入（句向量）**：由专门的 Embedding 模型把一整段文本编码成**一个**固定长度的向量，用于检索和相似度计算。应用开发中说的“Embedding 模型”通常指这一类。

**演进脉络**：

- **静态词向量**（word2vec 等）：用“根据上下文预测词”或“根据词预测上下文”的浅层网络训练，每个词只有一个向量，无法区分多义词（“苹果”手机与“苹果”水果）。
- **上下文相关表示**（BERT 等）：同一个词在不同句子中得到不同的向量。但未经专门训练，直接拿 BERT 的输出做句向量，相似度效果通常并不好。
- **专门训练的句向量模型**（Sentence-BERT 及后续模型）：在 Transformer 编码器之上做池化（平均池化、取 CLS 位置或最后一个 token），并用**对比学习**专门优化“相似文本向量靠近”。

**对比学习（contrastive learning）**是现代文本 Embedding 模型的主流训练方法：准备（查询，相关文本）正样本对，把同一批次中其他样本当作负样本，再加入“看起来像但不相关”的**困难负样本（hard negatives）**，让正样本对的相似度高于所有负样本：

```python
q = normalize(encoder(queries))        # [B, d]
p = normalize(encoder(positives))      # [B, d]，第 i 个是第 i 个查询的正样本
logits = q @ p.T / tau                 # [B, B]，非对角线元素充当批内负样本
loss = cross_entropy(logits, labels=arange(B))   # InfoNCE：让对角线得分最高
```

**相似度度量**：

- **余弦相似度**：只看方向，不看长度，取值在 [−1, 1]。
- **点积**：同时受方向和长度影响。
- **欧氏距离**：越小越相似。
- 向量做 L2 归一化后，三者给出的排序一致（‖a−b‖² = 2 − 2·cos(a, b)），所以很多系统先归一化，再用点积计算，速度更快。

```mermaid
flowchart LR
  D["文档切块"] --> E1["Embedding 模型"] --> I["向量索引（离线构建）"]
  Q["用户查询"] --> E2["同一个 Embedding 模型"] --> S["近似最近邻搜索"]
  I --> S --> R["Top-k 候选 → 重排 / 交给 LLM"]
```

## 关键细节与变体

- **双塔与交叉编码器**：双塔（bi-encoder）把查询和文档分别编码，文档向量可以离线预先计算，适合大规模召回；交叉编码器（cross-encoder）把两段文本拼在一起联合编码，更准但每对都要算一次，适合对少量候选重排（见 `rag.rerank`）。
- **非对称检索**：查询短、文档长，两者分布不同。一些模型要求在查询和文档前加不同的前缀或任务指令，必须按模型说明使用，否则效果下降。
- **维度与可截断表示**：维度越高，存储和检索成本越高，但效果不一定线性提升。Matryoshka 表示学习（MRL）训练出的向量可以只取前若干维使用，用少量精度损失换存储和速度。
- **稠密与稀疏**：稠密向量擅长语义匹配；BM25 等稀疏表示擅长精确词匹配。两者结合就是混合检索（见 `rag.retrieval`）。
- **多模态 Embedding**：CLIP 等模型把图片和文本映射到同一个向量空间，支持“以文搜图”。
- **输入长度上限**：超出模型最大长度的文本会被截断，长文档需要先切分（见 `rag.chunking`）。

## 工程实践与权衡

| 问题 | 做法 |
|---|---|
| 模型选型 | 先看语言和领域是否匹配，参考 MTEB 等公开榜单初筛，但**必须在自己的标注数据上评测**（Recall@k、MRR、nDCG）；同时考虑维度、最大输入长度、延迟、能否私有化部署、许可证 |
| 索引与查询一致 | 建索引和查询必须用**同一个模型、同一版本、同样的预处理和前缀**；不同模型的向量不在同一个空间，换模型就要全量重新向量化，因此要在向量旁记录模型名和版本 |
| 存储成本 | float32 向量约占 `条数 × 维度 × 4` 字节，例如 100 万条 1024 维约 4 GB；可以用降维、int8 或二值量化压缩，代价是精度略降 |
| 相似度阈值 | 不同模型的分数分布差异很大，“相似度大于 0.8 才算相关”这种阈值必须按模型在验证集上校准 |
| 已知弱点 | 产品型号、编号、人名等精确匹配，数字比较，否定（“不支持 X”与“支持 X”往往很近），长文本压缩成单个向量后丢细节 → 用混合检索、重排序、合理切分来弥补 |
| 领域效果差 | 收集领域内的（查询，相关文档）对，加入困难负样本微调 Embedding 模型；先确认问题出在召回而不是切分或生成 |

## 常见误区

- **“相似度分数有绝对含义”**：0.8 在一个模型里很高，在另一个模型里可能很普通，只能在同一模型内比较排序。
- **“直接用聊天 LLM 的隐藏状态当句向量就行”**：没有经过对比学习等专门训练的表示，通常不适合做相似度计算。
- **“不同模型的向量可以混在一个索引里”**：向量空间不兼容，混用会让检索结果失去意义。
- **“维度越高越好”**：维度只是容量上限，效果取决于训练；维度翻倍意味着存储和计算也翻倍。
- **“Embedding 理解了语义，所以什么都能召回”**：它对否定、数字和罕见专有名词并不可靠。

## 面试视角

- 高频问法：“什么是 Embedding？为什么向量距离能表示语义？Embedding 模型是怎么训练的？”（→ `q.basics.0001`）
- 高频问法：“给一个中文企业知识库选 Embedding 模型，你怎么选、怎么评估？”（→ `q.basics.0002`）
- 高频问法：“线上发现某类查询召回很差，怎么分析和改进？”（→ `q.basics.0003`）
- 回答框架：**定义（离散 → 稠密向量，语义相近即距离相近）→ 区分 token 嵌入与句向量 → 训练方式（对比学习、正负样本）→ 相似度度量与归一化 → 工程问题（选型评测、一致性、成本、弱点与补救）**。

## 动手

暂无实验。最小练习：用任意一个开源句向量模型，把 10 条中文句子（包含同义改写、否定句和带型号的句子）编码并归一化，计算两两余弦相似度矩阵，观察哪些“看起来该近”的句子并不近。

```python
import numpy as np
emb = model.encode(sentences)                          # [n, d]，model 为任一句向量模型
emb = emb / np.linalg.norm(emb, axis=1, keepdims=True) # L2 归一化
sim = emb @ emb.T                                       # 归一化后点积 = 余弦相似度
```

## 参考来源

- [Efficient Estimation of Word Representations in Vector Space](https://arxiv.org/abs/1301.3781) — `src.paper-word2vec`（静态词向量）
- [BERT](https://arxiv.org/abs/1810.04805) — `src.paper-bert`（上下文相关表示）
- [Sentence-BERT](https://arxiv.org/abs/1908.10084) — `src.paper-sbert`（双塔句向量与针对相似度的训练）
- [MTEB: Massive Text Embedding Benchmark](https://arxiv.org/abs/2210.07316) — `src.paper-mteb`（Embedding 模型的多任务评测）
- [Matryoshka Representation Learning](https://arxiv.org/abs/2205.13147) — `src.paper-mrl`（可截断的向量表示）
- [CLIP](https://arxiv.org/abs/2103.00020) — `src.paper-clip`（图文共享向量空间）
