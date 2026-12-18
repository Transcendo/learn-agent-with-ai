---
id: q.infra.0017
title: 设计支持 128K 长上下文与高命中 Prompt Cache 的 PD 分离推理集群
topics: [infra.serving, llm.inference-optimization, llm.long-context]
type: design
difficulty: 5
roles: [role.ai-infra-engineer]
interview_weight: high
time_min: 25
sources:
  - id: src.paper-distserve
  - id: src.paper-pagedattention
  - id: src.paper-sglang
  - id: src.paper-sarathi-serve
  - id: src.claude-docs-prompt-caching
status: reviewed
updated: 2026-12-18
---

## 题目

公司自建开源 70B 级 GQA 模型推理集群，服务内部 Coding Agent 与长文档分析业务。线上流量呈现明显双峰特征：
- 70% 为多轮 Coding Agent 会话（上下文 16K–64K tokens，系统提示+仓库上下文高度复用，输出 200–500 tokens，要求 **TTFT P95 ≤ 1.5s、TPOT P95 ≤ 35ms**）；
- 30% 为超长文档分析（输入 64K–128K tokens，输出 500–1,000 tokens，允许 TTFT ≤ 6s，但不允许拖慢在线 Coding Agent 的解码流畅度）。

目前采用传统 Prefill/Decode 混部（Colocated）vLLM 集群，线上出现严重干扰：每当进来几个 128K 长上下文请求做 Prefill 时，正在解码的几十个 Coding Agent 请求 TPOT 瞬间飙升到 300ms+（肉眼明显卡顿），同时跨实例随机路由导致 Prefix KV Cache 命中率不足 15%。

请你设计一套**支持 128K 长上下文、高命中分布式 Prefix Cache 与 Prefill/Decode 分离（Disaggregated Serving）的推理集群架构**，并给出显存、带宽、配比与成本的定量估算。

## 考察意图

考察候选人对现代大模型推理系统底层硬件瓶颈（Prefill 算力受限 vs Decode 显存带宽与容量受限）的深刻理解，能否通过显存/FLOPs/网络带宽定量账本证明 PD 分离的合理性、推导 P/D 实例配比，并解决 KV Cache 跨机传输与 Prefix Cache 亲和路由等硬核工程问题。

## 参考答案要点

1. **需求澄清**：模型精确结构参数（假设 70B 级 GQA：80 层、8 KV heads、head_dim=128、BF16 权重 ~140 GB）；单节点硬件规格（假设 8×H100 80GB，NVLink 900 GB/s，节点间 InfiniBand/RoCE RDMA 400 Gbps/卡）；业务峰值吞吐目标（假设峰值 120 req/s，其中 84 req/s Agent + 36 req/s 长文档）；SLA 口径（Goodput：同时满足 TTFT 与 TPOT 达标的请求占比）。
2. **定量工程账本（Back-of-the-Envelope Estimation）**：
   - **KV Cache 显存账本**（70B GQA, L=80, H_kv=8, d=128, BF16=2B）：
     - 每 Token KV Cache = `2 × 80 × 8 × 128 × 2 B = 327,680 B ≈ 320 KB/token`；
     - 单条 **32K** 请求 KV ≈ `10 GB`；单条 **128K** 请求 KV ≈ **`40 GB`**！
     - 单机 8×H100（TP=4 时每实例 4 卡 = 320 GB 总显存，权重 140 GB，留 10% 激活与缓冲后可用 KV 显存约 **148 GB**）：每 TP=4 Decode 实例最多并发容纳 ~14 条 32K 请求或仅 3–4 条 128K 请求；若开启 FP8 KV Cache 量化（1 B/elem），KV 显存减半至 `160 KB/token`，并发容量直接翻倍！
   - **KV 跨机传输带宽账本（检验 PD 分离是否划算）**：
     - 一条 32K 请求的 BF16 KV 约 `10 GB`（FP8 约 `5 GB`）；在 4×400 Gbps（~200 GB/s 聚合 RDMA 带宽，有效按 60% = 120 GB/s）集群上，单条 32K KV 跨机 RDMA 传输约 **40–80ms**，远小于 1.5s TTFT 预算；且若采用 **Layer-wise 流水线异步传输（算完第 k 层立刻推第 k 层 KV）**，传输时间几乎被 Prefill 计算完全掩盖！但在无 RDMA 的普通 25GbE 以太网（~3 GB/s）上，传 10 GB 需要 >3 秒，**绝不适合跨机 PD 分离**！
   - **Prefill vs Decode 算力/吞吐配比账本**：
     - H100 FP16 有效算力 ~600 TFLOPS/卡，4 卡 TP=4 约 2.4 PFLOPS；70B 单 token Prefill 约 `140 GFLOPs` → 单 TP=4 Prefill 实例有效吞吐约 `~15K–17K prefill tokens/s`（未命中缓存部分）；
     - 若 Prefix Cache 命中率从 15% 提到 **75%**，多轮 Agent 平均每轮实际需 Prefill 的新 token 从 32K 暴降到 8K，全集群 Prefill 算力需求直接削减 **60%–70%**！据此按峰值有效 Prefill token/s 与峰值并发 Decode 显存容量分别核算 P 实例数与 D 实例数（通常 Agent 多轮场景 P:D 约 1:2 到 1:3，长文档高输入低输出场景 P:D 会向 1:1 甚至 2:1 倾斜）。
