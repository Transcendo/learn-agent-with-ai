---
id: rag.chunking
title: 文档切分
level: L2
prerequisites: [rag.overview]
tags: [chunking, chunk-size, overlap, semantic-chunking, parent-child, contextual-retrieval]
interview_weight: high
sources:
  - id: src.rag-techniques
    path: all_rag_techniques/choose_chunk_size.ipynb
  - id: src.anthropic-contextual-retrieval
  - id: src.paper-late-chunking
  - id: src.paper-dense-x-retrieval
  - id: src.paper-raptor
related_questions: [q.rag.0004, q.rag.0005, q.rag.0006]
related_exercises: []
status: draft
updated: 2026-11-17
---

## TL;DR

文档切分（chunking）把长文档拆成检索单元。块的**大小和边界**同时决定两件事：这一块能不能被检索到（向量是否聚焦），以及检索到之后信息够不够用（上下文是否完整）。切分是 RAG 中最容易被低估的调优环节，而且没有通用的最佳参数，需要结合文档结构和评测结果来确定。

## 为什么需要它

- **Embedding 有输入长度上限**：超出部分在很多实现中会被**静默截断**，块的后半部分等于没有被索引。
- **一个向量要压缩整块的语义**：块越长，多个主题混在一起，向量越“平均”，与具体问题的相似度反而下降。
- **生成阶段的上下文预算有限**：送入 LLM 的总长度大约是 k × 块大小，块太大会挤占名额，并引入噪声。
- **引用粒度**：块就是引用的最小单位，块太大时用户很难定位依据。
- **块太小同样有问题**：会丢失上下文（“该公司”“上述参数”指的是什么），检索结果也不足以回答问题。

## 核心原理

常见的切分策略，从简单到复杂：

| 策略 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| 固定长度 + 重叠 | 按 token 或字符数切分，相邻块重叠一部分 | 简单、可预测 | 会切断句子、表格和代码 |
| 递归分隔符 | 按“章节 → 段落 → 换行 → 句子 → 字符”的优先级逐级细分，直到长度达标 | 尽量在自然边界处断开 | 仍然不理解语义 |
| 结构感知 | 按 Markdown 标题、HTML DOM、代码的函数和类、PDF 版面结构切分 | 块语义完整，可附带标题路径 | 依赖解析质量，块长短不一 |
| 语义切分 | 计算相邻句子的 embedding 相似度，在相似度骤降处断开 | 按话题边界切分 | 需要为每句计算向量，阈值敏感，效果需要评测验证 |
| 命题切分 | 用 LLM 把文本改写成一条条原子事实（proposition）再索引 | 检索粒度细、精确 | 索引成本高，可能丢失原文表述 |

递归分隔符切分的核心逻辑：

```python
def split(text, max_tok, seps=("\n\n", "\n", "。", " ")):
    if n_tok(text) <= max_tok or not seps:
        return [text]                          # 已经足够小，或无法再细分（交给硬截断）
    out, buf = [], ""
    for piece in text.split(seps[0]):
        if n_tok(piece) > max_tok:             # 单段仍然太长：先收尾当前缓冲，再用更细的分隔符递归
            if buf:
                out.append(buf); buf = ""
            out += split(piece, max_tok, seps[1:])
        elif not buf or n_tok(buf + seps[0] + piece) <= max_tok:
            buf = piece if not buf else buf + seps[0] + piece   # 合并相邻小段，尽量填满
        else:
            out.append(buf); buf = piece
    if buf:
        out.append(buf)
    return out                                 # 之后再按需在相邻块之间加 overlap
```

**重叠（overlap）**：让相邻块共享一段文字，减少关键句恰好被边界切断的情况。代价是索引体积增大，并且相邻块可能同时被召回，内容重复，需要去重或合并。

## 关键细节与变体

**检索粒度与生成粒度解耦**：用于匹配的单元越小越精确，但交给 LLM 的内容需要足够完整。常见做法有：

- **小块检索、大块返回**（small-to-big / parent-child）：索引小块，命中后返回它所属的父块或整节。
- **句子窗口**：命中一个句子后，向前后各扩展若干句再送入模型。
- **命题索引**：索引原子事实，并指向原始段落（Dense X Retrieval 研究了检索粒度的影响）。

**给块补充上下文**，解决“块脱离文档后看不懂”的问题：

