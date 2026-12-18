---
id: q.llm.0053
title: 实战编码：实现 MHA/GQA KV Cache 显存、Roofline 延迟与并发预算器
topics: [llm.inference-optimization, infra.cost-latency]
type: coding
difficulty: 3
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
exercise: ex.llm.kv-cache-budget
interview_weight: high
time_min: 20
sources:
  - id: src.lilianweng-inference-optimization
  - id: src.paper-pagedattention
  - id: src.claude-docs-prompt-caching
status: reviewed
updated: 2026-12-18
---

## 题目

在动手实验 `ex.llm.kv-cache-budget` 中，请用纯 Python 标准库编写一套推理容量与 Roofline 延迟预算工具（`kv_bytes_per_token`、`total_kv_cache_gb`、`max_concurrent_batch`、`arithmetic_intensity`、`estimate_prefill_ttft_ms`、`estimate_decode_tpot_ms`、`estimate_request_cost_usd`），精确刻画：

1. MHA 与 GQA 的单 Token KV Cache 字节数与 GiB 显存换算；
2. 给定 GPU 显存、Tensor Parallel 度（`tp_size`）、权重精度、激活预留与显存利用率，推导出任意上下文长度下的**最大并发 Batch**（显存不足放权重时返回 0）；
3. 基于 GPU **Roofline 模型**计算 `Prefill` 与 `Decode` 阶段的算术强度（FLOPs/Byte），估算 TTFT 与 TPOT（毫秒），并定量展示何时 Decode 会从带宽受限跨越 Ridge Point 进入算力受限；
4. 定量测算 Prompt Cache 命中率与折扣对单次请求输入费用的影响。

完成实现并跑通 `tests/test_kv_budget.py` 全部 18 个用例后，手算一组 70B GQA 模型在 4×H100 上的 32K 上下文并发上限。

## 考察意图

考察 AI Infra / 算法工程师能否把大模型推理显存账、Roofline 硬件性能建模与 API Prompt Cache 经济账落成无量纲错误、可直接用于容量规划的确定性代码，而不仅是死记几个模糊结论。

## 参考答案要点

1. **KV Cache 精确公式**：
   - `kv_bytes_per_token = 2 * num_layers * num_kv_heads * head_dim * kv_bytes_per_elem`（系数 `2` 对应 K 与 V；使用 `num_kv_heads` 而非 `num_q_heads`，故 GQA 相对 MHA 精确缩小 `num_q_heads / num_kv_heads` 倍）；
   - `total_kv_cache_gb = kv_bytes_per_token * batch_size * seq_len / (1024 ** 3)`（注意 GiB 用 `1024^3` 而非 `10^9`）。
2. **并发 Batch 上限与 OOM 边界**：
   - 每卡可用总显存 `usable_vram_gb = gpu.vram_gb * vram_utilization`；
   - 每卡权重显存 `weight_gb_per_gpu = model.num_params_b * 1e9 * model.weight_bytes_per_param / tp_size / (1024 ** 3)`；
   - 每卡剩余 KV 显存 `free_kv_per_gpu = usable_vram_gb - weight_gb_per_gpu - activation_overhead_gb`；若 `<= 0` 直接返回 `0`（OOM）；
   - 跨 TP 组总 KV 可用显存为 `free_kv_per_gpu * tp_size`，除以单条请求 `seq_len` 所需 KV 即得 `int` 最大并发 Batch。
3. **Roofline 算术强度与 TTFT / TPOT**：
   - 统一 `_flops_and_bytes` 与 `_roofline_ms = max(flops / eff_flops, bytes / eff_bw) * 1000`；
   - **Prefill**：总 FLOPs ≈ 线性层 `2 * N_params * B * S` + 注意力 `4 * L * B * S^2 * H`，总访存 ≈ 模型权重字节 + 输出 KV 写入字节；算术强度远高于 GPU 脊点（H100 约 ~230–300 FLOPs/Byte），典型为**算力受限（Compute-Bound）**；
   - **Decode（单步生成 1 token/请求）**：FLOPs ≈ `2 * N_params * B` + 注意力 `4 * L * B * S * H`，访存 ≈ 模型权重字节 + 读取全量已存 KV 字节 `B * S * kv_bytes_per_token`；小 Batch 时权重每步都要从 HBM 完整读一遍，算术强度极低（B=1 时约 ~1 FLOPs/Byte），为典型**显存带宽受限（Memory-Bandwidth-Bound）**；仅当短上下文且极大 Batch 时才可能跨过脊点转为算力受限。
4. **Prompt Cache 成本公式**：
   - `cached = prompt_tokens * cache_hit_ratio`，`uncached = prompt_tokens - cached`；
   - `cost = (uncached + cached * cached_input_discount) / 1e6 * input_price + output_tokens / 1e6 * output_price`。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 精确写出 GQA KV Cache 公式（乘 2、用 `num_kv_heads`、`1024^3` 换算 GiB）并正确处理 TP 与 OOM 边界 | 3 |
