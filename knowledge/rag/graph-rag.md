---
id: rag.graph-rag
title: GraphRAG
level: L3
prerequisites: [rag.retrieval]
tags: [graphrag, knowledge-graph, entity-extraction, community-detection, leiden, global-search, local-search, lightrag, hipporag]
interview_weight: medium
sources:
  - id: src.paper-graphrag
  - id: src.graphrag-docs
    anchor: Indexing Dataflow / Indexing Methods / Query Engine
  - id: src.microsoft-graphrag
  - id: src.paper-leiden
  - id: src.paper-lightrag
  - id: src.paper-hipporag
related_questions: [q.rag.0020, q.rag.0021]
related_exercises: []
status: draft
updated: 2026-11-18
---

## TL;DR

GraphRAG 先用 LLM 从文档中抽取实体和关系，构建知识图谱（knowledge graph），再对图做社区检测（community detection），并为每个社区预先生成摘要。查询时，它既可以从相关实体出发做局部检索（local search），也可以基于全部社区摘要做 map-reduce 式的全局汇总（global search）。它主要解决向量 RAG 不擅长的两类问题：**“整个语料讲了什么”这类全局性问题**，以及**依赖实体之间关系的多跳问题**。代价是索引成本高、更新麻烦，抽取错误还会一路传下去。

## 为什么需要它

向量 RAG 的基本假设是：答案集中在少数几个与问题语义相近的片段里。下面两类问题会打破这个假设：

- **全局性问题（global sensemaking）**：如“这批访谈记录里反复出现的主题有哪些？”。问题里没有任何词能把检索器引向正确的片段，答案本来就分散在整个语料中。GraphRAG 论文把这类问题看作“面向查询的摘要”（query-focused summarization，QFS），而不是一个检索问题。
- **关系与多跳问题**：如“A 公司的供应商里，哪些也给 B 公司供货？”。证据分散在不同文档里，单次相似度检索很难把它们一起召回。

把全部文档塞进长上下文也行不通：语料往往远超窗口，就算放得下，成本和“中间遗忘”问题也很明显。GraphRAG 的思路是**在离线阶段把语料组织成结构，并提前做好摘要**，把一部分“理解全局”的工作从查询时挪到索引时。

## 核心原理

以 Microsoft GraphRAG 的默认流水线为例（不同版本的细节会变化，以官方文档为准）：

```mermaid
flowchart LR
  D["原始文档"] --> TU["切分为文本单元 TextUnit"]
  TU --> EX["LLM 抽取实体、关系（可选：断言 claims）"]
  EX --> MG["同名实体与关系合并，LLM 汇总描述"]
  MG --> CD["层次化 Leiden 社区检测"]
  CD --> CR["为每一层社区生成社区报告"]
  TU --> EM["向量化：文本单元、实体描述、社区报告"]
  CR --> EM
  EM --> Q{"查询模式"}
  Q -->|"具体实体"| LS["Local Search"]
  Q -->|"全局主题"| GS["Global Search（map-reduce）"]
  Q -->|"折中"| DR["DRIFT Search"]
```

**索引阶段**

1. **切分**：把文档切成文本单元，抽取出的每条知识都能追溯回原文单元，便于溯源和引用。
2. **实体与关系抽取**：逐个文本单元调用 LLM，抽出实体（名称、类型、描述）和实体之间的关系（带描述）。论文中还会让模型多轮检查有没有遗漏（称为 gleanings），以提高召回。
3. **合并与摘要**：不同单元里抽到的同名实体合并，多条描述再交给 LLM 汇总成一条。
4. **社区检测**：在实体图上运行层次化 Leiden 算法，递归地划分社区，直到社区足够小。这样就得到了从“整个语料”到“局部小簇”的多层结构。Leiden 是对 Louvain 的改进，能保证划分出的社区内部是连通的。
5. **社区报告**：对每个社区，把其中的实体、关系（和断言）交给 LLM，写成一份报告：概述、关键实体、关键发现。

**查询阶段**

- **Local Search**：先用向量检索找到与问题相关的实体，再沿图扩展出相关的关系、社区报告和原文单元，拼成上下文作答。适合围绕具体实体的问题。
- **Global Search**：选定某一层社区的报告。map 阶段：每批报告各自生成带重要性评分的要点；reduce 阶段：按评分筛选要点，汇总成最终答案。层级越低，报告越细、答案越全，但调用次数也越多。
- **DRIFT Search**：先用最相关的若干社区报告给出初步答案，并生成后续子问题，再用局部检索逐个细化，在成本和全面性之间折中。
- **Basic Search**：普通的向量检索，作为对照基线。

```python
def global_search(question, reports, level, batch_tokens):
    batches = pack(reports[level], batch_tokens)                 # 按 token 预算分批
    points = []
    for b in batches:                                            # map：可以并行
        points += llm_points_with_scores(question, b)            # [(要点, 重要性评分), ...]
    top = [p for p in sorted(points, key=score, reverse=True) if score(p) > 0]
    return llm_answer(question, fit_to_budget(top))              # reduce：汇总成最终答案
```

## 关键细节与变体

