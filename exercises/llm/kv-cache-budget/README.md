---
id: ex.llm.kv-cache-budget
title: 实现 MHA/GQA KV Cache 显存、Prefill/Decode 延迟与并发预算器
topics: [llm.inference-optimization, infra.cost-latency]
difficulty: 3
time_min: 55
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

只用 Python 3.9+ 标准库，从零实现一个 LLM 推理容量与延迟预算器（Capacity & Roofline Planner），并用它量化分析 MHA 与 GQA、张量并行（TP）、Roofline 瓶颈切换以及 Prompt Cache 成本收益。完成后你应该能：

- 精确推导并实现 **KV Cache 显存公式**，说清为什么 **GQA（Grouped-Query Attention）** 能把显存精确压缩 `num_q_heads / num_kv_heads` 倍（见 `llm.inference-optimization`）
- 算出任意模型在给定 GPU、上下文长度与张量并行度（Tensor Parallelism, TP）下的**最大并发 Batch Size**，理解为什么权重放不下时返回 OOM（0），以及为什么增大 TP 会让并发呈**超线性跃升**
- 实现基于 **Roofline 模型**的 **算术强度（Arithmetic Intensity）**、**Prefill TTFT** 与 **Decode TPOT** 估算，定量解释为什么 Prefill 通常是算力受限（Compute-bound）、小 Batch Decode 是显存带宽受限（Memory-bandwidth-bound），以及什么条件下 Decode 会跨过硬件拐点（Ridge Point）切换为算力受限
- 量化 **Prompt Cache（提示词缓存）** 在不同命中率与输入/输出比例下的真实账单节省（见 `infra.cost-latency`）

## 背景

在推理架构评审和 AI Infra 面试中，最常见也最拉分的一类问题是**“纸面容量估算”（back-of-the-envelope calculation）**：

> “线上要部署 Llama-3-70B，上下文 32K，H100 80GB 至少需要几卡？单卡能撑多少并发？为什么并发从 1 提到 64 吞吐涨了 20 倍、单请求延迟只涨了 3 倍？换成 API 调用并开启 Prompt Cache 能省多少钱？”

不靠拍脑袋，全靠下面两张心智模型：

### 1. 单卡显存切分与 TP 组 KV 预算

```text
单卡总显存 (vram_gb, 如 80 GiB)
├── 预留安全余量 (1 - vram_utilization, 如 10% → 8 GiB，给 CUDA 上下文与碎片)
└── 单卡可用显存 (vram_gb × vram_utilization = 72 GiB)
    ├── 静态模型权重分片 (weight_bytes / tp_size / 1024^3)
    ├── 前向激活与临时缓冲区 (activation_overhead_gb, 默认 2.0 GiB)
    └── 剩余可用 KV Cache 空间 (avail_kv_per_gpu) ──► × tp_size = TP 组总 KV 池
```

- 当 `avail_kv_per_gpu <= 0` 时，说明连权重和激活都装不下（OOM），最大并发为 `0`。
- 例如 Llama-3-70B（BF16）总权重约 `130.4 GiB`：单卡 `TP=1` 直接 OOM；`TP=2` 时单卡权重 `65.2 GiB`，扣除 `2 GiB` 激活只剩 `4.8 GiB/卡` 给 KV；扩到 `TP=4` 时单卡权重减半至 `32.6 GiB`，单卡可用 KV 暴涨到 `37.4 GiB`，4 卡合计 `149.6 GiB`——**卡数只翻倍，4K 并发却从 7 暴涨到 119**。

### 2. Roofline 模型：算力天花板 vs 显存带宽天花板

```mermaid
flowchart LR
  W["工作负载<br/>(FLOPs, HBM Bytes)"] --> AI["算术强度<br/>AI = FLOPs / Bytes"]
  GPU["GPU 规格<br/>(有效算力, 有效带宽)"] --> RP["硬件拐点 Ridge Point<br/>RP = eff_FLOPS / eff_BW"]
  AI --> CMP{"AI >= RP ?"}
  RP --> CMP
  CMP -->|"是：Compute-bound<br/>（长 Prefill / 超大 Batch 短上下文 Decode）"| CT["延迟 = FLOPs / eff_FLOPS"]
  CMP -->|"否：Memory-bound<br/>（小 Batch Decode / 极短 Prompt Prefill）"| MT["延迟 = Bytes / eff_BW"]
```

核心恒等式：

```text
t_roofline = max(FLOPs / (eff_FLOPS × tp_size), Bytes / (eff_BW × tp_size))
```

