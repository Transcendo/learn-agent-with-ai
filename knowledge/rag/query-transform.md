---
id: rag.query-transform
title: 查询改写与扩展
level: L2
prerequisites: [rag.retrieval]
tags: [query-rewriting, multi-query, hyde, query2doc, step-back, decomposition, conversational-rag]
interview_weight: medium
sources:
  - id: src.paper-hyde
  - id: src.paper-query2doc
  - id: src.paper-rewrite-retrieve-read
  - id: src.paper-step-back
  - id: src.rag-techniques
    path: all_rag_techniques/query_transformations.ipynb
related_questions: [q.rag.0013, q.rag.0014]
related_exercises: []
status: draft
updated: 2026-11-17
---

## TL;DR

用户的原始问题往往不是好的检索查询：它可能很口语化，可能缺少上下文（多轮对话里的“它”），可能同时包含几个子问题，也可能和文档的表述方式相差很远。查询改写与扩展（query transformation）在检索之前，用规则或 LLM 把问题变成一个或多个更适合检索的查询，再合并各个查询的检索结果。

## 为什么需要它

- **查询与文档之间的鸿沟**：问题是疑问句，通常很短；文档是陈述句，篇幅较长，术语也可能不同（例如用户说“掉电快”，文档写的是“续航”）。Rewrite-Retrieve-Read 论文的出发点，就是输入文本与所需知识之间不可避免地存在这种差距。
- **多轮对话**：“那它续航多久？”如果不结合对话历史，根本无法检索。
- **复合问题**：“A 和 B 哪个更便宜，各自支持哪些协议？”一个查询向量很难同时覆盖多个信息需求。
- **问题过于具体**：有时需要先检索背景原理或上位概念，才能回答具体问题。
- **结构化约束**：问题中隐含的时间、产品线、版本等条件，更适合作为元数据过滤条件，而不是混在语义检索里。

## 核心原理

| 技术 | 做法 | 解决的问题 | 代价与风险 |
|---|---|---|---|
| 独立问题改写 | 结合对话历史，把当前问题改写成不依赖上下文的完整问题 | 指代、省略 | 一次 LLM 调用；可能改错语义 |
| 规范化 / 关键词提取 | 纠正拼写、展开缩写、提取关键词 | 口语化、错别字 | 规则需要维护 |
| 多查询（multi-query） | 生成多个不同角度的改写，分别检索后用 RRF 融合 | 单一措辞覆盖面窄 | 检索次数成倍增加 |
| 子问题分解 | 把复合问题拆成多个子问题，并行或串行检索 | 多个信息需求 | 串行时延迟累加；有依赖的分解接近 agentic 检索 |
| Step-back | 先提出一个更抽象的“后退一步”的问题，检索背景原理，再与原问题一起回答 | 缺少背景知识 | 抽象过度时可能引入无关内容 |
| HyDE | 让 LLM 先写一段“假设答案文档”，用它的向量去检索真实文档 | 问题与文档在向量空间中距离远 | 领域陌生时假设文档会跑偏 |
| Query2doc | 用 LLM 生成伪文档，拼接到原查询之后再检索（稀疏和稠密检索都适用） | 查询太短、缺少相关词 | 额外延迟；可能引入错误词项 |
| 查询结构化 | 从问题中抽取过滤条件，例如 `{"product": "X1", "year": 2025}` | 时间、类别等约束 | 抽取错误会导致过滤掉正确结果 |

**HyDE 的原理**（Gao et al., 2022）：用一个遵循指令的模型生成假设文档，这份文档的内容可能是虚构的，但它的“形状”和真实文档相似；再由无监督对比学习训练的编码器把它编码成向量，到语料库中查找相似的真实文档。论文认为，编码器的稠密瓶颈会过滤掉假设文档中的部分错误细节。注意：假设文档只用于检索，**不能**当作答案或证据。

**训练式改写器**：Rewrite-Retrieve-Read 用一个小模型充当改写器，以下游 LLM 阅读器的反馈作为奖励，通过强化学习训练改写器。这说明改写可以按“下游答得好不好”来优化，而不只是追求“改写得像人写的”。

```mermaid
flowchart LR
  H["对话历史 + 当前问题"] --> RW["改写：独立问题"]
  RW --> MQ["扩展：多查询 / 子问题 / HyDE"]
  RW --> O["保留原查询一路"]
  MQ --> S["并行检索"]
  O --> S
  S --> F["RRF 融合 + 去重"] --> R["用改写后的问题重排"] --> G["生成（仍提供原问题与历史）"]
```