- **抽取 schema**：通用抽取得到的实体类型往往很杂。按领域给出实体类型、关系类型和少量示例，并做提示词调优，效果通常比开箱配置好（官方提供了自动和手动两种 prompt tuning）。
- **低成本索引**：官方文档中的 FastGraphRAG 用传统 NLP（名词短语抽取）识别实体，用“是否出现在同一个文本单元”定义关系，只在生成社区报告时调用 LLM。官方估计图抽取占了标准索引成本的大头。这种方式便宜得多，但图的噪声更大，更适合以全局汇总为主的场景。
- **LightRAG**：把图结构和向量检索结合，提出“低层（具体实体）+ 高层（主题概念）”的双层检索，并支持增量更新，主打更轻量。
- **HippoRAG**：在知识图谱上运行 Personalized PageRank，用问题中的实体作为种子节点，一次检索就能覆盖多跳关联。论文报告它比迭代检索更省调用。
- **已有结构化图谱**：如果业务里已经有知识图谱或关系数据库（如企业关系、产品目录），更常见的做法是让模型生成图查询或 SQL，而不是再从文本里抽一遍。
- **和 Agentic RAG 的关系**：图可以作为 agent 的一个工具（查实体邻居、查社区报告），和向量检索、网页搜索并列（→ `rag.agentic-rag`）。

## 工程实践与权衡

| 维度 | 向量 RAG | GraphRAG |
|---|---|---|
| 擅长问题 | 答案集中在少数片段的事实型问题 | 全局主题汇总、实体关系、多跳关联 |
| 索引成本 | 只需要 embedding，便宜 | 每个文本单元都要调用 LLM 抽取，外加摘要和社区报告，贵很多 |
| 更新 | 增删文档只影响对应向量 | 新文档可能改变实体合并和社区划分，社区报告也要重写 |
| 查询成本 | 一次检索加一次生成 | Local 接近向量 RAG；Global 要处理大量报告，调用次数多 |
| 可解释性 | 返回原文片段 | 可以展示实体、关系和社区，但摘要是二次生成的 |
| 主要风险 | 召回不到 | 抽取错误、实体消歧失败、摘要失真会层层传递 |

- **先确认问题类型**：从真实日志中统计全局性问题和关系类问题的占比。如果绝大多数是事实型问题，向量 RAG 加混合检索和重排通常已经够用。
- **先小规模试点**：在一部分语料上建索引，估算每百万 token 的索引成本和耗时，再决定是否全量。成本估算要包括失败重试和提示词调优时的多次重建。
- **处理过期问题**：对频繁变化的语料，可以按时间或业务分区单独建图，定期重建社区报告；时效要求高的问题走向量检索或直接查数据源。
- **抽取质量要单独评测**：抽样检查实体和关系的准确率、同一实体的不同写法（简称、别名、中英文）是否合并正确。实体消歧是中文场景的常见难点。
- **评测方式**：全局性问题没有唯一标准答案。论文用 LLM 做两两对比，比较全面性（comprehensiveness）、多样性（diversity）等维度。实际项目中要同时检查答案是否忠实于原文，因为社区报告本身就是模型生成的摘要。
- **混合路由**：按问题类型路由，事实型问题走向量检索，全局性问题走 global search，实体问题走 local search（→ `rag.query-transform`）。

## 常见误区

- **GraphRAG 全面优于向量 RAG**：它主要改善全局性和关系类问题；对简单事实问题，它更贵，也未必更准。
- **“图”就是现成的知识图谱**：GraphRAG 的图是 LLM 从文本中抽出来的，本身就带有错误和噪声。
- **忽视索引成本和更新成本**：demo 语料很小，按全量语料和更新频率一算，可能根本负担不起。
- **社区报告等于原文**：报告是二次生成的摘要，可能遗漏或扭曲细节，需要能回溯到原文单元。
- **只看“答案更全面”**：全面性提升的同时，也要检查忠实度、引用和延迟。

## 面试视角

- 高频问法：
  - “GraphRAG 是怎么工作的？local search 和 global search 有什么区别？”（→ `q.rag.0020`）
  - “业务方想把现有的向量 RAG 换成 GraphRAG，你怎么评估要不要换？”（→ `q.rag.0021`）
- 回答框架：**向量 RAG 解决不了的问题类型 → 索引流水线（抽取、合并、社区检测、社区报告）→ 查询模式及适用问题 → 成本、更新、抽取误差 → 什么情况下值得用，怎么评测**。

## 动手

仓库内暂无实验。可以用 microsoft/graphrag 在一小份语料（如几十篇同一主题的文章）上建索引，分别用 local、global 和普通向量检索回答同一组问题，对比答案和 token 消耗。

## 参考来源

- [From Local to Global: A Graph RAG Approach to Query-Focused Summarization](https://arxiv.org/abs/2404.16130) — `src.paper-graphrag`（全局性问题、社区摘要、map-reduce 回答）
- [GraphRAG 官方文档](https://microsoft.github.io/graphrag/) — `src.graphrag-docs`（索引数据流、FastGraphRAG、Local / Global / DRIFT 查询）
- [microsoft/graphrag](https://github.com/microsoft/graphrag) — `src.microsoft-graphrag`
- [From Louvain to Leiden](https://arxiv.org/abs/1810.08473) — `src.paper-leiden`（社区检测算法）
- [LightRAG](https://arxiv.org/abs/2410.05779) — `src.paper-lightrag`（双层检索与增量更新）
- [HippoRAG](https://arxiv.org/abs/2405.14831) — `src.paper-hipporag`（知识图谱 + Personalized PageRank）