- `t_compute >= t_mem` 在数学上**精确等价于** `AI >= gpu.ridge_point`！
- 以 H100 80GB SXM 为例（默认 `utilization_compute=0.6`, `utilization_bw=0.75`）：有效算力 `593.4 TFLOPS`，有效带宽 `2512.5 GB/s`，拐点约 **`236.2 FLOPs/Byte`**。
- **Prefill（`S=4096, B=1`）**：一次性并行处理 4096 个 token，权重只读一次，AI ≈ `4495 FLOPs/Byte`（远高于 `236.2`），受算力限制。但如果 prompt 极短（如 `S=32`），AI 仅 `32.0`，仍受读取权重的 HBM 带宽下限约束。
- **Decode（`S=4096, B=1`）**：每步只算 1 个新 token，却要读一遍全部权重和全部历史 KV，AI 仅 `1.10 FLOPs/Byte`，99.5% 的算力都在等显存搬数据。把 batch 提到 `64`，权重被 64 条请求分摊，吞吐跃升约 21 倍，而 TPOT 仅从 `6.58 ms` 升至 `20.04 ms`。
- **Decode 何时翻过拐点？** 在短上下文（如 `S=128`）且超大 batch（如 `B=512`）下，权重读取被极大摊薄且 KV 体积不大，AI 达到 `334.5 FLOPs/Byte > 236.2`，Decode 也会切换为**算力受限**！但在长上下文（如 `S=4096`）下，由于 KV 读写本身随 batch 线性增长，即使 batch 趋近无穷，注意力算术强度上限也远低于 H100 拐点——这就是为什么长上下文推理必须依靠 GQA/MQA、KV 量化或 MLA 来压低 KV 带宽消耗。

### 单位约定

全实验保持以下统一口径，避免十进制与二进制混用导致的估算偏差：

| 物理量 | 单位 / 换算 | 说明 |
|---|---|---|
| KV Cache 与显存预算 | **GiB**（`1024^3 = 1,073,741,824` bytes） | `total_kv_cache_gb` 与 `max_concurrent_batch` 统一按 `1024**3` 换算 |
| 模型参数量 `num_params_b` | 十进制十亿（`1e9`） | 如 `8.0` 表示 `8 × 10^9` 参数，FP16 权重字节为 `8e9 × 2` |
| HBM 显存带宽 `memory_bw_gb_s` | 十进制 **GB/s**（`1e9` Bytes/s） | 对齐硬件厂商规格（H100 SXM `3350 GB/s`，A100 SXM `2039 GB/s`） |
| Tensor Core 算力 `fp16_tflops` | 十进制 **TFLOPS**（`1e12` FLOP/s） | 稠密 FP16/BF16 规格（H100 `989 TFLOPS`，A100 `312 TFLOPS`） |
| 延迟 TTFT / TPOT | **毫秒（ms）** | 秒数乘以 `1000.0` |
| API 单价 | **USD / 1M tokens** | 按 `1_000_000` token 折算 |

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `kv_budget.py` | 7 个 TODO：KV 显存、并发上限、算术强度、TTFT、TPOT、Prompt Cache 成本 | **要** |
| `specs.py` | `ModelConfig`、`GpuConfig` 及内置模型/GPU 预设（Classic-7B MHA、Llama-3-8B/70B GQA、H100/A100） | 不用，请先读一遍 |
| `demo.py` | 打印 (a)–(d) 四组核心量化对比表格 | 不用，完成后运行 |
| `tests/` | 18 个验收单元测试 | 不用 |

### 接口与公式约定

你要在 `kv_budget.py` 中实现以下 7 个函数（模型与 GPU 规格均通过 `specs.py` 传入）：

1. **`kv_bytes_per_token(model: ModelConfig) -> int`**
   - 公式：`2 × num_layers × num_kv_heads × head_dim × kv_bytes_per_elem`（因子 2 对应 K 与 V）。
2. **`total_kv_cache_gb(model, batch_size, seq_len) -> float`**
   - 公式：`kv_bytes_per_token(model) × batch_size × seq_len / 1024^3`。负数参数抛 `ValueError`，`0` 返回 `0.0`。