3. **PD 分离 + 分层 Prefix Cache 集群架构**：
   - **Cache-Aware 智能网关路由器**：维护全局前缀树/块哈希目录（Radix/Chunk Hash Ring，每 256 或 512 tokens 计算前缀块哈希），将同一会话或共享相同仓库上下文的请求**亲和路由**到已缓存对应 KV 前缀的 Prefill 节点（同时结合实时队列长度做负载均衡：缓存收益 < 排队等待代价时自动溢出到空闲节点，防热点打爆）。
   - **Prefill 池（计算优化，保障 TTFT）**：专注高算力利用率，配合 **Chunked Prefill**（防止单条 128K 请求长时间霸占 P 节点拖慢后续短请求，长短请求按优先级分池/分片调度），算完后通过 RDMA 逐层流水线将 KV Cache 推送到目标 Decode 实例。
   - **Decode 池（显存带宽与容量优化，保障 TPOT）**：无 Prefill 干扰，稳态运行 Continuous Batching + PagedAttention + FP8 KV Cache；可配合投机解码（Speculative Decoding / MTP）进一步压低低并发下的 TPOT。
   - **分级 KV Cache 卸载（L1 HBM → L2 主机 DRAM → L3 本地 NVMe/分布式存储）**：冷会话 KV 从 GPU HBM 异步换出到 Host RAM / 高速池，下一轮用户思考 30 秒后再发消息时直接 DMA 预取回 HBM，避免重算 50K 前缀。
4. **长短流量隔离与背压降级**：
   - 128K 超长文档走独立 Prefill 队列/低优配额，严禁阻塞高优 Coding Agent 的 TTFT SLA；
   - 当某 Decode 节点 KV 使用率 > 85% 时上报背压信号，调度器停止向其派发新请求并触发弹性扩缩容；对极端长上下文（>128K）做准入控制和明确错误码拒绝。
5. **评测与线上 Goodput 监控闭环**：
   - **离线压力回放评测**：基于真实线上 Trace（保留时间戳分布、输入输出长度分布与真实多轮前缀复用结构！绝不能用随机文本测压，否则测不出 Prefix Cache 效果）构建回放基准，核心指标看 **SLA Goodput（同时满足 TTFT 与 TPOT 的最大 QPS）** 而非单纯 Tokens/s；
   - **线上可观测**：监控分池利用率、Prefix Cache 块命中率、KV RDMA 传输延迟、Chunked Prefill 排队时长、以及 FP8 KV 量化在长上下文大海捞针/代码编辑回归集上的准确率无损校验。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 定量显存与传输账本：正确计算 70B GQA 的 KV/token（~320KB）、128K 单请求显存（~40GB）、RDMA 传输耗时边界及 P/D 配比推导逻辑 | 2 |
| 2 | PD 分离与干扰消除：解释 Prefill（算力受限）与 Decode（显存带宽受限）混部冲突，给出独立 P/D 池 + Layer-wise KV 传输 + Chunked Prefill 治理 | 2 |
| 3 | 高命中 Prefix Cache 路由：基于前缀块哈希的亲和调度、缓存收益与队列负载权衡防热点，以及 HBM→DRAM/NVMe 分级卸载 | 2 |
| 4 | 长短上下文隔离与显存优化：FP8 KV 量化、128K 长请求独立配额/背压、与在线 Agent SLA 隔离 | 2 |
| 5 | 评测与线上治理：基于真实前缀复用 Trace 测 **Goodput**、监控缓存命中率与 KV 传输耗时、并对 KV 量化做长上下文精度回归 | 2 |

## 追问链