| 2 | 正确建模 Prefill 与 Decode 的 FLOPs 和 HBM 访存字节（含权重读取 + KV 读写），并正确使用 Roofline `max(compute, mem)` | 3 |
| 3 | 准确解释 GPU Ridge Point，说明 Prefill 算力受限 vs 小 Batch Decode 带宽受限以及大 Batch 跨脊点机制 | 2 |
| 4 | 正确实现 Prompt Cache 折扣成本估算与参数边界校验，通过自动化单元测试 | 2 |

## 追问链

1. **追问**：为什么同样的 8×H100 机器，把上下文长度从 4K 拉到 128K（涨了 32 倍），最大并发 Batch 掉的倍数往往**超过** 32 倍？以及为什么大 Batch 时长上下文 Decode 还是很难跨过 GPU Ridge Point？
   - **深水区踩分点**：① 128K 时激活峰值与中间临时缓冲开销变大，同时如果 PagedAttention 块内碎片与单请求预留变大，剩余给并发的净显存缩水更快；② Decode 阶段访存包含两部分：`权重（随 B 摊薄） + KV Cache（随 B·S 线性增长）`。当 `S` 很大（如 64K–128K）时，即使 `B` 拉得很大，每个 token 生成仍必须从 HBM 读取整条长 KV Cache，每步 FLOPs 与 KV 访存字节同步随 `B·S` 增长，**算术强度被注意力项卡死在一个很低的渐近上限（对 FP16 KV 约 `2 / kv_bytes ≈ 1` 级）**，永远跨不过 H100 的 ~230+ 脊点，这就是长上下文下量化 KV Cache（FP8/INT4）与 MLA（DeepSeek）极其关键的根本数学原因！
   - **伪回答警示**：以为“只要把 Batch Size 拉大，任何上下文长度的 Decode 都能变成 Compute-Bound 吃满算力”（完全没算出长 `S` 下 KV 访存项随 `B` 线性增长无法被 Batch 摊薄）。
2. **追问**：你的预算器里假设了 `weight_gb_per_gpu` 随 `tp_size` 严格线性减半、总有效算力与显存带宽随 `tp_size` 严格线性翻倍。现实集群中跑 `TP=4` 或 `TP=8` 时，哪些隐藏开销会让实测延迟明显高于你的理论下界？
   - **深水区踩分点**：① 每层 Transformer 2 次跨卡 All-Reduce（Attention 后 + MLP 后），TP 越大通信延迟与尾延迟抖动越高；② 并非所有张量都能完美切分（如 `num_kv_heads = 8` 时，若强行 `TP=16` 就会出现 KV 头复制浪费显存！）；③ 调度开销、分词/反分词 CPU 耗时、PagedAttention 块表寻址与不规则长短序列混合批处理的尾部对齐损耗。因此 Roofline 估算的是**硬件物理理论下界**，工程容量必须留出 MFU/MBU 有效利用率系数并做真实分布压测。
   - **伪回答警示**：认为“模型算出来 TTFT 是 120ms，线上就一定能跑到 120ms”，不懂 `num_kv_heads < tp_size` 的 KV 复制陷阱与每层 All-Reduce 延迟。
3. **追问**：在同一个模型上，如果把权重从 BF16 量化为 INT4（W4A16）但 KV Cache 保持 BF16，对短上下文 `B=1` Decode 和 64K 长上下文 `B=16` Decode 的加速比会一样吗？
   - **深水区踩分点**：**差别巨大！** ① 短上下文 `B=1` 时，HBM 访存 99% 是读权重，W4A16 把权重读取压至 1/4，理想可获近 **3–3.5x** Decode 加速；② 64K 长上下文 `B=16` 时，KV Cache 总量可能达到上百 GB，甚至**超过模型权重本身**！此时 HBM 访存瓶颈转移到了读 BF16 KV Cache，只压缩权重不压缩 KV 的整体加速比会骤降（按 Amdahl 定律被 KV 读取卡死），必须同步配合 FP8/INT8 KV Cache 或 GQA/MLA 才能提速。
   - **伪回答警示**：盲目认为“W4A16 权重缩小 4 倍，不管什么场景 Decode 都能快 3–4 倍”。

## 常见错误 / 减分项

- 算 KV Cache 时忘记乘 2（漏掉 K 或 V），或误用 `num_q_heads` 代替 `num_kv_heads` 导致 GQA 显存高估 4–8 倍
- 混用十进制 GB (`10^9`) 与二进制 GiB (`1024^3`)，或忘记在 `max_concurrent_batch` 中检查 OOM 负数边界
- Decode 延迟模型漏掉每步读取活跃 KV Cache 的 HBM 访存字节，只算读取模型权重
- 误把 Prompt Cache 折扣乘到全部 `prompt_tokens` 而不是仅乘以命中缓存的比例部分
