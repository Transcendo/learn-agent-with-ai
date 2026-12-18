---
id: infra.serving
title: 推理服务部署（vLLM 等）
level: L3
prerequisites: [llm.inference-optimization]
tags: [serving, vllm, sglang, tensorrt-llm, scheduler, ttft, tpot, goodput, tensor-parallel, pipeline-parallel, expert-parallel, autoscaling, multi-lora, routing]
interview_weight: high
sources:
  - id: src.vllm
  - id: src.sglang
  - id: src.tensorrt-llm
  - id: src.paper-pagedattention
  - id: src.paper-orca
  - id: src.paper-distserve
  - id: src.paper-sarathi-serve
  - id: src.paper-megatron-lm
  - id: src.paper-gpipe
  - id: src.paper-s-lora
  - id: src.paper-punica
  - id: src.huyenchip-genai-platform
related_questions: [q.infra.0010, q.infra.0011, q.infra.0012, q.infra.0017]
related_exercises: [ex.llm.kv-cache-budget]
status: reviewed
updated: 2026-12-18
---

## TL;DR

推理服务（serving）是把模型权重变成一个**稳定、可扩展、满足延迟目标**的在线服务。核心是一个推理引擎（如 vLLM、SGLang、TensorRT-LLM），内部由**调度器**、**KV Cache 管理器**和**模型执行器**组成；外围还有路由、自动扩缩容、多租户隔离和监控。衡量它的指标是 TTFT、TPOT / ITL、吞吐，以及“满足 SLO 的吞吐”——**goodput**。容量规划的本质是：在显存和延迟目标的约束下，算清楚每张卡能稳定承载多少并发。

## 为什么需要它

- 直接用训练框架逐条调用 `generate()`，GPU 利用率很低、显存浪费严重，成本不可接受。
- 自部署（开源模型、私有化、微调模型、合规要求）时，团队要自己承担 API 厂商替你做的事：批处理、显存管理、扩缩容、故障恢复。
- 线上负载的输入输出长度差异很大、突发明显，只看平均值做规划会在高峰期打爆延迟。

## 核心原理

### 1. 引擎架构

```mermaid
flowchart LR
  C["客户端<br/>（OpenAI 兼容 API）"] --> R["路由 / 负载均衡"]
  R --> F["前端：鉴权、限流、分词"]
  F --> Q["等待队列"]
  Q --> S["调度器<br/>每一步决定谁进 batch"]
  S <--> K["KV Cache 管理器<br/>块分配、前缀复用、淘汰"]
  S --> E["模型执行器<br/>（多 GPU 并行）"]
  E --> D["采样 + 反分词<br/>流式返回"]
  D --> C
```

- **调度器**：每个迭代（解码一步）决定哪些请求参与计算。新请求能否进入，取决于 KV Cache 是否还有空闲块；显存不够时可能**抢占**（preemption）正在运行的请求，把它的 KV 换出到 CPU 内存或丢弃后重算。调度策略还要平衡预填充和解码（如分块预填充）、优先级和公平性。
- **KV Cache 管理器**：按块分配 KV（PagedAttention），维护前缀缓存的索引，在显存紧张时按策略淘汰。
- **执行器**：把模型按并行策略切到多张 GPU 上，执行注意力和矩阵乘的 kernel。

这些机制的原理见 `llm.inference-optimization`，这里关注它们组合成服务后的行为。

### 2. 指标

| 指标 | 定义 | 用户 / 业务含义 |
|---|---|---|
| TTFT（time to first token） | 从请求到达到第一个输出 token | 交互场景的“开始响应”速度，包含排队和预填充 |
| TPOT（time per output token） | 单个请求首 token 之后平均每个 token 的耗时 | 流式输出的“打字速度” |
| ITL（inter-token latency） | 相邻两个 token 的间隔，看分布而非平均 | 卡顿感，尤其是尾部尖刺 |
| 端到端延迟 | ≈ TTFT + TPOT × (输出 token 数 − 1) | 非流式调用、Agent 单步耗时 |
| 吞吐 | 每秒输出 token 数或每秒请求数 | 单位成本 |
| goodput | 每秒**满足 SLO**（如 TTFT 与 TPOT 都达标）的请求数 | 真正可用的容量 |

