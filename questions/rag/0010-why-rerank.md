---
id: q.rag.0010
title: 为什么需要重排序：bi-encoder 与 cross-encoder
topics: [rag.rerank, rag.retrieval]
type: concept
difficulty: 2
roles: [role.llm-app-engineer]
interview_weight: high
time_min: 5
sources:
  - id: src.paper-monobert
  - id: src.paper-beir
status: draft
updated: 2026-11-17
---

## 题目

已经有向量检索了，为什么很多 RAG 系统还要再加一个 reranker？bi-encoder 和 cross-encoder 有什么区别？

## 考察意图

考察候选人是否理解两阶段检索的“漏斗”逻辑，能否从模型结构上讲清两类编码器在精度和成本上的差异，以及是否知道 rerank 的能力边界。

## 参考答案要点

1. **两阶段漏斗**：第一阶段召回要“全”，必须便宜、能覆盖全库；第二阶段精排要“准”，可以贵一些，但只处理少量候选。
2. **bi-encoder**：
   - 查询和文档分别编码，两者只在最后算一次相似度。
   - 文档向量可以预先计算，配合 ANN 检索全库。
   - 难以判断细粒度的相关性，例如否定、条件、数字比较、多个约束同时成立。
3. **cross-encoder**：
   - 把查询和文档拼接后一起编码，每一层都有 token 级交互，判断更准。
   - 文档表示无法预先计算，每个候选都要做一次前向推理，成本随候选数线性增长，所以只能用于 top-N。
4. **对生成的收益**：
   - 把真正相关的内容排到前几位，减少送进 LLM 的噪声。
   - 可以用更小的 k，节省上下文和成本。
   - 可以用分数阈值支持拒答（阈值需要标定）。
5. **能力边界**：rerank 只能对已召回的候选重新排序，召回率决定了它的上限。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 两阶段漏斗的动机：召回求全，精排求准 | 2 |
| 2 | bi-encoder 的机制、优势与局限 | 2 |
| 3 | cross-encoder 的机制，以及为什么不能用于全库（成本） | 3 |
| 4 | rerank 对生成环节的收益 | 2 |
| 5 | 指出 rerank 受召回率限制 | 1 |

## 追问链

1. 为什么不能直接用 cross-encoder 检索全库？以百万文档为例粗略说明。
2. ColBERT 这类延迟交互（late interaction）模型处在什么位置？
3. reranker 的分数能直接当作“相关概率”来设阈值吗？
4. 什么情况下你会决定不加 reranker？

## 常见错误 / 减分项

- 认为 reranker 能找回没有被召回的文档
- 混淆 bi-encoder 与 cross-encoder 的结构
- 完全不提成本和延迟
