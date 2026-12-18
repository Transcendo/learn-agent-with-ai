---
id: llm.inference-optimization
title: 推理优化（KV Cache、批处理、投机解码）
level: L3
prerequisites: [basics.attention]
tags: [inference, prefill, decode, kv-cache, continuous-batching, paged-attention, prefix-caching, chunked-prefill, speculative-decoding, flash-attention]
interview_weight: high
sources:
  - id: src.lilianweng-inference-optimization
  - id: src.paper-orca
  - id: src.paper-pagedattention
  - id: src.paper-sglang
  - id: src.paper-sarathi-serve
  - id: src.paper-speculative-decoding
  - id: src.paper-speculative-sampling
  - id: src.paper-medusa
  - id: src.paper-eagle
  - id: src.paper-flashattention
  - id: src.paper-flashattention-2
  - id: src.paper-mqa
  - id: src.paper-gqa
  - id: src.aie-book
    path: chapter-summaries.md
    anchor: Chapter 9. Inference Optimization
related_questions: [q.llm.0050, q.llm.0051, q.llm.0052, q.llm.0053, q.infra.0017]
related_exercises: [ex.llm.kv-cache-budget]
status: reviewed
updated: 2026-12-18
---

## TL;DR

LLM 推理分为两个性质完全不同的阶段：**预填充（prefill）**一次性处理整段输入，通常受算力限制；**解码（decode）**逐个生成 token，每一步都要读一遍权重和 KV Cache，通常受显存带宽限制。几乎所有推理优化都可以归到三个目标上：**提高吞吐**（连续批处理、分页 KV 管理）、**降低延迟**（投机解码、前缀缓存、注意力 kernel）、**节省显存**（GQA、KV Cache 量化、分页管理）。判断一项优化是否有效，先要问它作用在哪个阶段、缓解的是哪种瓶颈。

## 为什么需要它

- 自回归生成天然是串行的：输出 N 个 token 就要做 N 次前向。单个请求很难把 GPU 算力用满。
- 显存是硬约束：权重和 KV Cache 抢同一块显存，KV Cache 随“上下文长度 × 并发数”线性增长，直接决定能同时服务多少请求。
- 成本和体验都取决于这里：每张 GPU 每秒能产出多少 token 决定单位成本；首 token 延迟（TTFT）和每 token 延迟（TPOT）决定用户体验（指标定义见 `infra.serving`）。

## 核心原理

### 1. 两个阶段的瓶颈不同

| 阶段 | 做什么 | 主要瓶颈 | 影响的指标 |
|---|---|---|---|
| 预填充 | 并行计算全部输入 token 的表示，写入 KV Cache，产出第一个 token | 计算（大矩阵乘，注意力随长度平方增长） | TTFT |
| 解码 | 每步只处理每个序列的 1 个新 token，读取全部权重和历史 KV | 显存带宽（读得多、算得少） | TPOT、吞吐 |

用**算术强度**（每读 1 字节数据做多少次运算）来理解：解码时一次读出的权重只服务于 batch 里的几个 token，算术强度很低，GPU 大部分时间在等数据。把更多请求放进同一个 batch，权重读一次就能服务更多 token，这就是“批处理提高吞吐”的根本原因。代价是每一步要处理的 KV 更多，单个请求的 TPOT 会变长。

### 2. KV Cache

解码时，历史 token 的 K、V 不会变，缓存起来就不用每步重算。大小估算（与 `basics.attention` 一致）：

```text
KV Cache 字节数 ≈ 2 × 层数 × KV 头数 × 头维度 × 序列长度 × 并发数 × 每元素字节数
```

缩小它的手段分三类：**改结构**（MQA / GQA 减少 KV 头数，见 `basics.transformer`）、**降精度**（KV Cache 量化，见 `infra.quantization`）、**管理好**（分页分配、前缀共享、淘汰）。

### 3. 优化手段地图