3. **`max_concurrent_batch(model, gpu, seq_len, tp_size=1, activation_overhead_gb=2.0, vram_utilization=0.9) -> int`**
   - 单卡权重显存：`num_params_b × 1e9 × weight_bytes_per_param / tp_size / 1024^3`
   - 单卡可用 KV：`gpu.vram_gb × vram_utilization - weight_vram_per_gpu - activation_overhead_gb`；若 `<= 0` 直接返回 `0`（OOM）
   - TP 组总可用 KV：`avail_kv_per_gpu × tp_size`，整除单请求 KV 显存（向下取整 `math.floor`）。
4. **`arithmetic_intensity(model, batch_size, seq_len, phase) -> float`**
   - `phase` 仅允许 `"prefill"` 或 `"decode"`（否则抛 `ValueError`）；`batch_size <= 0` 或 `seq_len <= 0` 抛 `ValueError`。
   - 共同项：`active_params = num_params_b × 1e9`，`weight_bytes = active_params × weight_bytes_per_param`，`kv_bytes = kv_bytes_per_token(model) × batch_size × seq_len`，`total_bytes = weight_bytes + kv_bytes`。
   - `"prefill"`：`FLOPs = 2 × active_params × seq_len × batch_size + 4 × num_layers × batch_size × seq_len^2 × hidden_size`（注：`4 L B S^2 H` 为标准全注意力上界估算，因果掩码 FlashAttention 实际可省约一半注意力 FLOPs）。
   - `"decode"`：`FLOPs = 2 × active_params × batch_size + 4 × num_layers × batch_size × seq_len × hidden_size`。
   - 返回 `FLOPs / total_bytes`。
5. **`estimate_prefill_ttft_ms(model, gpu, prompt_len, batch_size=1, tp_size=1) -> float`**
   - 使用上述 Prefill FLOPs 与 Bytes，有效算力 `gpu.effective_flops_per_s × tp_size`、有效带宽 `gpu.effective_bw_bytes_per_s × tp_size`，返回 `max(compute_time_s, mem_time_s) × 1000.0`。
6. **`estimate_decode_tpot_ms(model, gpu, context_len, batch_size=1, tp_size=1) -> float`**
   - 使用上述 Decode FLOPs 与 Bytes，同样取 Roofline `max(compute_time_s, mem_time_s) × 1000.0`。
7. **`estimate_request_cost_usd(prompt_tokens, output_tokens, input_price_per_m, output_price_per_m, cache_hit_ratio=0.0, cached_input_discount=0.1) -> float`**
   - `cached_input_discount` 表示命中缓存的输入 token **折后单价系数**（默认 `0.1` 即 0.1× / 1 折，节省 90%，对齐主流 API 缓存读取计费口径）。
   - 公式：`((prompt_tokens × (1 - cache_hit_ratio) + prompt_tokens × cache_hit_ratio × cached_input_discount) × input_price_per_m + output_tokens × output_price_per_m) / 1_000_000`。

## 步骤

1. 通读 `specs.py`，记下 `ModelConfig`、`GpuConfig` 的字段和属性（特别是 `effective_flops_per_s`、`effective_bw_bytes_per_s`、`ridge_point`）以及内置预设。
2. 先实现 `kv_bytes_per_token` 和 `total_kv_cache_gb`，运行 `python3 -m unittest tests.test_kv_budget.TestKvCacheSizing` 验证（4 个用例应通过）。
3. 实现 `max_concurrent_batch`，特别注意 OOM 返回 `0`、按 `1024**3` 换算以及参数边界校验；运行 `python3 -m unittest tests.test_kv_budget.TestMaxConcurrentBatch` 验证（5 个用例）。
4. 实现 `arithmetic_intensity`、`estimate_prefill_ttft_ms` 和 `estimate_decode_tpot_ms`。建议抽出一个私有辅助函数 `_flops_and_bytes` 和 `_roofline_ms`，保证算术强度和 Roofline 延迟的口径完全一致；运行 `python3 -m unittest tests.test_kv_budget.TestRooflineAndLatency` 验证（6 个用例）。
5. 实现 `estimate_request_cost_usd`，运行全套测试：`python3 -m unittest discover -s tests -t .`（全部 18 个用例通过）。
6. 运行 `python3 demo.py`，逐表核对 (a)–(d) 四组数字，并尝试用自己的话解释每一项背后的硬件与架构原理。

## 验收标准

