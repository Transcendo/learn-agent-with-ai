---
id: q.llm.0032
title: 上下文上限从 8K 提到 128K 的服务代价
topics: [llm.long-context, llm.inference-optimization]
type: scenario
difficulty: 3
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: medium
time_min: 10
sources:
  - id: src.paper-flashattention
  - id: src.paper-gqa
  - id: src.paper-pagedattention
status: reviewed
updated: 2026-11-18
---

## 题目

线上服务的最大上下文要从 8K 提到 128K（模型本身已支持）。请分析显存、首 token 延迟、解码速度和并发能力会发生什么变化，KV Cache 怎么估算，有哪些手段缓解。

## 考察意图

考察候选人能否把长上下文的计算和存储复杂度落到具体的服务指标上，会估算 KV Cache，并知道常见的工程优化手段。

## 参考答案要点

1. **KV Cache 估算**：`2 × 层数 × KV 头数 × 头维度 × 序列长度 × batch × 每元素字节数`，与序列长度线性相关；长度提升 16 倍，单请求 KV Cache 也约提升 16 倍，往往远超模型权重之外的剩余显存。
2. **首 token 延迟（prefill）**：注意力计算随长度平方增长，线性层随长度线性增长；长输入时 prefill 时间显著变长。FlashAttention 减少显存读写和中间矩阵显存，但计算量仍是平方级。
3. **解码速度**：每生成一个 token 都要读取全部历史 KV，受显存带宽限制，序列越长单步越慢。
4. **并发**：可同时服务的请求数受 KV Cache 显存限制，显著下降；长短请求混合时，长请求可能阻塞短请求，影响尾延迟。
5. **缓解手段**：GQA/MQA 等减少 KV 头的模型；KV Cache 量化；分页式 KV 管理（PagedAttention）减少碎片；前缀缓存复用公共前缀；分块预填充（chunked prefill）与解码混合调度；长短请求分池或设置配额；必要时张量并行/上下文并行扩展显存；业务侧限制默认长度或先检索再放入上下文。
6. **上线策略**：压测不同长度分布下的吞吐与 P95 延迟，按成本设定计费或配额。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 写出 KV Cache 估算公式并说明线性增长 | 3 |
| 2 | 区分 prefill（平方级计算）与 decode（带宽受限）的影响 | 3 |
| 3 | 说清对并发和尾延迟的影响 | 1 |
| 4 | 给出至少三种有效缓解手段 | 3 |

## 追问链

1. 用一个 32 层、8 个 KV 头、头维度 128、FP16 的模型，估算单个 128K 请求的 KV Cache 大小。
2. 分块预填充为什么能改善混合负载下的延迟？
3. KV Cache 量化会对长上下文的质量带来什么风险？怎么评估？

## 常见错误 / 减分项

- 认为 FlashAttention 让注意力变成线性复杂度
- 只考虑模型权重显存，忽略 KV Cache
- 混淆 prefill 与 decode 的瓶颈