```mermaid
flowchart TB
  O["推理优化"] --> T["提高吞吐"]
  O --> L["降低延迟"]
  O --> M["节省显存"]
  T --> T1["连续批处理"]
  T --> T2["分页 KV 管理<br/>（更多并发）"]
  L --> L1["前缀缓存<br/>（TTFT）"]
  L --> L2["投机解码<br/>（TPOT）"]
  L --> L3["分块预填充<br/>（解码尾延迟）"]
  L --> L4["注意力 kernel"]
  M --> M1["GQA / MQA"]
  M --> M2["权重与 KV 量化"]
```

## 关键细节与变体

**连续批处理（continuous batching）**：静态批处理要等整批最长的请求结束才能接新请求，短请求白白占着位置。Orca 提出**迭代级调度**：每一步解码后都可以移除已完成的请求、加入新请求，GPU 始终满载。它主要提高吞吐，也减少了排队带来的延迟。

**分页 KV 管理（PagedAttention）**：如果为每个请求按最大长度预留连续显存，会产生大量碎片和浪费。PagedAttention 借鉴操作系统分页，把 KV Cache 切成固定大小的块按需分配，并允许多个请求共享相同前缀的块。效果是同样的显存能容纳更多并发，从而提高吞吐。

**前缀缓存（prefix caching）**：多个请求共享相同前缀（系统提示、工具定义、few-shot、同一文档的多轮提问）时，直接复用这部分已算好的 KV，跳过对应的预填充。SGLang 的 RadixAttention 用基数树自动发现和复用公共前缀。它降低 TTFT 和预填充算力，但要求前缀**逐 token 完全一致**，且受缓存容量和淘汰策略影响。API 厂商提供的提示词缓存是同一思想（见 `infra.cost-latency`）。

**分块预填充（chunked prefill）**：一个超长输入的预填充会占满一整步，同批正在解码的请求全部卡住，表现为 TPOT 尖刺。Sarathi-Serve 把长预填充切成小块，与解码请求混在同一批里执行，平滑解码延迟。代价是这个长请求自己的 TTFT 可能略增，块大小需要权衡。

**投机解码（speculative decoding）**：用一个便宜的**草稿**（draft）机制一次猜出 k 个 token，再让目标模型做**一次前向**并行验证这 k 个位置。

```text
1. 草稿模型自回归生成 x1..xk，记录各自的概率 q(xi)
2. 目标模型一次前向，得到这 k+1 个位置的概率 p(·)
3. 从左到右：以 min(1, p(xi)/q(xi)) 的概率接受 xi
   - 一旦拒绝：从 norm(max(0, p − q)) 重新采样一个 token，丢弃后面的草稿
   - 全部接受：再从 p 的第 k+1 个位置额外采样一个 token
```

- **无损**：按上面的接受 / 拒绝规则，输出分布与只用目标模型采样完全相同（Leviathan 等人和 DeepMind 的 Chen 等人同期独立证明）。贪心解码下等价于“草稿与目标的 argmax 一致才接受”。
- **加速来自哪里**：解码受带宽限制时，目标模型验证 k+1 个位置的耗时和生成 1 个 token 相差不大。每次验证平均能产出多个 token，TPOT 就下降。
- **关键变量是接受率**：草稿越像目标模型，接受得越多；k 太大会浪费草稿算力和验证算力。论文在“每个 token 独立以概率 α 被接受”的简化假设下给出每次验证的期望产出为 `(1 − α^(k+1)) / (1 − α)`。
- **什么时候不划算**：batch 已经很大、GPU 已经算力受限时，验证多出来的计算不再“免费”，收益会缩小甚至为负。所以它更适合低并发、对延迟敏感的场景。
- **变体**：独立的小草稿模型；Medusa 在目标模型上加多个解码头一次预测多个位置，用树状注意力同时验证多条候选；EAGLE 在特征层做草稿；还有从输入中按 n-gram 查找候选的做法，适合输出大量复制输入的任务（如代码改写）。

