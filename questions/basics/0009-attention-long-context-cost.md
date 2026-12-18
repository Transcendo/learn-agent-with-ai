---
id: q.basics.0009
title: 注意力的长序列开销与常见优化
topics: [basics.attention, llm.inference-optimization]
type: scenario
difficulty: 3
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: medium
time_min: 8
sources:
  - id: src.paper-mqa
  - id: src.paper-flashattention
  - id: src.paper-pagedattention
status: reviewed
updated: 2026-11-18
---

## 题目

你的服务把上下文长度从 8K 提升到 128K 之后，显存很快打满，首 token 延迟也明显变长。请从注意力机制的角度分析原因，并说出几类常见的优化思路，各自优化的是什么。

## 考察意图

考察候选人能否把注意力的计算结构（O(n²) 分数矩阵、KV Cache）和工程上的显存与延迟问题联系起来，并区分不同优化手段的作用对象。

## 参考答案要点

1. **预填充（prefill）阶段**：要对整段输入计算注意力，分数矩阵规模随长度平方增长，计算量大，导致首 token 延迟变长。
2. **解码阶段**：每生成一个 token 都要读取全部历史的 K、V。KV Cache 的大小约为 `2（K 和 V）× 层数 × KV 头数 × 头维度 × 序列长度 × 并发数 × 每元素字节数`，长上下文、高并发下它往往是权重之外最大的显存占用。
3. **减少 KV 的头数**：多查询注意力（MQA）和分组查询注意力（GQA）让多个 Query 头共享 K、V，直接缩小 KV Cache。
4. **IO 感知的注意力实现**：FlashAttention 通过分块计算，避免在显存中落地完整的 n × n 矩阵。它减少的是显存读写和峰值显存，数学结果不变，并不改变 O(n²) 的计算量。
5. **KV Cache 的显存管理**：PagedAttention 等方法按页管理 KV Cache，减少碎片，提高并发。
6. **应用层手段**：控制上下文长度（检索代替全塞、摘要压缩）、提示词缓存复用公共前缀。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 区分预填充和解码两个阶段的瓶颈 | 2 |
| 2 | 说清 KV Cache 的构成（K、V × 层数 × KV 头数 × 头维度 × 长度 × 并发），随长度线性增长，是长上下文显存的主要来源 | 3 |
| 3 | 至少说对两类优化，并说明各自优化的对象（KV 大小 / 显存读写 / 显存管理） | 3 |
| 4 | 提到应用层减少上下文的手段，或指出 FlashAttention 不改变计算复杂度 | 2 |

## 追问链

1. GQA 和 MQA 的区别是什么？对模型质量可能有什么影响？
2. 为什么说解码阶段往往是“访存受限”而不是“计算受限”？
3. 如果不能换模型，只能改应用，你会先做哪件事？

## 常见错误 / 减分项

- 认为 FlashAttention 把注意力复杂度降成了线性
- 只说“加显存 / 加机器”，讲不出 KV Cache 的构成
- 混淆训练时的激活显存与推理时的 KV Cache
