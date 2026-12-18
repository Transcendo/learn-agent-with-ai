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
status: reviewed
updated: 2026-12-18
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

1. **追问**：对于“输入 64K token、输出仅 50 token”（如长合同分类、摘要提取）的负载，你最关心哪个核心指标？你会优先启用哪些推理引擎优化？
   - **深水区踩分点**：瓶颈几乎 100% 在 **Prefill（算力受限）和 TTFT**，输出极短所以 Decode TPOT 占比很小。优化组合：① **Prefix Caching（前缀缓存）**复用共享系统提示与文档前缀；② **Chunked Prefill** 避免单条超长请求独占 GPU 拖慢队列里其他短请求；③ **FP8 / W8A8 量化**直接加速计算受限的 Prefill 矩阵乘（注意 W4A16 仅权重量化对长 Prefill 加速很有限！）；④ 若混有在线短交互业务，实行 **Prefill/Decode 分离**或物理分池。
   - **伪回答警示**：套模板回答“开启投机解码（Speculative Decoding）和 W4A16 量化加速解码”，完全没看清这是一个 Prefill 主导的负载！
2. **追问**：监控面板显示平均 TPOT 只有 25ms（完全满足 40ms SLO），但大量线上用户仍反馈“字出一半突然卡住好几秒再猛吐出来”。最可能是什么根因？怎么查？
   - **深水区踩分点**：这是典型的 **平均 TPOT 掩盖尾部 ITL（Inter-Token Latency）尖峰**！常见根因有三：① **Prefill-Decode 混部抢占**：大输入 Prefill 请求插入迭代直接停住正在进行的 Decode 批次几百毫秒到数秒；② **KV Cache 满载触发 Preemption（换出/重计算）**：低优请求 KV 被逐出再重算造成长时间停顿；③ **GC / 分词器阻塞 / 网络流式缓冲**。排查看引擎级指标 `ITL P99`、`num_preemptions`、`prefill_stall_time`；解法是开 Chunked Prefill、合理留足 KV 余量或做 PD 分离。
   - **伪回答警示**：只说“用户网络不好”或“把平均 TPOT 压到 15ms 就好了”，完全没区分 `TPOT`（均值）与 `ITL P99`（单步卡顿尖峰），也没想到 Prefill 抢占和 KV 驱逐。
3. **追问**：老板要求把离线批量标注任务塞进在线对话集群的夜间和低谷时段省 GPU 钱，你怎么设计 SLO 与调度机制确保绝不拖垮在线体验？
   - **深水区踩分点**：① **多级优先级队列 + 严格并发/KV 配额上限**：在线请求永远最高优先级调度，限制离线批处理最多只允许占用剩余 KV Cache 的一定比例（如 ≤40%）且单次 Batch Size 受控；② **可抢占 + Chunked Prefill 隔离**：在线请求到达时立即抢占离线任务的排队位并限制离线 Prefill 块大小（防止离线大 Prefill 打出 ITL 尖峰）；③ **动态水位闸门**：当在线池 KV 使用率或 TTFT P95 接近 SLO 红线的 70% 时，网关自动暂停向引擎下发新离线请求（离线可排队、绝不抢在线）。
   - **伪回答警示**：只说“写个定时脚本晚上 12 点再跑离线任务”（白天低谷用不上，且半夜如果在线有突发流量照样互相打架拖垮在线 SLO）。

## 常见错误 / 减分项

- 把 TTFT 和端到端延迟混为一谈
- 用平均延迟代替分位数做结论
- 认为并发越高越好，或者用峰值吞吐做容量规划
