---
id: q.basics.0008
title: 缩放点积注意力的计算过程与缩放因子
topics: [basics.attention, basics.transformer]
type: concept
difficulty: 2
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: high
time_min: 5
sources:
  - id: src.paper-transformer
status: draft
updated: 2026-11-18
---

## 题目

请写出缩放点积注意力（scaled dot-product attention）的计算公式，解释 Q、K、V 各自的含义，并说明为什么要除以 √d_k。

## 考察意图

考察候选人能否从公式层面讲清注意力的计算，而不是只会说“注意力就是加权求和”；同时考察对数值稳定性的理解。

## 参考答案要点

1. **公式**：Attention(Q, K, V) = softmax(QKᵀ / √d_k) · V；对因果语言模型，还要在 softmax 之前加上掩码，把未来位置的分数设为负无穷。
2. **Q / K / V**：三者都是输入向量经过不同线性投影得到的。Query 表示“我在找什么”，Key 表示“我能被怎样匹配”，Value 表示“被选中后提供的内容”。QKᵀ 得到每个位置对其他位置的相关度分数。
3. **softmax 加权**：对每一行分数做 softmax 得到权重（和为 1），再对 V 加权求和，得到融合了上下文的新表示。
4. **为什么缩放**：假设 q、k 各分量独立、均值 0、方差 1，点积的方差约为 d_k。维度越大，分数的绝对值越大，softmax 会接近 one-hot，梯度变得很小，训练不稳定。除以 √d_k 把方差拉回到约 1。
5. **复杂度**：序列长度为 n 时，分数矩阵是 n × n，计算量是 O(n²·d)；朴素实现还要在显存中存下 n × n 矩阵（FlashAttention 等实现可以避免）。这是长上下文代价高的根源之一。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 公式正确，包括 softmax 的位置和对 V 的加权 | 3 |
| 2 | 说清 Q、K、V 来自线性投影及各自作用 | 2 |
| 3 | 从方差角度解释 √d_k 缩放，并说出 softmax 饱和导致梯度变小 | 3 |
| 4 | 提到因果掩码，或 O(n²) 复杂度及其影响 | 2 |

## 追问链

1. 为什么不直接除以 d_k，而是除以 √d_k？
2. 因果掩码具体怎么实现？为什么用负无穷而不是 0？
3. 推理时 KV Cache 缓存的是哪部分？为什么 Q 不需要缓存？

## 常见错误 / 减分项

- 把缩放的原因说成“防止数值溢出”，讲不出 softmax 饱和与梯度的关系
- 认为 Q、K、V 是三份不同的输入，而不是同一输入的不同投影（自注意力场景）
- 把 softmax 放在乘 V 之后