- **上下文标题**（contextual chunk headers）：在块前拼接文档标题和章节路径，例如“产品手册 > 第 3 章 电源 > 3.2 参数”。
- **Contextual Retrieval**（Anthropic）：把整篇文档和单个块一起交给 LLM，生成一段简短说明，交代这个块在文中的位置和语境，拼到块前，再**同时**建立向量索引和 BM25 索引。每个块都要调用一次 LLM，可以利用提示缓存（prompt caching）重复使用同一篇文档的前缀，降低成本。
- **延迟切分**（late chunking）：先用长上下文 embedding 模型对整篇文档做 token 级编码，再按块边界对 token 向量做池化。这样每个块的向量都带有全文语境，并且不需要额外训练。

**层次化索引**：RAPTOR 对块递归地聚类并生成摘要，构成一棵树。检索时可以同时命中细节块和高层摘要，适合需要综合全文的问题。

**特殊内容**：

- 表格：不要按字符硬切。小表整表作为一块；大表按行分组，并且每组重复表头；数值查询较多时，可以抽取成结构化数据，改用 SQL 查询。
- 代码：按函数或类的边界切分（可以借助 AST），保留函数签名和所在文件路径。

## 工程实践与权衡

- **先解析，再切分**：做版面分析，去掉页眉页脚，恢复阅读顺序，把表格转成保留结构的格式（Markdown 或 HTML）。解析错误是切分问题的头号来源。
- **块大小靠评测确定**：在同一个评测集上扫描多组块大小和重叠比例，比较 recall@k 和端到端答案质量。常见的起点是几百 token，但不同文档类型应分别设置，不要照搬别人的数字。
- **块大小与 top-k 联动调整**：块变小时，k 通常要增大，并且要始终满足上下文预算。
- **为每个块附加元数据**：`doc_id`、标题路径、页码、版本、更新时间、权限标签，用于过滤、引用和增量更新。
- **注意 token 计数口径**：块大小应该按 embedding 模型的 tokenizer 计算。中文按字符计数与按 token 计数差别很大。
- **切分方案要版本化**：修改切分方案需要重建全量索引，可以用新旧索引并行加灰度切换的方式上线。评测集中的“相关证据”最好用文档 ID 加原文片段或页码标注，而不是用容易变化的 chunk ID。
- **控制增强型方法的成本**：Contextual Retrieval、命题切分和 RAPTOR 都需要在建索引时大量调用 LLM，文档规模大时要评估一次性成本和更新成本。

## 常见误区

- **一个块大小用遍所有文档**：FAQ、长篇手册、代码、表格的最优粒度完全不同。
- **overlap 越大越好**：重叠过大只会让索引膨胀，结果重复。
- **语义切分一定比固定长度好**：它的成本更高、结果更不稳定，是否值得使用需要用评测证明。
- **忽略解析环节**：直接从 PDF 抽取纯文本后按长度切分，表格和多栏排版会被打乱。
- **只看检索、不看生成**：块切得过碎时，检索指标看起来不错，但模型拿到的信息不足以作答。

## 面试视角

- 高频问法：
  - “有哪些切分策略？chunk size 和 overlap 怎么定？”（→ `q.rag.0004`）
  - “含表格、多级标题、代码的 PDF 怎么切？”（→ `q.rag.0005`）
  - “块缺少上下文导致检索错误，怎么解决？”（→ `q.rag.0006`）
- 回答框架：**为什么要切（长度上限、语义稀释、上下文预算） → 策略谱系 → 大小与重叠的双向权衡 → 检索粒度与生成粒度解耦 → 补充上下文的方法 → 用评测确定参数**。

## 动手

仓库内暂无实验。可以参考 RAG_Techniques 中的 `choose_chunk_size`、`semantic_chunking`、`proposition_chunking`、`contextual_chunk_headers` 等 notebook，在同一份文档和同一组问题上比较不同切分方案的 recall@k。

## 参考来源

- [RAG_Techniques · all_rag_techniques](https://github.com/NirDiamant/RAG_Techniques/tree/main/all_rag_techniques) — `src.rag-techniques`（块大小选择、语义切分、命题切分、上下文标题等示例）
- [Introducing Contextual Retrieval](https://www.anthropic.com/research/contextual-retrieval) — `src.anthropic-contextual-retrieval`（为块生成情境说明后再建向量和 BM25 索引）
- [Late Chunking: Contextual Chunk Embeddings Using Long-Context Embedding Models](https://arxiv.org/abs/2409.04701) — `src.paper-late-chunking`
- [Dense X Retrieval: What Retrieval Granularity Should We Use?](https://arxiv.org/abs/2312.06648) — `src.paper-dense-x-retrieval`（以命题作为检索单元）
- [RAPTOR: Recursive Abstractive Processing for Tree-Organized Retrieval](https://arxiv.org/abs/2401.18059) — `src.paper-raptor`（层次化摘要树）
