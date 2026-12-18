---
id: llm.long-context
title: 长上下文
level: L3
prerequisites: [basics.transformer]
tags: [long-context, rope-scaling, position-interpolation, yarn, alibi, kv-cache, lost-in-the-middle, needle-in-a-haystack, ruler]
interview_weight: medium
sources:
  - id: src.paper-rope
  - id: src.paper-alibi
  - id: src.paper-position-interpolation
  - id: src.paper-yarn
  - id: src.paper-streamingllm
  - id: src.paper-flashattention
  - id: src.paper-gqa
  - id: src.paper-lost-in-the-middle
  - id: src.needle-in-a-haystack
  - id: src.paper-ruler
  - id: src.paper-longbench
  - id: src.paper-retrieval-meets-long-context
  - id: src.chroma-context-rot
related_questions: [q.llm.0030, q.llm.0031, q.llm.0032]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

长上下文（long context）指让模型在一次请求中处理远超预训练长度的输入。它涉及三类问题：**位置编码能否外推**（RoPE 缩放等方法）、**计算与显存能否承受**（注意力平方复杂度、KV Cache 线性增长），以及**模型能否真正用好**（“中间丢失”、有效长度远小于标称长度）。工程上它常与 RAG 互补，而不是互相替代。

## 为什么需要它

整本合同、长代码库、多轮 Agent 轨迹、长视频转写等任务天然需要很长的输入。但模型通常先在较短序列上预训练（长序列训练太贵），直接喂更长的输入时，会遇到训练中没见过的位置，效果可能迅速崩溃。另一方面，即便“窗口放得下”，模型对长输入中信息的利用也并不均匀。

## 核心原理

### 1. 代价从哪里来

| 阶段 | 主要开销 | 随长度 n 的增长 |
|---|---|---|
| 预填充（prefill） | 注意力分数矩阵 n×n | 计算 O(n²)；FlashAttention 让显存降到 O(n)，但计算仍是平方级 |
| 解码（decode） | 每生成一个 token 都要读取全部历史 K、V | 每步 O(n)，受显存带宽限制 |
| KV Cache 显存 | `2 × 层数 × KV 头数 × 头维度 × n × batch × 每元素字节数` | 线性增长，常常是限制并发的瓶颈 |

所以长上下文带来的是：首 token 延迟变长、单请求显存变大、可并发的请求变少。GQA/MQA、KV Cache 量化、分页管理、前缀缓存等优化见 `llm.inference-optimization`。

### 2. 位置编码与长度外推

RoPE 把 Q、K 的每两个维度看作一对，按位置 m 旋转角度 `m·θ_i`，其中 `θ_i = base^(−2i/d)`。低维度对应高频（转得快，捕捉局部顺序），高维度对应低频（转得慢，区分远距离）。超过训练长度时，低频维度会出现训练中没见过的旋转角度，这就是外推失败的根源。

```mermaid
flowchart TB
  P["训练长度 L，想扩展到 L' = s·L"] --> PI["位置插值 PI<br/>位置 m → m/s，所有频率同等压缩"]
  P --> NTK["NTK-aware<br/>增大 base，高频几乎不变、低频被插值"]
  P --> YARN["YaRN<br/>按频率分段处理 + 注意力温度调整"]
  PI --> FT["通常需要在长数据上做少量继续训练"]
  NTK --> FT
  YARN --> FT
```

- **位置插值（Position Interpolation，PI）**：把位置下标按比例压缩回训练范围，避免出现没见过的角度；代价是相邻位置的区分度变小，需要少量微调恢复。
- **NTK-aware 缩放**：源自社区的方法，通过调整 base 让插值主要作用于低频维度，保留高频维度的局部分辨率。
- **YaRN**：对不同频率的维度区别对待（高频不插值、低频完全插值、中间平滑过渡），并对注意力 logits 做温度缩放；论文报告其所需的继续训练数据和步数比此前方法更少。
- **ALiBi**：不用位置嵌入，而是在注意力分数上加一个与距离成正比的线性惩罚（每个头斜率不同），论文展示了“短训练、长测试”的外推能力。
- **实践中的常见路线**：在预训练后期或专门的长上下文阶段，增大 RoPE base 并在逐步加长的序列上继续训练，再配合长上下文的 SFT 数据。具体配方以各模型技术报告为准。

### 3. 能放进去 ≠ 能用好

- **中间丢失（Lost in the Middle）**：在多文档问答和键值检索实验中，相关信息位于输入开头或结尾时效果最好，位于中间时明显下降，呈 U 形。
- **注意力汇聚（attention sink）**：StreamingLLM 观察到模型会把大量注意力分给最开头的几个 token；保留这些 token 再加滑动窗口，就能稳定地进行流式生成。注意这只解决“不崩溃”，被移出窗口的内容模型仍然看不到。
- **上下文腐化（context rot）**：Chroma 的报告显示，即便是简单任务，随着输入变长，多个模型的表现也会下降，且与干扰信息、问题与答案的语义相似度等因素有关。

## 关键细节与变体

