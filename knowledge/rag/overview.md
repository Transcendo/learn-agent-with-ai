---
id: rag.overview
title: RAG 概览
level: L1
prerequisites: [basics.embeddings]
tags: [rag, retrieval, grounding, indexing, hallucination, citation]
interview_weight: high
sources:
  - id: src.paper-rag
  - id: src.paper-rag-survey
  - id: src.ms-genai-for-beginners
    path: 15-rag-and-vector-databases/README.md
  - id: src.claude-cookbooks
    path: capabilities/retrieval_augmented_generation/guide.ipynb
  - id: src.paper-ft-vs-rag
  - id: src.paper-lost-in-the-middle
related_questions: [q.rag.0001, q.rag.0002, q.rag.0003]
related_exercises: []
status: draft
updated: 2026-11-18
---

## TL;DR

检索增强生成（Retrieval-Augmented Generation，RAG）在模型生成答案之前，先从外部知识库中检索与问题相关的片段，再把这些片段放进提示词，让模型**依据资料作答**。它主要解决模型参数知识**过时、缺少私有知识、难以溯源**的问题。更新知识时只需更新索引，不需要重新训练模型。

## 为什么需要它

- **知识截止**：预训练数据有截止日期，模型不知道之后发生的事，也不知道昨天刚改的产品文档。
- **私有知识**：企业文档、工单、代码库从未进入训练数据，模型只能凭空猜测。
- **幻觉与可追溯**：模型对不知道的内容也可能回答得很流畅。把检索到的原文放进上下文后，可以要求模型“只依据资料回答并标注出处”，用户能够核对。
- **更新与合规成本**：用微调把知识写进权重，更新慢，难以删除某份文档的影响，也很难按用户权限隔离。RAG 改动索引后立即生效，检索时还可以按权限过滤。
- **上下文不是无限的**：即使上下文窗口很长，每次都把整个知识库放进去，成本和延迟也难以接受。研究还发现，模型对长上下文中间位置信息的利用往往明显弱于开头和结尾（Lost in the Middle）。

## 核心原理

RAG 由两条链路组成：**离线索引**和**在线问答**。

```mermaid
flowchart LR
  subgraph OFF [离线索引]
    D["原始文档"] --> P["解析 / 清洗"] --> C["切分 chunk"] --> E["Embedding / 建倒排"] --> I[("索引 + 元数据")]
  end
  subgraph ON [在线问答]
    Q["用户问题"] --> QT["查询处理（可选改写）"] --> R["检索 top-k"] --> RR["重排（可选）"] --> G["拼装提示词 → LLM"] --> A["答案 + 引用"]
  end
  I --> R
```

```python
# 离线：文档 → 块 → 向量 + 元数据
for doc in load_documents():
    for chunk in split(parse(doc)):
        index.add(id=chunk.id, vector=embed(chunk.text), text=chunk.text,
                  meta={"doc_id": doc.id, "title": doc.title, "acl": doc.acl})

# 在线：检索 → （重排）→ 生成
def answer(question, user):
    hits = index.search(embed(question), top_k=20, filter={"acl": user.groups})
    hits = rerank(question, hits)[:5]                       # 可选
    context = "\n\n".join(f"[{h.id}] {h.text}" for h in hits)
    prompt = ("仅根据下列资料回答；资料不足时直接说明“资料中没有相关信息”，"
              "并用 [id] 标注每个结论的出处。\n\n" + context + "\n\n问题：" + question)
    return llm(prompt)
```

几个关键点：

1. **检索质量决定上限**：正确资料没有被检索到，生成环节无法弥补。
2. **提示词要约束模型行为**：要求模型依据资料回答、标注引用，并允许回答“不知道”。
3. **元数据与检索同样重要**：文档 ID、标题、更新时间、权限标签用于过滤、引用和增量更新。

**术语来源**：Lewis et al. (2020) 提出的原始 RAG 把稠密向量索引（非参数记忆）和 seq2seq 生成模型（参数记忆）结合起来，并端到端地联合微调查询编码器和生成器（文档编码器和索引保持固定，避免反复重建索引）。如今工程上说的 RAG 通常更松散：检索结果拼进提示词，交给一个**不做任何训练**的 LLM。

## 关键细节与变体

- **Naive / Advanced / Modular RAG**（Gao et al. 综述的划分）：
  - Naive：索引 → 检索 → 生成，直接串联。
  - Advanced：在检索前（查询改写）和检索后（重排、上下文压缩）增加优化。
  - Modular：把各个环节做成可替换、可编排的模块，支持路由、迭代检索等。