1. **追问**：如果公司机房目前只有普通 25Gbps 以太网，没有 InfiniBand / 400G RoCE RDMA，你还建议上跨机 PD 分离吗？该怎么替代？
   - **深水区踩分点**：**绝不上跨机 PD 分离！** 按账本算，一条 32K BF16 KV 约 10 GB，25Gbps（~3 GB/s）网络传输就要 >3.3 秒，直接击穿 1.5s TTFT SLA。替代方案：① **同机内 NVLink PD 分离**（如 8 卡机器内 4 卡 P + 4 卡 D，走 900 GB/s NVLink 传输 10 GB 仅需 ~15ms）；② 若单实例需占满整机，则退回到 **混部 + 精细 Chunked Prefill（如 chunk_size=512–1024，Sarathi-Serve 思路）+ 长短上下文独立实例池**，把 128K 长文档与交互式 Coding Agent 物理分池，同样可消除绝大部分 TPOT 抖动。
   - **伪回答警示**：不管网络条件硬推“跨机 PD 分离是业界最佳实践”，或者说“把 KV 用 gzip 压缩一下再走 25G 网卡传”（CPU 压缩/解压浮点张量极慢且压缩率极低，反而雪上加霜）。
2. **追问**：做了 Prefix Cache 亲和路由后，某个热门大仓库有 200 个工程师同时在问，所有请求的前缀哈希都一样，结果全打到同一台 Prefill 机器上排队 10 秒，怎么破？
   - **深水区踩分点**：**负载感知的有界亲和（Load-Aware Affinity / Adaptive Replication）**：① 网关对每个前缀哈希不只映射 1 台机器，而是按综合代价函数 `est_wait_ms(node) + est_prefill_ms(miss_tokens)` 选最优节点——当亲和节点的排队等待时间超过“去空闲节点重算前缀的耗时”时，立刻溢出到空闲节点，热点前缀自然在多个节点形成多副本缓存；② 对全公司级超热公共前缀（系统提示 + 主仓公共索引），主动预热广播到多台 P 节点或放入共享 RDMA DRAM Cache 池供多 P 节点直接拉取。
   - **伪回答警示**：只说“加一致性哈希（Consistent Hashing）”（一致性哈希恰恰会把相同前缀永远钉死在同一节点上，导致热点雪崩！）。
3. **追问**：从 BF16 KV Cache 切换到 FP8 KV Cache 后显存省了一半，但有业务反馈 64K 以上长上下文代码定位偶尔变笨了。你怎么定位并权衡？
   - **深水区踩分点**：① **先回归量化精度切片**：在长上下文代码定位/大海捞针（NIAH）/多跳推理黄金集上做 BF16 vs FP8（Per-Tensor vs Per-Head/Per-Token 动态缩放）对比，重点看异常值通道（Key 的特定通道常存在离群大值导致静态缩放精度崩塌）；② **分层/混合精度策略**：采用 Per-Head/Group-wise 量化或保留 Attention Sink（前几个 token）与近期局部窗口为 BF16、中间长历史用 FP8；若特定高敏模型仍掉点，则仅对非核心档位开 FP8，核心档位靠 Host DRAM 分级卸载与增大 TP 换显存。
   - **伪回答警示**：回答“FP8 是无损量化，掉点肯定是业务 Prompt 写得不好”或“既然掉点就彻底放弃量化全买更多 H100”。
4. **追问**：为什么评估这套架构时，不能只看压测工具跑出来的总输出吞吐（Tokens/s），而要坚持看 Goodput？
   - **深水区踩分点**：总吞吐（Throughput）可以通过无限堆大 Batch Size 拉得非常好看，但代价是 TTFT 和 TPOT 严重超出用户可忍受 SLA（例如 TPOT 掉到 200ms、TTFT 拖到 10 秒），这些超时的请求在业务上已经流失或触发重试、属于无效算力浪费。**Goodput** 定义为“在同时满足 `TTFT ≤ SLA` 且 `TPOT ≤ SLA` 约束下，单位 GPU 每秒能服务的有效请求数”，它才直接决定了满足体验底线时的真实每请求硬件成本（$/M good tokens）。
   - **伪回答警示**：回答“Goodput 就是去掉报错 500 之后的吞吐率”（把 Goodput 混同为 HTTP 成功率，漏掉了延迟 SLA 约束的核心定义）。

## 常见错误 / 减分项

- 算错 KV Cache 显存公式（忘记乘 2 表示 K/V、忘记区分 GQA 的 `num_kv_heads` 与 `num_q_heads`，或把参数量直接当成 KV 显存）
- 不核算集群网络带宽就盲目上跨机 PD 分离
- Prefix Cache 亲和路由只做静态哈希，未解决热点前缀把单机打爆的问题
- 用随机无重复 Prompt 压测，无法真实反映多轮会话 Prefix Cache 命中与分层卸载效果
- 只看总 Tokens/s 吞吐，不以 SLA 达标前提下的 Goodput 作为核心容量指标