**注意力 kernel**：FlashAttention 用分块（tiling）把注意力计算留在片上 SRAM，避免在显存中落地 n × n 矩阵，减少显存读写和峰值显存，结果与标准注意力一致；FlashAttention-2 改进了并行与工作划分。它们主要加速训练和预填充。解码阶段每步只有一个查询，推理引擎通常配有专门的解码 kernel（例如沿 KV 长度方向切分并行、直接读取分页 KV）。

**其他常见手段**：权重量化（读的字节更少，见 `infra.quantization`）；算子融合与 CUDA Graph（减少 kernel 启动开销，对小 batch 解码明显）；预填充与解码分离部署（见 `infra.serving`）。

## 工程实践与权衡

| 手段 | 主要收益 | 代价 / 前提 |
|---|---|---|
| 连续批处理 | 吞吐 ↑ | 单请求 TPOT 随 batch 变大而上升；需要好的调度和显存管理 |
| 分页 KV | 并发 ↑、吞吐 ↑ | kernel 需要支持非连续 KV；主流引擎已内置 |
| 前缀缓存 | TTFT ↓、预填充算力 ↓ | 前缀必须完全一致；占用缓存容量；多副本时需要路由配合 |
| 分块预填充 | 解码尾延迟 ↓ | 长请求 TTFT 可能略增；块大小要调 |
| 投机解码 | 低并发时 TPOT ↓ | 需要草稿模型或额外解码头；高并发时收益缩小；草稿占显存 |
| GQA / MQA | KV 显存 ↓ | 属于模型结构，部署侧只能“选模型” |
| 量化 | 显存 ↓、解码加速 | 精度风险，必须评测 |

落地顺序建议：先用成熟引擎拿到连续批处理、分页 KV 和前缀缓存这些“默认收益”；再用**真实的输入 / 输出长度分布**压测，看瓶颈在 TTFT 还是 TPOT、在算力还是显存；最后针对性地上投机解码、量化或分离部署。每一步都要同时看延迟分位数、吞吐和质量回归。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：把 GQA 当 MHA 算、漏乘 K/V 因子 2、不判 OOM、硬编码 Decode=只读权重
def plan_serving_bad(model, gpu, seq_len: int, batch: int) -> tuple[int, float]:
    kv_per_tok = model.layers * model.q_heads * model.head_dim * 2  # 漏乘 2(K/V) 且误用 q_heads（GQA 错估 4x-8x）
    max_b = int(gpu.vram_gb * 1e9 / (kv_per_tok * seq_len))         # 没扣权重与激活显存，也没按 GiB 换算，必 OOM
    tpot_ms = (model.weight_bytes / gpu.bw_bytes_s) * 1000          # 漏算 KV 带宽读取，也忽略大 Batch 算力拐点
    return max_b, tpot_ms