```python
def transformed_retrieve(question, history, k=5):
    standalone = llm(REWRITE_PROMPT.format(history=history[-6:], q=question))  # 消解指代和省略
    variants = [question, standalone] + llm_list(MULTI_QUERY_PROMPT.format(q=standalone), n=3)
    rankings = [hybrid_search(v, top_n=50) for v in dict.fromkeys(variants)]  # 去重后并行检索
    return rerank(standalone, rrf(rankings))[:k]
```

## 关键细节与变体

- **改写提示词要设边界**：必须保留问题中的实体、型号、时间、数字、否定词；不能添加对话中没有出现过的事实；输出用结构化格式（JSON），便于程序解析和记录。
- **始终保留原查询这一路**：防止改写漂移把正确结果挤掉，融合后仍有兜底。
- **按需触发**：首轮提问或本身已经完整的问题，可以跳过改写。可以用规则或小分类器来判断，这与 Adaptive-RAG 按复杂度选择策略的思路一致（见 `rag.agentic-rag`）。
- **检索和生成使用不同的问题**：检索用改写后的查询；生成时仍把原问题和对话历史交给模型，避免答案偏离用户的真实意图。
- **话题切换**：用户换了话题时，改写不应该把上一个话题的实体带进来。
- **跨语言**：知识库是英文、提问是中文时，可以把查询翻译后检索，或者使用多语言 embedding 模型。

## 工程实践与权衡

- **延迟**：每种改写至少增加一次 LLM 调用。可以使用小模型、与其他步骤并行执行、缓存高频问题的改写结果。
- **成本**：多查询让检索次数和后续 rerank 的候选数成倍增加。
- **评测**：
  - 在同一个评测集上比较改写前后的 recall@k 和端到端质量。
  - 多轮场景要构造包含指代、省略、话题切换的测试对话。
  - 单独抽查改写质量：是否丢失约束、是否加入了臆测。
- **可观测性**：记录每次改写的输入、输出和各路命中结果，这是排查“为什么搜偏了”的关键证据。

## 常见误区

- **改写总是有益的**：对精确的关键词查询（例如错误码）做改写，反而可能引入噪声。
- **把 HyDE 生成的文档当作证据**：它只是检索用的“诱饵”，内容可能是编造的。
- **改写时丢失约束**：例如把“2024 款”“不支持”之类的关键限定词改没了。
- **多查询的结果不融合、不去重**：直接拼接会浪费上下文，并重复放入相同的块。
- **直接拿整段对话历史去做 embedding**：历史中的旧话题会稀释当前的信息需求。

## 面试视角

- 高频问法：
  - “有哪些查询改写和扩展方法？HyDE 的原理和局限是什么？”（→ `q.rag.0013`）
  - “多轮对话中追问检索不到内容，怎么设计改写？”（→ `q.rag.0014`）
- 回答框架：**为什么原始问题不适合检索 → 技术谱系（改写、扩展、分解、抽象、假设文档、结构化） → 讲清一种代表方法的机制（如 HyDE） → 风险与边界（漂移、延迟、成本） → 保留原查询并融合 → 用评测证明收益**。

## 动手

仓库内暂无实验。可以参考 RAG_Techniques 的 `query_transformations` 和 `HyDe_Hypothetical_Document_Embedding` 两个 notebook，在同一组问题上比较“原查询”“独立问题改写”“多查询 + RRF”“HyDE”四种方案的 recall@k。

## 参考来源

- [Precise Zero-Shot Dense Retrieval without Relevance Labels (HyDE)](https://arxiv.org/abs/2212.10496) — `src.paper-hyde`
- [Query2doc: Query Expansion with Large Language Models](https://arxiv.org/abs/2303.07678) — `src.paper-query2doc`
- [Query Rewriting for Retrieval-Augmented Large Language Models](https://arxiv.org/abs/2305.14283) — `src.paper-rewrite-retrieve-read`（Rewrite-Retrieve-Read，用强化学习训练改写器）
- [Take a Step Back: Evoking Reasoning via Abstraction in Large Language Models](https://arxiv.org/abs/2310.06117) — `src.paper-step-back`
- [RAG_Techniques · query_transformations](https://github.com/NirDiamant/RAG_Techniques/blob/main/all_rag_techniques/query_transformations.ipynb) — `src.rag-techniques`（改写、step-back、子问题分解示例）