- `tests/` 中的 18 个测试全部通过
- `python3 demo.py` 正常打印 (a)–(d) 四组对比表且无报错
- 能口头回答：
  - 为什么 Llama-3-8B 参数比 Classic-7B 更多，在 4K 上下文下的最大并发却高出近 4 倍（110 vs 28）？
  - 为什么 Llama-3-70B 在 H100 上从 `TP=2` 扩到 `TP=4`，卡数只翻倍，4K 最大并发却从 7 跳到了 119？
  - 为什么 Prefill 在长提示词下受算力限制，但在极短提示词（如 `S=16`）下会落回显存带宽下限？
  - 为什么小 Batch Decode 的算术强度只有 ~1 FLOP/Byte？为什么在短上下文下超大 Batch 能让 Decode 变成算力受限，而在超长上下文下却不行？
  - 开启 90% 命中率的 Prompt Cache 后，什么类型的请求省钱最明显，什么类型依然很贵？

## 提示（按需逐条给出）

1. `kv_bytes_per_token` 容易误写成 `num_q_heads` 或漏掉因子 `2`（K 和 V）。用 Llama-3-8B 心算校验：`2 × 32 × 8 × 128 × 2 = 131,072` bytes = `128 KiB`，乘以 `8192` tokens 恰好等于 `1.0 GiB`。
2. `total_kv_cache_gb` 和 `max_concurrent_batch` 里的权重换算都用 `1024 ** 3`（GiB），不要写成 `1e9`；否则 `total_kv_cache_gb(LLAMA3_8B_GQA, 1, 8192)` 会变成 `1.0737` 而不是精确的 `1.0`。
3. `max_concurrent_batch` 中如果直接 `int(avail_kv * tp_size / kv_per_req)` 而不先判断 `avail_kv <= 0`，OOM 时会返回负数而不是 `0`！一定要先 `if avail_kv_per_gpu_gb <= 0: return 0`。
4. `GpuConfig` 已经内置了 `effective_flops_per_s`、`effective_bw_bytes_per_s` 和 `ridge_point` 属性，直接使用即可，记得在 `tp_size > 1` 时把有效算力和有效带宽都乘以 `tp_size`。
5. Roofline 延迟里一定不能假设“Prefill 只算 `compute_time`、Decode 只算 `mem_time`”——两个阶段都要取 `max(compute_time_s, mem_time_s) * 1000.0`。测试 `test_prefill_respects_memory_bandwidth_floor_for_tiny_prompt` 和 `test_decode_roofline_switches_to_compute_bound_at_huge_batch` 专门检验这一点。
6. `estimate_request_cost_usd` 中 `cached_input_discount=0.1` 是**折后系数**（即命中缓存的 token 按原价的 `10%` 收费，省 `90%`），不要写成 `1 - cached_input_discount`。

## 进阶（可选，适合面试追问）

- **TP 通信开销与 KV 复制陷阱**：本实验假设理想 TP 扩展。现实中每层 Transformer 需要 2 次 `AllReduce`（Attention 后与 FFN 后），小 batch 下 NVLink / PCIe 通信延迟会显著抬高 TPOT；此外，当 `tp_size > num_kv_heads`（例如 MQA 或只有 4 个 KV 头却开 `TP=8`）时，KV 头无法继续切分而必须在多卡间复制，KV 显存收益会封顶。试着给模型加上通信延迟与 `min(tp_size, num_kv_heads)` 修正。
- **MoE（混合专家）模型扩展**：给 `ModelConfig` 区分 `total_params_b`（决定显存占用与全部权重体积）和 `active_params_b`（决定单 token FLOPs 与单请求 Decode 实际读取的专家权重），看看为什么 MoE 在小 batch 下读得少（低 TPOT），但在大 batch 下几乎所有专家都被激活、显存吞吐和稠密大模型趋同。
- **KV Cache 量化与 PagedAttention 碎片**：对比 FP16 KV → FP8 / INT4 KV 对 `max_concurrent_batch` 和长上下文 Decode TPOT 的双重收益，再引入 block size（如 16 tokens/block）估算 PagedAttention 相比连续预分配减少的内部碎片。
- **Prefill-Decode 分离（PD Disaggregation）与 Chunked Prefill**：计算当一个 32K Prefill 请求和 64 个 Decode 请求混在同一张卡上时会造成多大的 TPOT 尖刺（`125+ ms` 甚至秒级），并据此反推 Chunked Prefill 的合理 chunk size，或计算 PD 分离集群中 Prefill 节点与 Decode 节点的配比。
- **Cache Write 成本与 TTL 盈亏平衡**：真实 API 的 Prompt Cache 首次写入通常额外收费（如 Anthropic 5 分钟 TTL 写入为 `1.25×` 输入价）。推导缓存至少需要被复用几次（break-even reuse count）才能回本。
