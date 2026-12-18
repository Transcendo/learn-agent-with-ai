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
status: reviewed
updated: 2026-12-18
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

1. **追问**：从硬件 Roofline 模型（算术强度）角度解释：为什么增大 decode 的 batch size 能提高总吞吐，却会让单个请求的 TPOT 变差？吞吐会无限增长吗，最终会撞上哪两堵墙？
   - **深水区踩分点**：decode 阶段的线性层每步要从 HBM 读一次完整模型权重，服务 `B` 个 token 时算术强度近似随 `B` 线性上升。在到达 GPU 算力-带宽拐点（ridge point）前，增大 `B` 把一次权重访存摊薄给更多请求，系统吞吐近线性增长；但每请求各自的 **KV Cache 无法跨请求共享**，单步 KV 总读取字节随 `B` 线性增加，且进入 compute-bound 后计算时间也随 `B` 增长，因此单步迭代耗时（即单请求 TPOT）必然上升。吞吐上限卡在两堵硬墙：① **显存容量墙**：并发 KV Cache 总量先撑爆 HBM 引发排队或抢占换出；② **算力拐点墙**：`B` 足够大后矩阵乘彻底转为 compute-bound，触及 GPU 有效 TFLOPS 上限，此后继续加 batch 吞吐不再涨、TPOT 却线性恶化。
   - **伪回答警示**：只模糊说“batch 大了请求多所以变慢”，讲不清“权重跨请求摊薄 vs 历史 KV 逐请求独立读取”的访存差异，也说不出 Roofline 算力拐点与 HBM 显存容量两道上限。
2. **追问**：KV Cache 能减少单次请求的 prefill 计算量吗？在长输入场景下，真正能跳过或加速 prefill 的技术有哪些，它们各自优化的是算力还是访存？
   - **深水区踩分点**：标准 KV Cache **不能**减少当前请求的 prefill 计算——prefill 本身正是**生成并写入** KV Cache 的阶段，KV Cache 省掉的是后续 decode 阶段对历史 token 的重复投影计算。真正针对 prefill 的手段分三类：① **直接跳过冗余计算**：**前缀缓存（Prefix Caching / RadixAttention）**复用其他请求或历史轮次已算好的共享前缀 KV，直接砍掉对应 token 的 prefill 算力；② **优化 HBM 访存而非降 FLOPs**：**FlashAttention** 借片上 SRAM 分块与在线 softmax 避免在 HBM 落地 `O(L²)` 中间注意力矩阵，大幅压低峰值显存和读写时间（理论计算量并未变线性）；③ **硬件低精度算力或结构级稀疏**：FP8/INT8 Tensor Core 加速矩阵乘，或滑动窗口/稀疏注意力改变模型复杂度。
   - **伪回答警示**：误以为“KV Cache 缓存了输入计算所以加速 prefill”，或者把 FlashAttention 错说成“把 prefill 注意力从 `O(L²)` 降成了 `O(L)` 复杂度”。
3. **追问**：在连续批处理（Continuous Batching）引擎中，如果一个超长输入请求突然进来做 prefill，同卡上正在稳步输出的 decode 请求会发生什么？工程上有哪些分层缓解方案，各自付出什么代价？
   - **深水区踩分点**：普通迭代级调度若把整段超长 prefill 塞进同一个迭代步执行，该步耗时可达数百毫秒至数秒；同批正在 decode 的所有请求会被完全阻塞等待这一步结束，表现为严重的 **ITL（Inter-Token Latency）尖刺（generation stall）**，前端流式输出明显卡顿。三层缓解方案及权衡：① **分块预填充（Chunked Prefill，如 Sarathi-Serve）**：设定单步 token 预算，将长 prefill 切成小块与 decode 请求混跑，削平 decode 尾延迟并顺手填满 decode 步的空闲算力；代价是该长请求自身 TTFT 略增、且分块带来少量额外 KV 重复读取；② **长短请求分池路由**：把超长输入隔离到专用副本池，代价是集群碎片化与资源利用率下降；③ **Prefill / Decode 分离部署（PD Disaggregation）**：P/D 节点完全隔离且可异构配卡、独立扩缩容，代价是需高带宽低延迟网络（RDMA/NVLink）跨节点迁移 KV Cache，运维与通信门槛高。
   - **伪回答警示**：认为“只要开了连续批处理就不会卡顿”（基础连续批处理未开 chunked prefill 照样被长 prefill 卡死），或张口只喊“上 PD 分离”却不提分块预填充这一低门槛首选及跨节点传 KV 的带宽代价。

## 常见错误 / 减分项

- 认为 KV Cache 加速的是 prefill
- 说不出 decode 为什么是带宽受限，只说“因为是串行的”
- 把 FlashAttention 说成降低了注意力的计算复杂度
- 只罗列名词，不说明每个手段优化的目标和代价