# ✅ Production Pattern：精确 GQA KV 显存 + TP 可用池 OOM 保护 + 统一 Roofline 瓶颈判定
def plan_serving_prod(model, gpu, seq_len: int, batch: int, tp: int = 1) -> dict:
    GIB = 1024 ** 3
    kv_per_tok = 2 * model.layers * model.kv_heads * model.head_dim * model.kv_bytes  # 2=K/V，严格按 kv_heads
    weight_per_gpu_gib = (model.params_b * 1e9 * model.weight_bytes / tp) / GIB
    avail_kv_per_gpu = gpu.vram_gb * 0.9 - weight_per_gpu_gib - 2.0  # 扣 10% 余量/碎片与 2 GiB 激活缓冲
    max_batch = 0 if avail_kv_per_gpu <= 0 else int((avail_kv_per_gpu * tp * GIB) // (kv_per_tok * seq_len))
    active_p = model.params_b * 1e9
    dec_flops = 2 * active_p * batch + 4 * model.layers * batch * seq_len * model.hidden_size
    dec_bytes = active_p * model.weight_bytes + kv_per_tok * batch * seq_len  # Decode 必读激活权重 + 全量历史 KV
    t_comp = dec_flops / (gpu.eff_flops_s * tp)
    t_mem = dec_bytes / (gpu.eff_bw_bytes_s * tp)
    tpot_ms = max(t_comp, t_mem) * 1000.0                            # 统一 Roofline，不预设算力或带宽瓶颈
    return {"max_batch": max_batch, "tpot_ms": tpot_ms, "bound": "compute" if t_comp >= t_mem else "memory"}
```

### 工程参考量级

> 以下数值均由 Transformer 结构公式与 GPU 标称硬件规格严格推导（按 `1 GiB = 1024^3 B`），可直接用于容量评审与面试纸面估算。

- **典型结构 KV Cache 精确推导量级**（`KV_bytes/tok = 2 × L × n_kv × d_head × bytes_per_elem`）：

| 模型结构规格（示意） | `L / n_q / n_kv / d_head` | 单 Token KV | 单请求 8K 上下文 | 单请求 32K 上下文 | 相对同规模 MHA 压缩比 |
|---|---|---|---|---|---|
| 经典 7B MHA（BF16） | `32 / 32 / 32 / 128` | `512 KiB` | `4.0 GiB` | `16.0 GiB` | `1×`（基线） |
| 8B GQA（如 Llama-3-8B，BF16） | `32 / 32 / 8 / 128` | `128 KiB` | `1.0 GiB` | `4.0 GiB` | **`4×`** |
| 70B GQA（如 Llama-3-70B，BF16） | `80 / 64 / 8 / 128` | `320 KiB` | `2.5 GiB` | `10.0 GiB` | **`8×`** |
| 70B GQA + FP8 KV（1B/elem） | `80 / 64 / 8 / 128` | `160 KiB` | `1.25 GiB` | `5.0 GiB` | **`16×`** |

- **Roofline 硬件拐点（Ridge Point）与关键推论**：
  - 硬件拐点 `RP = Effective_FLOPS / Effective_HBM_BW`（`FLOPs/Byte`）。按稠密 FP16 标称规格及常见有效利用率（算力 ~60%、带宽 ~75%）推导：
    - **A100 80GB SXM**（312 TFLOPS / 2039 GB/s）：峰值拐点约 `153`，有效拐点约 **`122 FLOPs/Byte`**；
    - **H100 80GB SXM**（989 TFLOPS / 3350 GB/s）：峰值拐点约 `295`，有效拐点约 **`236 FLOPs/Byte`**。
  - **并发与加速推论**：`batch = 1` Decode 算术强度仅约 **1–2 FLOPs/Byte**（> 99% 算力闲置等显存搬运）；70B BF16（权重 ~130.4 GiB）在 80GB 卡上从 `TP=2` 扩到 `TP=4` 时，单卡权重由 `65.2 GiB` 降至 `32.6 GiB`，可用 KV 池**超线性跃升**；投机解码在独立接受率 `α = 0.8, k = 4` 下单次验证期望产出 `(1 - 0.8^5) / (1 - 0.8) ≈ 3.36` tokens，仅在算术强度远低于硬件拐点（低并发带宽受限）时收益最大。

## 常见误区

- **“KV Cache 能减少预填充的计算”**：它避免的是解码阶段对历史 token 的重复计算；减少预填充的是前缀缓存。
- **“批处理越大越好”**：吞吐上升有上限，TPOT 和尾延迟会变差，KV 显存也会先耗尽。
- **“投机解码会降低质量”**：标准的接受 / 拒绝采样是无损的；质量变化通常说明实现偏离了标准算法，或者用了有损的近似变体。
- **“投机解码在任何负载下都能加速”**：高并发、算力受限时收益很小甚至为负。
- **“FlashAttention 把注意力变成线性复杂度”**：它不改变计算量，只减少显存读写和中间矩阵占用。
- **“前缀缓存只要内容相似就能命中”**：必须逐 token 一致，开头插入一个时间戳就会全部失效。

## 面试视角

- 高频问法：“prefill 和 decode 有什么区别？各自的瓶颈是什么？常见优化分别作用在哪个阶段？”（→ `q.llm.0050`）
- 高频问法：“投机解码的原理是什么？为什么不改变输出分布？什么时候没有收益？”（→ `q.llm.0051`）
- 高频问法：“一个 Agent 服务的 TTFT 和 GPU 利用率都不理想，你会怎么从推理侧优化？”（→ `q.llm.0052`）
- 高频问法：“实战编码：手写 MHA/GQA KV Cache 显存、TP 并发上限与 Roofline Prefill/Decode 延迟预算器”（→ `q.llm.0053`）
- 高频问法：“系统设计：设计支持 128K 长上下文与高命中 Prompt Cache 的 PD 分离推理集群”（→ `q.infra.0017`）
- 回答框架：**两个阶段与瓶颈（算力 vs 带宽）→ KV Cache 的构成与大小 → 按“吞吐 / 延迟 / 显存”归类手段 → 每个手段的前提和代价 → 用真实负载压测验证**。AI Infra 岗会追问调度和 kernel 细节，算法岗更关注投机解码的正确性证明和接受率。

## 动手

- **实验 `ex.llm.kv-cache-budget`**（`exercises/llm/kv-cache-budget/`，约 55 分钟）：用纯 Python 标准库从零实现 KV Cache 字节与显存估算、TP 组最大并发 Batch（含 OOM 保护）、Prefill/Decode 算术强度与 Roofline TTFT/TPOT 估算及 Prompt Cache 成本计算 7 个核心函数，量化对比 MHA vs GQA、TP 扩展对并发的超线性提升与大小 Batch 下的瓶颈切换；运行 `python3 -m unittest discover -s tests -t .`（18 个测试）与 `python3 demo.py` 验收。
- **延伸实测**：用开源推理引擎（如 vLLM、SGLang）部署一个小模型，分别在并发 1、8、32 下压测 TTFT、TPOT 与总吞吐，再开启前缀缓存对比共享长系统提示请求的 TTFT 变化。

## 参考来源

- [Large Transformer Model Inference Optimization（Lilian Weng）](https://lilianweng.github.io/posts/2023-01-10-inference-optimization/) — `src.lilianweng-inference-optimization`（推理瓶颈与优化手段综述）
- [Orca: A Distributed Serving System for Transformer-Based Generative Models](https://www.usenix.org/conference/osdi22/presentation/yu) — `src.paper-orca`（迭代级调度 / 连续批处理）
- [Efficient Memory Management for LLM Serving with PagedAttention](https://arxiv.org/abs/2309.06180) — `src.paper-pagedattention`（分页 KV 管理）
- [SGLang: Efficient Execution of Structured Language Model Programs](https://arxiv.org/abs/2312.07104) — `src.paper-sglang`（RadixAttention 前缀复用）
- [Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve](https://arxiv.org/abs/2403.02310) — `src.paper-sarathi-serve`（分块预填充）
- [Fast Inference from Transformers via Speculative Decoding](https://arxiv.org/abs/2211.17192) — `src.paper-speculative-decoding`（投机解码与期望产出公式）
- [Accelerating Large Language Model Decoding with Speculative Sampling](https://arxiv.org/abs/2302.01318) — `src.paper-speculative-sampling`
- [Medusa](https://arxiv.org/abs/2401.10774) — `src.paper-medusa`；[EAGLE](https://arxiv.org/abs/2401.15077) — `src.paper-eagle`（投机解码变体）
- [FlashAttention](https://arxiv.org/abs/2205.14135) — `src.paper-flashattention`；[FlashAttention-2](https://arxiv.org/abs/2307.08691) — `src.paper-flashattention-2`
- [Fast Transformer Decoding: One Write-Head is All You Need（MQA）](https://arxiv.org/abs/1911.02150) — `src.paper-mqa`；[GQA](https://arxiv.org/abs/2305.13245) — `src.paper-gqa`
- [AI Engineering 配套资源：章节摘要（第 9 章）](https://github.com/chiphuyen/aie-book/blob/main/chapter-summaries.md) — `src.aie-book`