吞吐和延迟此消彼长：并发越高，吞吐越高，但 TPOT 和排队时间也上升，到达饱和点后延迟急剧恶化。所以容量要用“在 p95 / p99 满足 SLO 的前提下的最大负载”来定义，而不是峰值吞吐。DistServe 等工作正是以 goodput 为优化目标。

### 3. 容量规划：一条推理链

```text
单卡（或单个并行组）显存 = 权重 + KV Cache 预算 + 激活与运行时开销
可容纳并发 ≈ KV Cache 预算 / 单请求平均 KV 占用（由实际输入 + 输出长度决定）
可承载请求率 ≈ 在 SLO 内测得的 goodput（压测得到，不靠公式）
副本数 ≈ 峰值请求率 / 单副本 goodput × (1 + 余量)
```

公式只用来判断量级和找瓶颈：例如上下文长度翻倍，单请求 KV 占用翻倍，可容纳并发大约减半。最终数字必须用**与线上分布一致**的输入 / 输出长度、请求到达模式压测得到。

## 关键细节与变体

**并行策略**

| 策略 | 切什么 | 通信 | 推理中的作用 |
|---|---|---|---|
| 数据并行（DP，多副本） | 不切模型，复制多份 | 副本间基本无通信 | 线性扩展吞吐；前提是单副本放得下 |
| 张量并行（TP） | 把每层的矩阵按行 / 列切到多卡（Megatron-LM 方式） | 每层都要 all-reduce，依赖高速互联 | 放下大模型，并降低单请求延迟；通常限制在单机内 |
| 流水线并行（PP） | 按层切成多段放在不同卡 / 机器 | 段与段之间传激活 | 跨机放下超大模型；有流水线气泡，单请求延迟不降反升 |
| 专家并行（EP） | MoE 模型的不同专家放在不同卡 | token 按路由结果 all-to-all 分发 | MoE 模型的主要扩展方式；负载均衡是难点 |

选择思路：先看单卡能否放下“权重 + 足够的 KV 预算”；放不下时优先单机内 TP，跨机再加 PP（MoE 再考虑 EP）；放得下就用 DP 横向扩展吞吐。TP 度数不是越大越好，通信开销会吃掉收益。

**预填充 / 解码分离（disaggregation）**：预填充算力密集、解码带宽密集，混在同一批里会相互干扰。DistServe 等方案把两者放到不同的 GPU 池，预填充完成后把 KV 传给解码节点，两边可以独立选择并行策略和扩缩容。代价是 KV 传输带宽和系统复杂度；另一条路线是用分块预填充在同一实例内缓解干扰。

**路由**：多副本前的负载均衡不能只做轮询。常见做法包括按排队长度或 KV 占用选择最闲的副本；**前缀感知路由**（把同一会话或共享前缀的请求送到同一副本，提升前缀缓存命中率）；按模型、LoRA 适配器或租户路由。命中率和负载均衡之间需要权衡。

**自动扩缩容**：扩缩信号应当是排队长度、KV Cache 占用、TTFT 等 LLM 相关指标，而不是 CPU 利用率。冷启动很慢（拉镜像、加载数十 GB 权重、初始化与预热），所以要保留最小常驻副本、提前扩容，必要时用权重预加载或本地缓存。缩到零可以省钱，但首个请求要承受冷启动。

**多租户与多 LoRA**：很多租户各有一个 LoRA 微调版本时，为每个版本部署整模型很浪费。多 LoRA 服务共享同一个基座模型，适配器按需加载到显存（不常用的放 CPU 内存），并在同一个 batch 里混合不同适配器的请求。S-LoRA 和 Punica 研究了这种场景下的显存管理和异构 batch 的 kernel。要注意适配器的秩和数量会影响显存与吞吐，热门适配器可以单独做副本。多租户还需要按租户限流、优先级队列和配额，避免一个大租户拖垮其他人。

**引擎选择**（截至 2026 年的常见选项，特性迭代很快，以官方文档为准）：vLLM 和 SGLang 是社区活跃的开源引擎，都支持连续批处理、分页 KV、前缀缓存、多种量化和并行方式；TensorRT-LLM 是 NVIDIA 的方案，侧重在其 GPU 上做深度编译优化。选型时用自己的模型和负载压测，而不是看别人的跑分。