- **检索方式**：稠密向量检索、BM25 关键词检索，以及两者结合的混合检索（→ `rag.retrieval`）。
- **各环节的专题**：切分（→ `rag.chunking`）、重排（→ `rag.rerank`）、查询改写（→ `rag.query-transform`）、评测（→ `rag.evaluation`）。
- **“R” 不一定是向量库**：搜索引擎 API、SQL 查询（Text-to-SQL）、知识图谱（→ `rag.graph-rag`）都可以作为检索源。表格和数值类问题往往更适合结构化查询。
- **Agentic RAG**：由模型决定是否检索、检索什么、检索几次（→ `rag.agentic-rag`）。

## 工程实践与权衡

**RAG、微调与长上下文的比较**（面试高频）：

| 维度 | RAG | 微调 | 直接放进长上下文 |
|---|---|---|---|
| 知识更新 | 改索引即可 | 需要重新训练 | 每次请求都要携带 |
| 溯源引用 | 天然支持 | 很难 | 可以，但难以精确定位 |
| 权限隔离 | 检索时按 ACL 过滤 | 几乎做不到 | 由调用方控制拼接内容 |
| 更适合 | 事实性、频繁变化、私有的知识 | 输出格式、风格、任务行为、领域表达方式 | 文档少、一次性分析 |
| 主要成本 | 检索链路的建设与维护 | 数据构造与训练 | 每次请求的 token 成本和延迟 |

- 有研究在知识注入任务上比较过两者，结论是 RAG 一致优于无监督微调，而且模型很难通过无监督微调学会新事实；论文也发现，训练时让模型见到同一事实的多种表述能部分缓解这个问题（Ovadia et al., 2023）。
- 三种方式可以**组合使用**：微调教会模型“怎样利用资料作答、按什么格式输出”，RAG 负责提供“资料”；长上下文则允许召回更多、更大的块。

**落地坑点**：

- **文档解析决定上限**：PDF 表格、页眉页脚、扫描件 OCR 一旦解析错误，后面的环节都无法补救。
- **权限要在检索阶段过滤**，不能等生成之后再过滤，否则无权查看的内容已经进入上下文。
- **处理无答案的情况**：允许模型拒答，并结合检索分数阈值使用。
- **提示注入**：检索到的文档属于不可信输入，可能包含恶意指令（→ `prompt.injection`）。
- **增量更新与删除**：维护文档 ID 到 chunk ID 的映射，文档更新或删除时清理旧 chunk。
- **可观测性**：记录查询、改写结果、召回的 chunk ID 和分数、最终提示词，供 bad case 排查使用。

## 常见误区

- **RAG 等于向量数据库**：向量库只是索引的一种实现，关键词检索、SQL、搜索 API 同样可以承担检索。
- **有了 RAG 就不会幻觉**：检索错误、资料互相冲突、模型没有忠实于资料，都会产生错误答案。
- **top-k 越大越好**：更多块意味着更多噪声、更高成本，模型也可能被无关内容干扰。
- **答错了就去调提示词**：多数问题出在检索侧，应该先确认正确资料是否被召回。
- **长上下文模型会淘汰 RAG**：成本、延迟、权限和可更新性仍然需要检索，两者是互补关系。

## 面试视角

- 高频问法：
  - “什么是 RAG？讲讲完整流程。”（→ `q.rag.0001`）
  - “RAG、微调、长上下文怎么选？”（→ `q.rag.0002`）
  - “RAG 答错了你怎么排查？”（→ `q.rag.0003`）
- 回答框架：**一句话定义 → 离线和在线两条链路 → 解决什么问题 → 与微调、长上下文对比 → 失败模式（检索、排序、生成、知识缺失）及排查 → 用评测驱动迭代**。

## 动手

仓库内暂无实验。可以跟着 Claude Cookbooks 的 RAG guide 跑通一遍“基础 RAG → 摘要索引 → 重排”的递进过程，并观察每一步检索指标的变化。

## 参考来源

- [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401) — `src.paper-rag`（RAG 原始论文）
- [Retrieval-Augmented Generation for Large Language Models: A Survey](https://arxiv.org/abs/2312.10997) — `src.paper-rag-survey`（Naive / Advanced / Modular RAG 的划分）
- [Generative AI for Beginners · 15 RAG and Vector Databases](https://github.com/microsoft/generative-ai-for-beginners/tree/main/15-rag-and-vector-databases) — `src.ms-genai-for-beginners`（入门流程讲解）
- [Claude Cookbooks · Retrieval Augmented Generation](https://github.com/anthropics/claude-cookbooks/tree/main/capabilities/retrieval_augmented_generation) — `src.claude-cookbooks`（从基础 RAG 到重排的递进实现与评测）
- [Fine-Tuning or Retrieval? Comparing Knowledge Injection in LLMs](https://arxiv.org/abs/2312.05934) — `src.paper-ft-vs-rag`（RAG 与无监督微调在知识注入上的对比）
- [Lost in the Middle: How Language Models Use Long Contexts](https://arxiv.org/abs/2307.03172) — `src.paper-lost-in-the-middle`（长上下文中间位置信息利用变差）
