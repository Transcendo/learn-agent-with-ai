---
id: q.basics.0005
title: Transformer 为什么取代 RNN，以及它的代价
topics: [basics.transformer, basics.attention, llm.inference-optimization]
type: concept
difficulty: 3
roles: [role.agent-engineer, role.ai-infra-engineer, role.llm-algo-engineer, role.llm-app-engineer]
interview_weight: medium
time_min: 7
sources:
  - id: src.paper-transformer
  - id: src.paper-gqa
status: reviewed
updated: 2026-11-17
---

## 题目

Transformer 为什么能取代 RNN 成为大模型的主流架构？它又付出了哪些代价？这些代价在你做 LLM 应用时会体现在哪里？

## 考察意图

考察候选人能否从“并行性、依赖路径、可扩展性”的角度解释 Transformer 的优势，同时认清它的代价（平方复杂度、需要显式位置信息、推理串行与 KV Cache），并能把架构特性和应用层的上下文长度、延迟、成本联系起来。

## 参考答案要点

1. **优势一：训练可并行**：RNN 的第 t 步依赖第 t−1 步，只能按时间步串行；Transformer 借助因果掩码，一次前向就能计算所有位置的损失，能充分利用 GPU 的矩阵计算。
2. **优势二：长距离依赖**：任意两个位置通过注意力直接交互，信息路径长度是常数；RNN 需要逐步传递，容易遗忘、梯度衰减。
3. **优势三：可扩展**：结构统一、易于堆叠和加宽，配合并行训练，使“更多数据 + 更大模型”的路线可行。
4. **代价一：平方复杂度**：注意力分数矩阵是 n×n，计算量随序列长度平方增长 → 长上下文更贵、更慢，催生了 FlashAttention、稀疏注意力等优化。
5. **代价二：没有天然的顺序感**：自注意力对位置不敏感，需要额外的位置编码；位置编码方式也影响长度外推能力。
6. **代价三：推理串行与 KV Cache**：生成时仍需逐 token 串行；为避免重复计算要缓存历史 K、V，KV Cache 随序列长度和并发数线性增长并占用大量显存 → GQA/MQA、KV Cache 量化、分页管理等优化。
7. **应用层体现**：按 token 计费且输入越长越贵；首 token 延迟与输入长度相关，总延迟主要受输出长度影响；上下文窗口有上限，需要做上下文管理；部署时并发能力受 KV Cache 显存限制。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 讲清训练并行性的来源（因果掩码 + 矩阵运算）以及 RNN 的串行瓶颈 | 2 |
| 2 | 讲清长距离依赖与可扩展性优势 | 2 |
| 3 | 指出注意力的平方复杂度及其影响 | 2 |
| 4 | 指出推理串行与 KV Cache 的显存代价 | 2 |
| 5 | 把架构代价联系到应用层的成本、延迟、上下文长度或并发 | 2 |

## 追问链

1. 既然训练可以并行，为什么生成时不能一次输出所有 token？
2. KV Cache 里存的是什么？估算一下它的大小和哪些因素有关。
3. GQA 是怎么减小 KV Cache 的？它对效果有什么影响？
4. 有哪些工作试图突破注意力的平方复杂度？它们各自牺牲了什么？

## 常见错误 / 减分项

- 认为 Transformer 推理阶段也是并行生成的
- 只说优势，说不出任何代价
- 混淆计算复杂度与参数量（认为上下文变长参数量也会变多）
- 说不出 KV Cache 的作用，或认为它缓存的是 Q