## 工程实践与权衡

1. **先定 SLO**：交互场景定 TTFT 和 TPOT 的 p95 / p99；离线批处理只看吞吐和成本，可以开大 batch。两类负载最好分池。
2. **压测用真实分布**：用线上日志回放输入 / 输出长度和到达模式；同时测 TTFT、ITL 分位数、吞吐、抢占次数和 KV 占用。
3. **设置上限和保护**：最大上下文长度、最大输出长度、最大并发、排队超时；过载时快速拒绝（返回 429）好过让所有请求都超时。
4. **监控引擎内部指标**：等待队列长度、运行中请求数、KV Cache 使用率、前缀缓存命中率、抢占次数，接入 `infra.observability`。
5. **发布要灰度**：换引擎版本、换量化方案、改并行配置都可能同时影响质量和延迟，先小流量对比再全量。

## 常见误区

- **用峰值吞吐做容量规划**：峰值吞吐通常出现在延迟已经不可接受的负载下，应看 goodput。
- **用平均输入长度估算 KV**：长尾请求会占满显存，引发抢占和延迟尖刺。
- **TP 开得越大越快**：通信开销上升，且减少了可以用于 DP 的卡数。
- **按 CPU 利用率扩缩容**：GPU 服务的瓶颈在显存和队列，CPU 指标几乎不反映负载。
- **只压测短提示**：线上一旦出现长文档请求，TTFT 和同批请求的 ITL 都会恶化。
- **把引擎的默认配置当成最优**：最大 batch、KV 显存比例、分块大小等都要按负载调。

## 面试视角

- 高频问法：“TTFT、TPOT、吞吐、goodput 分别是什么？为什么提高并发会让 TPOT 变差？”（→ `q.infra.0010`）
- 高频问法：“为公司内部多个团队设计一个统一的 LLM 推理平台，要支持多个微调版本。”（→ `q.infra.0011`）
- 高频问法：“一个模型单卡放不下、线上又有 SLO，你怎么选并行方式、估算需要多少卡？”（→ `q.infra.0012`）
- 回答框架：**SLO 与负载画像 → 引擎内部（调度、KV 管理、执行）→ 显存账与并行策略 → 压测得到 goodput → 路由、扩缩容、多租户 → 监控与灰度**。容量题重在推理过程和需要压测验证的部分，不要报出无法验证的具体数字。

## 动手

暂无实验。可以用 vLLM 或 SGLang 起一个小模型的 OpenAI 兼容服务，用引擎自带的基准脚本在不同并发下测 TTFT、ITL 和吞吐，画出吞吐-延迟曲线，找出满足自定 SLO 的最大并发。

## 参考来源

- [vLLM](https://github.com/vllm-project/vllm) — `src.vllm`；[SGLang](https://github.com/sgl-project/sglang) — `src.sglang`；[TensorRT-LLM](https://github.com/NVIDIA/TensorRT-LLM) — `src.tensorrt-llm`（推理引擎）
- [Efficient Memory Management for LLM Serving with PagedAttention](https://arxiv.org/abs/2309.06180) — `src.paper-pagedattention`（KV 分页、调度与抢占）
- [Orca](https://www.usenix.org/conference/osdi22/presentation/yu) — `src.paper-orca`（迭代级调度）
- [DistServe](https://arxiv.org/abs/2401.09670) — `src.paper-distserve`（预填充 / 解码分离、goodput）
- [Sarathi-Serve](https://arxiv.org/abs/2403.02310) — `src.paper-sarathi-serve`（分块预填充）
- [Megatron-LM](https://arxiv.org/abs/1909.08053) — `src.paper-megatron-lm`（张量并行）；[GPipe](https://arxiv.org/abs/1811.06965) — `src.paper-gpipe`（流水线并行）
- [S-LoRA](https://arxiv.org/abs/2311.03285) — `src.paper-s-lora`；[Punica](https://arxiv.org/abs/2310.18547) — `src.paper-punica`（多 LoRA 服务）
- [Building A Generative AI Platform（Chip Huyen）](https://huyenchip.com/2024/07/25/genai-platform.html) — `src.huyenchip-genai-platform`（平台层：路由、缓存、网关）
