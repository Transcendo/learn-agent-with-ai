---
id: q.llm.0050
title: prefill 与 decode 的瓶颈及优化归类
topics: [llm.inference-optimization, basics.attention]
type: concept
difficulty: 3
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: high
time_min: 8
sources:
  - id: src.lilianweng-inference-optimization
  - id: src.paper-orca
  - id: src.paper-pagedattention
  - id: src.paper-sglang
status: draft
updated: 2026-11-18
---

## 题目

LLM 推理通常分为 prefill 和 decode 两个阶段。请说说这两个阶段分别在做什么、瓶颈有什么不同，然后挑几种你熟悉的推理优化手段，说明它们各自作用在哪个阶段、优化的是吞吐、延迟还是显存。

## 考察意图

考察候选人是否理解自回归推理的两阶段结构和“算力受限 vs 带宽受限”的区别，能否把零散的优化手段放到统一框架里，而不是只会背名词。

## 参考答案要点

1. **prefill**：并行处理整段输入，计算所有输入 token 的 K、V 写入 KV Cache 并产出第一个 token；矩阵乘规模大，通常受算力限制，决定 TTFT，耗时随输入长度增长（注意力部分随长度平方增长）。
2. **decode**：每步每个序列只处理 1 个新 token，但要读取全部权重和历史 KV；算术强度低，通常受显存带宽限制，决定 TPOT。
3. **批处理的作用**：decode 时把多个请求放进一个 batch，权重读一次服务多个 token，提升吞吐；代价是单请求 TPOT 上升、KV 显存占用增加。
4. **KV Cache**：避免 decode 时重复计算历史 K、V；大小 ≈ 2 × 层数 × KV 头数 × 头维度 × 序列长度 × 并发 × 字节数，常常决定并发上限。
5. **手段归类**（说对几个即可）：连续批处理 → 吞吐；PagedAttention → 显存利用率与并发；前缀缓存 → 跳过共享前缀的 prefill，降 TTFT；分块预填充 → 平滑 decode 尾延迟；投机解码 → 低并发时降 TPOT；GQA / KV 量化 → KV 显存；FlashAttention → prefill / 训练的显存读写与峰值显存；权重量化 → decode 少读字节。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 准确描述两个阶段在做什么，以及分别对应 TTFT 和 TPOT | 2 |
| 2 | 说清 prefill 算力受限、decode 带宽受限，并能用“读一次权重服务多少 token”解释 | 3 |
| 3 | 说清 KV Cache 的作用、大小构成及其对并发的影响 | 2 |
| 4 | 至少三种优化手段，正确归到阶段和目标（吞吐 / 延迟 / 显存） | 3 |

## 追问链

1. 为什么增大 batch 能提高吞吐，却会让单个请求的 TPOT 变差？吞吐会无限增长吗？
2. KV Cache 能减少 prefill 的计算吗？什么技术能减少 prefill 的计算？
3. 如果一个超长输入进来，同批正在 decode 的请求会发生什么？怎么缓解？

## 常见错误 / 减分项

- 认为 KV Cache 加速的是 prefill
- 说不出 decode 为什么是带宽受限，只说“因为是串行的”
- 把 FlashAttention 说成降低了注意力的计算复杂度
- 只罗列名词，不说明每个手段优化的目标和代价
