"""MHA/GQA KV Cache 显存、Prefill/Decode 延迟与并发预算器 —— 你要完成的文件。

需要实现 7 个函数（搜索 TODO）：
1. kv_bytes_per_token          单 token 的 KV Cache 字节数（精确整数）
2. total_kv_cache_gb           批量请求的总 KV Cache 显存（GiB）
3. max_concurrent_batch        给定 GPU 与 TP 规模下的最大并发 batch size
4. arithmetic_intensity        Prefill / Decode 阶段的算术强度（FLOPs / Byte）
5. estimate_prefill_ttft_ms    Prefill 阶段首 token 延迟 TTFT（Roofline，ms）
6. estimate_decode_tpot_ms     Decode 阶段单步生成延迟 TPOT（Roofline，ms）
7. estimate_request_cost_usd   计入 Prompt Cache 折扣的单次请求成本（USD）

模型与硬件规格见 specs.py。全实验使用 Python 3.9+ 标准库。
"""
from __future__ import annotations

import math

from specs import GpuConfig, ModelConfig

GIB = 1024 ** 3


def kv_bytes_per_token(model: ModelConfig) -> int:
    """计算单个 token 在全部 Transformer 层中占用的 KV Cache 字节数（精确 int）。

    公式：
        2 × num_layers × num_kv_heads × head_dim × kv_bytes_per_elem

    说明：
    - 因子 2 对应 Key 与 Value 两份缓存；
    - 使用 num_kv_heads 而非 num_q_heads，这正是 GQA / MQA 相比 MHA 节省
      num_q_heads / num_kv_heads 倍显存的根源。
    """
    # TODO: 按公式返回单个 token 的 KV Cache 字节数（int）
    raise NotImplementedError("TODO: 实现 kv_bytes_per_token")


def total_kv_cache_gb(model: ModelConfig, batch_size: int, seq_len: int) -> float:
    """计算 batch_size 条长度为 seq_len 的序列占用的总 KV Cache 显存（单位：GiB）。

    公式：
        kv_bytes_per_token(model) × batch_size × seq_len / 1024^3

    参数校验：
    - batch_size < 0 或 seq_len < 0 时抛出 ValueError；
    - batch_size == 0 或 seq_len == 0 时返回 0.0。
    """
    # TODO: 校验参数并换算为 GiB（除以 1024**3）
    raise NotImplementedError("TODO: 实现 total_kv_cache_gb")


def max_concurrent_batch(
    model: ModelConfig,
    gpu: GpuConfig,
    seq_len: int,
    tp_size: int = 1,
    activation_overhead_gb: float = 2.0,
    vram_utilization: float = 0.9,
) -> int:
    """计算给定显存与张量并行（TP）配置下，可同时服务的最大并发请求数（int）。

    计算步骤：
    1. 单卡可用显存：usable_vram_per_gpu = gpu.vram_gb × vram_utilization
    2. 单卡模型权重显存（GiB）：
       weight_vram_per_gpu = num_params_b × 1e9 × weight_bytes_per_param / tp_size / 1024^3
    3. 单卡可用于 KV Cache 的显存：
       avail_kv_per_gpu = usable_vram_per_gpu - weight_vram_per_gpu - activation_overhead_gb
       若 avail_kv_per_gpu <= 0（权重与激活开销已 OOM），直接返回 0！
    4. TP 组内汇总可用 KV 显存（假设 KV 头均匀切分到 tp_size 张卡）：
       total_avail_kv_gb = avail_kv_per_gpu × tp_size
    5. 单条长度为 seq_len 请求的 KV 显存：kv_per_req = total_kv_cache_gb(model, 1, seq_len)
    6. 返回 floor(total_avail_kv_gb / kv_per_req)。

    参数校验：
    - seq_len <= 0、tp_size < 1、activation_overhead_gb < 0 或
      vram_utilization 不在 (0, 1] 内时抛出 ValueError。
    """
    # TODO: 校验参数、计算可用 KV 显存并返回最大可行并发数（OOM 时返回 0）
    raise NotImplementedError("TODO: 实现 max_concurrent_batch")


def arithmetic_intensity(
    model: ModelConfig,
    batch_size: int,
    seq_len: int,
    phase: str,
) -> float:
    """计算 Prefill 或 Decode 单次前向的算术强度（FLOPs / Byte）。

    用于与 gpu.ridge_point（effective_flops / effective_bw）直接对比：
    - arithmetic_intensity >= gpu.ridge_point → 算力受限（Compute-bound）
    - arithmetic_intensity <  gpu.ridge_point → 显存带宽受限（Memory-bandwidth-bound）

    记 active_params = num_params_b × 1e9，weight_bytes = active_params × weight_bytes_per_param，
    kv_bytes = kv_bytes_per_token(model) × batch_size × seq_len：

    - phase == "prefill"（一次并行处理 batch_size × seq_len 个输入 token 并写入 KV）：
        FLOPs = 2 × active_params × seq_len × batch_size
              + 4 × num_layers × batch_size × seq_len^2 × hidden_size
        Bytes = weight_bytes + kv_bytes

    - phase == "decode"（每条序列生成 1 个新 token，需读取全部权重与全部历史 KV）：
        FLOPs = 2 × active_params × batch_size
              + 4 × num_layers × batch_size × seq_len × hidden_size
        Bytes = weight_bytes + kv_bytes

    返回 FLOPs / Bytes。

    参数校验：
    - phase 不是 "prefill" 或 "decode" 时抛出 ValueError；
    - batch_size <= 0 或 seq_len <= 0 时抛出 ValueError。
    """
    # TODO: 按 prefill / decode 分别计算 FLOPs 与 HBM 读写字节数并返回比值
    raise NotImplementedError("TODO: 实现 arithmetic_intensity")