- **大海捞针（Needle in a Haystack，NIAH）**：在长文本不同深度插入一句事实，问模型能否找回。它容易实现、可视化直观，但只测单点、常可通过字面匹配完成，**通过 NIAH 不代表能做长文推理**。
- **RULER**：在 NIAH 之外加入多针检索、多跳追踪、聚合统计、问答等合成任务，发现很多模型虽然 NIAH 接近满分，但随长度增加在这些任务上明显下降，“有效上下文长度”远小于标称值。
- **LongBench** 等基准使用真实任务（单/多文档问答、摘要、代码等）评测长上下文理解。
- **训练侧**：长序列训练需要序列并行 / 上下文并行等技术切分注意力计算，以及按长度分桶、打包时的掩码处理。
- **结构侧替代方案**：稀疏/滑动窗口注意力、线性注意力和状态空间模型等，以部分能力换取次平方复杂度，属于活跃研究方向。

## 工程实践与权衡

**长上下文 vs RAG**：

| 维度 | 直接塞进长上下文 | RAG（见 `rag.overview`） |
|---|---|---|
| 实现 | 简单，不需要检索系统 | 需要切块、索引、检索、重排 |
| 成本/延迟 | 每次请求都为全部 token 付费；可借助前缀缓存缓解 | 只处理检索出的片段，便宜 |
| 质量风险 | 中间丢失、干扰信息、有效长度不足 | 检索漏召回 |
| 适用 | 文档总量有限、需要全局理解（整份合同比对、整段代码重构） | 知识库很大或频繁更新、需要引用溯源 |

Xu 等人在其实验中发现，4K 窗口的模型加上简单检索，就能在多项长上下文任务上达到与经位置插值扩展到 16K 的模型相近的效果；而且无论窗口多长，加检索都能带来提升。实际系统常常是组合：先检索/过滤，再把较多的相关材料放进较长的上下文。

**落地建议**：

- **把关键信息放在开头或结尾**，问题放在长材料之后（或首尾都放），并为材料加结构化标记。
- **用自己的任务测有效长度**：在业务数据上按长度分桶评测，而不是相信标称窗口或 NIAH 截图。
- **估算成本**：按 KV Cache 公式算出单请求显存和最大并发，再决定窗口上限。
- **利用前缀缓存**：固定的长前缀（系统提示、文档）放在最前面，提高缓存命中率。

## 常见误区

- **“窗口 128K，所以 128K 内都同样可靠”**：标称长度通常大于有效长度，位置和干扰都会影响效果。
- **“NIAH 全绿就说明长上下文没问题”**：NIAH 只是最低门槛。
- **“FlashAttention 把注意力变成线性复杂度了”**：它减少了显存读写和中间矩阵显存，计算量仍是 O(n²)。
- **“有了长上下文就不需要 RAG”**：成本、延迟、更新频率和溯源需求都可能让 RAG 更合适。
- **“改个 RoPE base 就能无损扩展”**：多数方法仍需要在长数据上继续训练，且要回归评测短文本能力。

## 面试视角

- 高频问法：“模型训练时 4K，怎么扩展到 32K 甚至更长？PI、NTK、YaRN 有什么区别？”（→ `q.llm.0030`）
- 场景题：“一个 500 页的文档问答需求，长上下文和 RAG 怎么选？怎么证明模型真的用好了长上下文？”（→ `q.llm.0031`）
- 场景题：“把服务的上下文上限从 8K 提到 128K，显存、延迟、并发会发生什么变化？”（→ `q.llm.0032`）
- 回答框架：**三类问题（外推、成本、利用率）→ RoPE 频率视角讲扩展方法 → 成本公式 → 评测（NIAH 的局限、RULER、业务分桶）→ 与 RAG 的组合**。

## 动手

暂无实验。可以用开源的 NIAH 测试脚本在一个小模型上跑出“深度 × 长度”热力图，再自己构造一个多针或聚合类任务，对比两者的差异。

## 参考来源

- [RoFormer](https://arxiv.org/abs/2104.09864) — `src.paper-rope`（RoPE 的频率构造）
- [Train Short, Test Long (ALiBi)](https://arxiv.org/abs/2108.12409) — `src.paper-alibi`
- [Extending Context Window via Positional Interpolation](https://arxiv.org/abs/2306.15595) — `src.paper-position-interpolation`
- [YaRN](https://arxiv.org/abs/2309.00071) — `src.paper-yarn`（也回顾了 NTK-aware 等方法）
- [Efficient Streaming Language Models with Attention Sinks](https://arxiv.org/abs/2309.17453) — `src.paper-streamingllm`
- [FlashAttention](https://arxiv.org/abs/2205.14135) — `src.paper-flashattention`
- [GQA](https://arxiv.org/abs/2305.13245) — `src.paper-gqa`（减少 KV 头以压缩 KV Cache）
- [Lost in the Middle](https://arxiv.org/abs/2307.03172) — `src.paper-lost-in-the-middle`
- [LLMTest_NeedleInAHaystack](https://github.com/gkamradt/LLMTest_NeedleInAHaystack) — `src.needle-in-a-haystack`
- [RULER](https://arxiv.org/abs/2404.06654) — `src.paper-ruler`（有效上下文长度）
- [LongBench](https://arxiv.org/abs/2308.14508) — `src.paper-longbench`
- [Retrieval meets Long Context Large Language Models](https://arxiv.org/abs/2310.03025) — `src.paper-retrieval-meets-long-context`
- [Context Rot](https://www.trychroma.com/research/context-rot) — `src.chroma-context-rot`
