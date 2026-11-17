---
id: q.basics.0004
title: Transformer 结构与 Decoder-only Block 的组成
topics: [basics.transformer, basics.attention]
type: concept
difficulty: 2
roles: [role.agent-engineer, role.ai-infra-engineer, role.llm-algo-engineer, role.llm-app-engineer]
interview_weight: high
time_min: 6
sources:
  - id: src.paper-transformer
  - id: src.nanogpt
status: draft
updated: 2026-11-17
---

## 题目

请讲一下 Transformer 的整体结构。以现在主流的 Decoder-only 大模型为例，一个 token 从输入到模型输出下一个 token 的概率，中间经过了哪些计算？

## 考察意图

考察候选人对 Transformer 的基本结构是否有清晰、准确的认识：能否按数据流讲清嵌入、位置信息、注意力、FFN、残差与归一化、输出层，并理解因果掩码的作用和三种结构的区别。应用岗位不要求推导，但要求概念准确。

## 参考答案要点

1. **输入**：token ID 查嵌入矩阵得到向量，并注入位置信息（绝对位置编码，或在注意力中使用 RoPE 等相对位置方法）。
2. **Block 结构**：N 层相同的 Block 堆叠，每层两个子层：
   - 掩码多头自注意力：`softmax(QKᵀ/√d_k + M)V`；Q、K、V 由输入线性投影得到；多头在不同子空间并行计算后拼接并投影。
   - FFN：对每个位置独立做“升维 → 非线性 → 降维”，大部分参数在这里。
   - 每个子层都有残差连接和归一化；现代模型多为 Pre-Norm（常用 RMSNorm）。
3. **因果掩码**：让每个位置只能看到自己和之前的位置，保证训练目标“预测下一个 token”不泄露答案，同时让训练时所有位置可以并行计算。
4. **输出**：最后一层的向量经归一化后投影到词表大小得到 logits，softmax 后得到下一个 token 的概率分布，再由解码策略选出 token。
5. **三种结构**：Encoder-only（双向，适合理解类任务和句向量）、Encoder-Decoder（交叉注意力，适合翻译、摘要）、Decoder-only（因果注意力，统一用于生成，是主流 LLM 结构）。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 按数据流完整描述：嵌入 + 位置 → N 个 Block → 输出 logits → 概率 | 2 |
| 2 | 正确写出或描述缩放点积注意力，并解释 Q/K/V 与多头 | 3 |
| 3 | 说明因果掩码的作用 | 2 |
| 4 | 提到 FFN、残差连接和归一化及其作用 | 2 |
| 5 | 区分 Encoder-only、Encoder-Decoder、Decoder-only | 1 |

## 追问链

1. 注意力分数为什么要除以 √d_k？不除会怎样？
2. 为什么需要位置编码？如果去掉位置信息，模型会出现什么问题？
3. 多头注意力相比单头有什么好处？头数越多越好吗？
4. Pre-Norm 和 Post-Norm 有什么区别？为什么现在的大模型多用 Pre-Norm？

## 常见错误 / 减分项

- 说不清因果掩码，或认为 Decoder-only 模型训练时也只能逐个位置串行计算
- 把 Q、K、V 说成三份不同的输入数据，而不是同一输入的三种投影
- 遗漏 FFN，或认为参数主要集中在注意力层
- 把 √d_k 的作用说成“归一化成概率”
