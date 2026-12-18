"""MHA/GQA KV Cache 显存、Prefill/Decode 延迟与并发预算器 —— 参考实现。

全实验仅依赖 Python 3.9+ 标准库。模型与硬件规格见 specs.py。
"""
from __future__ import annotations

import math
from typing import Tuple

from specs import GpuConfig, ModelConfig

GIB = 1024 ** 3


def kv_bytes_per_token(model: ModelConfig) -> int:
    """单个 token 在全部层中占用的 KV Cache 字节数（2 表示 K 和 V）。"""
    return 2 * model.num_layers * model.num_kv_heads * model.head_dim * model.kv_bytes_per_elem


def total_kv_cache_gb(model: ModelConfig, batch_size: int, seq_len: int) -> float:
    """batch_size 条长度为 seq_len 的序列占用的总 KV Cache 显存（GiB）。"""
    if batch_size < 0 or seq_len < 0:
        raise ValueError("batch_size 和 seq_len 不能为负数")
    return kv_bytes_per_token(model) * batch_size * seq_len / GIB


def max_concurrent_batch(
    model: ModelConfig,
    gpu: GpuConfig,
    seq_len: int,
    tp_size: int = 1,
    activation_overhead_gb: float = 2.0,
    vram_utilization: float = 0.9,
) -> int:
    """计算给定 GPU 与 TP 规模下可同时容纳的最大并发请求数（OOM 时返回 0）。"""
    if seq_len <= 0:
        raise ValueError("seq_len 必须为正整数")
    if tp_size < 1:
        raise ValueError("tp_size 必须 >= 1")
    if activation_overhead_gb < 0:
        raise ValueError("activation_overhead_gb 不能为负数")
    if not (0.0 < vram_utilization <= 1.0):
        raise ValueError("vram_utilization 必须在 (0, 1] 范围内")

    usable_vram_per_gpu_gb = gpu.vram_gb * vram_utilization
    weight_vram_per_gpu_gb = (
        model.num_params_b * 1e9 * model.weight_bytes_per_param / tp_size / GIB
    )
    avail_kv_per_gpu_gb = usable_vram_per_gpu_gb - weight_vram_per_gpu_gb - activation_overhead_gb
    if avail_kv_per_gpu_gb <= 0.0:
        return 0

    total_avail_kv_gb = avail_kv_per_gpu_gb * tp_size
    kv_per_request_gb = total_kv_cache_gb(model, batch_size=1, seq_len=seq_len)
    return math.floor(total_avail_kv_gb / kv_per_request_gb)


def _flops_and_bytes(
    model: ModelConfig,
    batch_size: int,
    seq_len: int,
    phase: str,
) -> Tuple[float, float]:
    """统一计算 Prefill / Decode 的 (FLOPs, HBM Bytes)，保证 Roofline 与算术强度完全一致。"""
    if phase not in ("prefill", "decode"):
        raise ValueError(f"phase 必须是 'prefill' 或 'decode'，收到 {phase!r}")
    if batch_size <= 0 or seq_len <= 0:
        raise ValueError("batch_size 和 seq_len 必须为正整数")

    active_params = model.num_params_b * 1e9
    weight_bytes = active_params * model.weight_bytes_per_param
    kv_bytes = float(kv_bytes_per_token(model) * batch_size * seq_len)
    total_bytes = weight_bytes + kv_bytes

    if phase == "prefill":
        total_flops = (
            2.0 * active_params * seq_len * batch_size
            + 4.0 * model.num_layers * batch_size * (seq_len ** 2) * model.hidden_size
        )
    else:
        total_flops = (
            2.0 * active_params * batch_size
            + 4.0 * model.num_layers * batch_size * seq_len * model.hidden_size
        )
    return total_flops, total_bytes


def arithmetic_intensity(
    model: ModelConfig,
    batch_size: int,
    seq_len: int,
    phase: str,
) -> float:
    """计算 Prefill 或 Decode 单次前向的算术强度（FLOPs / Byte）。"""
    total_flops, total_bytes = _flops_and_bytes(model, batch_size, seq_len, phase)
    return total_flops / total_bytes


def _roofline_ms(total_flops: float, total_bytes: float, gpu: GpuConfig, tp_size: int) -> float:
    """按理想 TP 扩展的 Roofline 模型返回延迟（ms）。"""
    if tp_size < 1:
        raise ValueError("tp_size 必须 >= 1")
    effective_flops_per_s = gpu.effective_flops_per_s * tp_size
    effective_bw_bytes_per_s = gpu.effective_bw_bytes_per_s * tp_size
    compute_time_s = total_flops / effective_flops_per_s
    mem_time_s = total_bytes / effective_bw_bytes_per_s
    return max(compute_time_s, mem_time_s) * 1000.0


def estimate_prefill_ttft_ms(
    model: ModelConfig,
    gpu: GpuConfig,
    prompt_len: int,
    batch_size: int = 1,
    tp_size: int = 1,
) -> float:
    """用 Roofline 模型估算 Prefill 阶段首 token 延迟 TTFT（ms）。"""
    total_flops, total_bytes = _flops_and_bytes(model, batch_size, prompt_len, "prefill")
    return _roofline_ms(total_flops, total_bytes, gpu, tp_size)


def estimate_decode_tpot_ms(
    model: ModelConfig,
    gpu: GpuConfig,
    context_len: int,
    batch_size: int = 1,
    tp_size: int = 1,
) -> float:
    """用 Roofline 模型估算 Decode 阶段单步生成延迟 TPOT（ms）。"""
    total_flops, total_bytes = _flops_and_bytes(model, batch_size, context_len, "decode")
    return _roofline_ms(total_flops, total_bytes, gpu, tp_size)


def estimate_request_cost_usd(
    prompt_tokens: int,
    output_tokens: int,
    input_price_per_m: float,
    output_price_per_m: float,
    cache_hit_ratio: float = 0.0,
    cached_input_discount: float = 0.1,
) -> float:
    """估算单次 LLM API 请求的美元成本，支持 Prompt Cache 缓存读取折扣。"""
    if prompt_tokens < 0 or output_tokens < 0:
        raise ValueError("prompt_tokens 和 output_tokens 不能为负数")
    if input_price_per_m < 0 or output_price_per_m < 0:
        raise ValueError("input_price_per_m 和 output_price_per_m 不能为负数")
    if not (0.0 <= cache_hit_ratio <= 1.0):
        raise ValueError("cache_hit_ratio 必须在 [0.0, 1.0] 范围内")
    if not (0.0 <= cached_input_discount <= 1.0):
        raise ValueError("cached_input_discount 必须在 [0.0, 1.0] 范围内")

    cached_tokens = prompt_tokens * cache_hit_ratio
    uncached_tokens = prompt_tokens * (1.0 - cache_hit_ratio)
    input_cost = (
        (uncached_tokens + cached_tokens * cached_input_discount)
        * input_price_per_m
        / 1_000_000.0
    )
    output_cost = output_tokens * output_price_per_m / 1_000_000.0
    return input_cost + output_cost
