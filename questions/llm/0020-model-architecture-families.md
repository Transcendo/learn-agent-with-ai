---
id: q.llm.0020
title: 三种 Transformer 结构的区别与 Decoder-only 的流行
topics: [llm.architecture, basics.transformer]
type: concept
difficulty: 2
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: high
time_min: 6
sources:
  - id: src.paper-bert
  - id: src.paper-t5
  - id: src.paper-transformer
status: reviewed
updated: 2026-12-18
---

## 题目

Encoder-only、Encoder-Decoder、Decoder-only 三种 Transformer 结构有什么区别？各自适合什么任务？为什么现在的大语言模型几乎都是 Decoder-only？

## 考察意图

考察候选人能否从注意力掩码、训练目标、推理方式三个层面区分三种结构，并对“Decoder-only 成为主流”给出有依据、不绝对化的解释。

## 参考答案要点

1. **Encoder-only**（如 BERT）：双向注意力，掩码语言模型目标；每个位置看到全文，适合分类、抽取、句向量、重排序；不适合自回归生成。
2. **Encoder-Decoder**（原始 Transformer、T5）：编码器双向读输入，解码器因果自注意力 + 交叉注意力读取编码结果；适合输入输出分明的序列到序列任务（翻译、摘要）。
3. **Decoder-only**（GPT 系列等）：只有因果自注意力，统一用下一个 token 预测训练；所有任务都可以表达为“给前缀、续写后文”。
4. **Decoder-only 流行的常见解释**：目标函数统一，任何文本都能直接用于训练；结构只有一种 Block，便于扩展和工程优化；推理时 KV Cache 复用简单，多轮对话可以直接接着生成；通过提示就能完成理解和生成两类任务。T5 等工作的对比实验也表明结构优劣与目标、算力口径有关，并没有绝对结论。
5. **现实选型**：生成类任务用 Decoder-only；向量化、分类、重排序常用 Encoder 类小模型，成本和延迟更低。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 从注意力掩码（双向/因果/交叉注意力）区分三种结构 | 3 |
| 2 | 说清各自的训练目标与典型任务 | 3 |
| 3 | 给出 Decoder-only 流行的至少两条合理理由 | 3 |
| 4 | 提到 Encoder 类模型在检索、分类等场景仍有价值，或说明结论非绝对 | 1 |

## 追问链

1. **追问**：前缀语言模型（Prefix LM）的注意力掩码长什么样？它与 Encoder-Decoder、纯 Decoder-only 在参数结构和多轮 KV Cache 复用上有什么本质差别？
   - **深水区踩分点**：Prefix LM 只有单一 Decoder-like 堆叠（无独立交叉注意力层，输入输出共享全部参数），但注意力掩码呈分块形态——**前缀（输入）区域是全连接双向注意力**，让输入内部充分双向交互；**目标（生成）区域是因果下三角注意力**，只能看到完整前缀和此前已生成的目标 token。它可视为“参数共享版的 Encoder-Decoder”；但相比纯因果 Decoder-only，Prefix LM 必须预先划定前缀边界，在多轮对话持续追加新用户输入时，若对新轮输入启用双向注意力会破坏之前已算好的前缀 KV，使多轮 KV Cache 增量复用复杂度远高于纯 Decoder-only。
   - **伪回答警示**：把 Prefix LM 错当成“在普通 Decoder-only 开头加一段 System Prompt”或与 PEFT 里的 Prefix-Tuning 混淆，说不出“前缀双向 + 后缀因果”的混合掩码结构。
2. **追问**：为什么 Encoder-only 模型（如 BERT）不适合做自回归文本生成？如果强行每步在末尾拼 `[MASK]` 逐词预测，会在训练分布和推理复杂度上遇到什么具体问题？
   - **深水区踩分点**：存在两层硬伤：① **推理无法复用 KV Cache，复杂度爆炸**：双向注意力意味着每在末尾追加一个新 token 或 `[MASK]`，前面所有历史位置的注意力上下文全部变化，历史隐状态和 K/V 彻底失效，每步生成都必须对全序列重跑 `O(L²)` 前向，生成 `N` 个 token 的总计算量恶化到 `O(N³)` 级别；② **训练与推理分布严重失配**：MLM 预训练学的是在双侧上下文中填充约 15% 局部随机掩码，从未训练过“右侧全空、连续在末尾自回归续写”及自然停止，强行生成会出现严重连贯性崩溃（基于双向主干的生成通常需改用离散扩散等非自回归迭代去噪框架，而非传统自回归）。
   - **伪回答警示**：只泛泛说“BERT 没有 Decoder 所以不能生成”，讲不出双向注意力彻底破坏 KV Cache 复用机制以及 MLM 目标与单向续写之间的分布失配。
3. **追问**：既然 Decoder-only 大模型这么强，为什么 RAG 系统里的向量模型（Embedding）和重排序模型（Reranker）仍然多用 Encoder-only 结构？如果改用 Decoder-only 做向量模型，需要做哪些关键改造？
   - **深水区踩分点**：Encoder-only 的核心优势在于① **原生双向注意力**，每个 token 表示融合完整上下文，池化句向量语义对称完整，且 Cross-Encoder 重排器可对 `[query, doc]` 做全层双向词级细粒度交叉交互；② **极高性价比与低延迟**，百兆级参数即可毫秒级高吞吐前向，远低于十亿级以上生成模型。若用 Decoder-only 改造 Embedding 模型，受限于因果掩码（前序 token 看不到后文）及预训练表征的各向异性，通常需：① 取末尾 EOS token 隐状态，或**移除因果掩码改为双向注意力**再池化；② 用大规模对比学习（InfoNCE + 困难负样本）重塑向量空间；其收益是借助大基座获得更强长文本与多语言泛化，但部署显存和推理延迟成本显著高于小 Encoder。
   - **伪回答警示**：只说“Encoder 小、便宜”，讲不出双向注意力对句向量对称表示和 `[query, doc]` 交叉交互的价值，或误以为直接对聊天 LLM 的隐藏层做平均池化就能当好用的 Embedding。

## 常见错误 / 减分项

- 把 BERT 的掩码语言模型和 GPT 的因果掩码混为一谈
- 断言“Decoder-only 在所有任务上都优于 Encoder-Decoder”
- 说 Encoder-Decoder 没有交叉注意力，或说不清交叉注意力的 Q、K、V 来自哪里