def estimate_prefill_ttft_ms(
    model: ModelConfig,
    gpu: GpuConfig,
    prompt_len: int,
    batch_size: int = 1,
    tp_size: int = 1,
) -> float:
    """用 Roofline 模型估算 Prefill 阶段的首 token 延迟 TTFT（单位：毫秒 ms）。

    公式（理想 TP 扩展，暂不计 AllReduce 通信开销）：
    - total_flops = 2 × active_params × prompt_len × batch_size
                  + 4 × num_layers × batch_size × prompt_len^2 × hidden_size
    - total_bytes = weight_bytes + kv_bytes_per_token(model) × batch_size × prompt_len
    - effective_flops = gpu.fp16_tflops × 1e12 × gpu.utilization_compute × tp_size
    - effective_bw    = gpu.memory_bw_gb_s × 1e9 × gpu.utilization_bw × tp_size
    - compute_time_s  = total_flops / effective_flops
    - mem_time_s      = total_bytes / effective_bw
    - 返回 max(compute_time_s, mem_time_s) × 1000.0

    注意：即使 Prefill 通常是算力受限的，当 prompt_len 很短时仍受限于读取权重的
    HBM 带宽下限，因此必须取 max(compute_time_s, mem_time_s)。

    参数校验：prompt_len <= 0、batch_size <= 0 或 tp_size < 1 时抛出 ValueError。
    """
    # TODO: 实现基于 Roofline 的 Prefill TTFT 估算（返回 ms）
    raise NotImplementedError("TODO: 实现 estimate_prefill_ttft_ms")


def estimate_decode_tpot_ms(
    model: ModelConfig,
    gpu: GpuConfig,
    context_len: int,
    batch_size: int = 1,
    tp_size: int = 1,
) -> float:
    """用 Roofline 模型估算 Decode 阶段生成单个 token 的延迟 TPOT（单位：毫秒 ms）。

    公式（理想 TP 扩展，每步读取全部权重与全部活跃 KV Cache）：
    - total_flops = 2 × active_params × batch_size
                  + 4 × num_layers × batch_size × context_len × hidden_size
    - total_bytes = weight_bytes + kv_bytes_per_token(model) × batch_size × context_len
    - effective_flops = gpu.fp16_tflops × 1e12 × gpu.utilization_compute × tp_size
    - effective_bw    = gpu.memory_bw_gb_s × 1e9 × gpu.utilization_bw × tp_size
    - compute_time_s  = total_flops / effective_flops
    - mem_time_s      = total_bytes / effective_bw
    - 返回 max(compute_time_s, mem_time_s) × 1000.0

    注意：小 batch 时几乎完全受显存带宽限制（mem_time_s 主导）；但在短上下文 +
    超大 batch 下算术强度会跨过 gpu.ridge_point，切换为 compute_time_s 主导。

    参数校验：context_len <= 0、batch_size <= 0 或 tp_size < 1 时抛出 ValueError。
    """
    # TODO: 实现基于 Roofline 的 Decode TPOT 估算（返回 ms）
    raise NotImplementedError("TODO: 实现 estimate_decode_tpot_ms")


def estimate_request_cost_usd(
    prompt_tokens: int,
    output_tokens: int,
    input_price_per_m: float,
    output_price_per_m: float,
    cache_hit_ratio: float = 0.0,
    cached_input_discount: float = 0.1,
) -> float:
    """估算单次 LLM API 请求的美元成本，支持 Prompt Cache 缓存读取折扣。

    语义约定：
    - input_price_per_m / output_price_per_m：每 1,000,000（1M）token 的美元单价
    - cache_hit_ratio：输入 token 中命中 Prompt Cache 的比例，取值 [0.0, 1.0]
    - cached_input_discount：命中缓存的输入 token 折后单价系数（默认 0.1 表示 0.1× / 1 折，
      即节省 90%，对应主流 API 缓存读取计费口径），取值 [0.0, 1.0]

    公式：
        cached_tokens   = prompt_tokens × cache_hit_ratio
        uncached_tokens = prompt_tokens × (1 - cache_hit_ratio)
        input_cost  = (uncached_tokens + cached_tokens × cached_input_discount)
                      × input_price_per_m / 1_000_000
        output_cost = output_tokens × output_price_per_m / 1_000_000
        total_cost  = input_cost + output_cost

    参数校验：
    - prompt_tokens < 0、output_tokens < 0、input_price_per_m < 0 或
      output_price_per_m < 0 时抛出 ValueError；
    - cache_hit_ratio 或 cached_input_discount 不在 [0.0, 1.0] 内时抛出 ValueError。
    """
    # TODO: 校验参数并计算计入 Prompt Cache 折扣后的总成本（USD）
    raise NotImplementedError("TODO: 实现 estimate_request_cost_usd")
