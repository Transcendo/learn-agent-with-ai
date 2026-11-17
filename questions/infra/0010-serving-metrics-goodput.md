---
id: q.infra.0010
title: 推理服务指标与吞吐-延迟权衡
topics: [infra.serving, llm.inference-optimization]
type: concept
difficulty: 3
roles: [role.ai-infra-engineer]
interview_weight: high
time_min: 8
sources:
  - id: src.paper-distserve
  - id: src.paper-orca
  - id: src.paper-pagedattention
status: draft
updated: 2026-11-18
---

## 题目

评估一个 LLM 推理服务时，常说 TTFT、TPOT（或 ITL）、吞吐和 goodput。请分别解释它们，说明为什么提高并发通常会让吞吐上升、TPOT 变差，以及为什么容量规划更应该看 goodput 而不是峰值吞吐。

## 考察意图

考察候选人是否掌握推理服务的核心指标定义，理解吞吐-延迟权衡背后的机制，以及能否用 SLO 思维定义“可用容量”。

## 参考答案要点

1. **TTFT**：请求到达到第一个输出 token，包含排队和 prefill；随输入长度和排队情况变化。
2. **TPOT / ITL**：TPOT 是单请求首 token 之后平均每个 token 的耗时；ITL 是相邻 token 的间隔，看分布和尾部。端到端延迟 ≈ TTFT + TPOT × (输出 token 数 − 1)。
3. **吞吐**：每秒输出 token 数或请求数，决定单位成本。
4. **权衡机制**：decode 受带宽限制，batch 变大时权重读一次服务更多 token，吞吐上升；但每步要处理的 token 和 KV 更多，单步耗时变长，TPOT 上升；到饱和点后吞吐不再增长，排队导致 TTFT 急剧恶化。KV 显存耗尽还会引发抢占。
5. **goodput**：单位时间内满足 SLO（如 TTFT 和 TPOT 的 p95 都达标）的请求数。峰值吞吐往往出现在延迟已不可接受的负载下，所以容量应定义为“满足 SLO 时的最大负载”。
6. **测量要点**：看分位数而非平均；用真实的输入 / 输出长度分布压测；交互与离线负载分开设 SLO。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 四个指标定义准确，能区分 TPOT 与 ITL | 3 |
| 2 | 用 decode 带宽受限和 batch 机制解释吞吐-延迟权衡，提到饱和与排队 | 3 |
| 3 | 说清 goodput 的含义及为何用于容量规划 | 2 |
| 4 | 提到分位数、真实负载分布或按场景设 SLO | 2 |

## 追问链

1. 输入特别长、输出特别短的负载，你最关心哪个指标？用什么手段优化？
2. 平均 TPOT 达标但用户仍抱怨卡顿，可能是什么原因？
3. 离线批处理任务和在线对话共用一套集群，SLO 和调度应该怎么设计？

## 常见错误 / 减分项

- 把 TTFT 和端到端延迟混为一谈
- 用平均延迟代替分位数做结论
- 认为并发越高越好，或者用峰值吞吐做容量规划
