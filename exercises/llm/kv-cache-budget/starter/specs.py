"""模型架构与 GPU 硬件规格定义（已提供，无需修改）。

本模块提供两个不可变 dataclass：
- ModelConfig：描述 Decoder-only Transformer 的结构、参数量与权重/KV 精度
- GpuConfig：描述单卡 GPU 的显存、HBM 带宽、FP16/BF16 峰值算力与有效利用率

单位约定（全实验统一）：
- 参数量 num_params_b：十进制十亿（1e9），如 8.0 表示 8 × 10^9 参数
- 显存容量 vram_gb：按 GiB（1024^3 bytes）与 KV Cache 对齐，便于显存预算加减
- 显存带宽 memory_bw_gb_s：按硬件标称十进制 GB/s（1e9 bytes/s）
- 峰值算力 fp16_tflops：按硬件标称十进制 TFLOPS（1e12 FLOP/s）
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class ModelConfig:
    """Decoder-only LLM 的推理容量与算力规格。"""

    num_layers: int
    hidden_size: int
    num_q_heads: int
    num_kv_heads: int
    head_dim: int
    num_params_b: float
    weight_bytes_per_param: float = 2.0
    kv_bytes_per_elem: int = 2
    name: str = "custom"

    def __post_init__(self) -> None:
        if self.num_layers <= 0 or self.hidden_size <= 0:
            raise ValueError("num_layers 和 hidden_size 必须为正整数")
        if self.num_q_heads <= 0 or self.num_kv_heads <= 0 or self.head_dim <= 0:
            raise ValueError("num_q_heads、num_kv_heads、head_dim 必须为正整数")
        if self.num_kv_heads > self.num_q_heads:
            raise ValueError("num_kv_heads 不能大于 num_q_heads")
        if self.num_params_b <= 0 or self.weight_bytes_per_param <= 0 or self.kv_bytes_per_elem <= 0:
            raise ValueError("参数量与每元素字节数必须大于 0")

    @property
    def gqa_ratio(self) -> float:
        """Query 头数与 KV 头数之比（MHA=1，GQA>1，MQA=num_q_heads）。"""
        return self.num_q_heads / self.num_kv_heads

    @property
    def active_params(self) -> float:
        """前向激活参数总数（稠密模型等于总参数量，单位：个）。"""
        return self.num_params_b * 1e9

    @property
    def weight_bytes(self) -> float:
        """完整模型权重占用的总字节数（单位：bytes）。"""
        return self.active_params * self.weight_bytes_per_param


@dataclass(frozen=True)
class GpuConfig:
    """单张 GPU 的显存、带宽与算力规格（附带有效利用率与 Roofline 拐点）。"""

    name: str
    vram_gb: float
    memory_bw_gb_s: float
    fp16_tflops: float
    utilization_compute: float = 0.6
    utilization_bw: float = 0.75

    def __post_init__(self) -> None:
        if self.vram_gb <= 0 or self.memory_bw_gb_s <= 0 or self.fp16_tflops <= 0:
            raise ValueError("vram_gb、memory_bw_gb_s、fp16_tflops 必须大于 0")
        if not (0.0 < self.utilization_compute <= 1.0):
            raise ValueError("utilization_compute 必须在 (0, 1] 范围内")
        if not (0.0 < self.utilization_bw <= 1.0):
            raise ValueError("utilization_bw 必须在 (0, 1] 范围内")

    @property
    def effective_flops_per_s(self) -> float:
        """单卡有效算力（FLOP/s）= fp16_tflops × 1e12 × utilization_compute。"""
        return self.fp16_tflops * 1e12 * self.utilization_compute

    @property
    def effective_bw_bytes_per_s(self) -> float:
        """单卡有效 HBM 显存带宽（Bytes/s）= memory_bw_gb_s × 1e9 × utilization_bw。"""
        return self.memory_bw_gb_s * 1e9 * self.utilization_bw

    @property
    def ridge_point(self) -> float:
        """Roofline 有效拐点（FLOPs / Byte）= effective_flops / effective_bw。

        当算术强度高于 ridge_point 时，算子处于算力受限（compute-bound）区；
        低于 ridge_point 时，处于显存带宽受限（memory-bandwidth-bound）区。
        """
        return self.effective_flops_per_s / self.effective_bw_bytes_per_s


# ---------------------------------------------------------------------------
# 内置典型模型预设（参考公开架构规格，参数量取整便于手算核对）
# ---------------------------------------------------------------------------

# 经典 7B MHA（类似 Llama-2-7B）：32 层，32 Q 头 / 32 KV 头，FP16
# 单 token KV = 2 × 32 × 32 × 128 × 2 = 524,288 bytes = 512 KiB
CLASSIC_7B_MHA = ModelConfig(
    num_layers=32,
    hidden_size=4096,
    num_q_heads=32,
    num_kv_heads=32,
    head_dim=128,
    num_params_b=7.0,
    weight_bytes_per_param=2.0,
    kv_bytes_per_elem=2,
    name="Classic-7B (MHA 32/32, FP16)",
)

# Llama-3-8B 级 GQA（近似 8.0B 参数）：32 层，32 Q 头 / 8 KV 头（4:1 GQA），BF16
# 单 token KV = 2 × 32 × 8 × 128 × 2 = 131,072 bytes = 128 KiB（相比 MHA 缩小 4x）
LLAMA3_8B_GQA = ModelConfig(
    num_layers=32,
    hidden_size=4096,
    num_q_heads=32,
    num_kv_heads=8,
    head_dim=128,
    num_params_b=8.0,
    weight_bytes_per_param=2.0,
    kv_bytes_per_elem=2,
    name="Llama-3-8B (GQA 32/8, BF16)",
)

# Llama-3-70B 级 GQA（近似 70.0B 参数）：80 层，64 Q 头 / 8 KV 头（8:1 GQA），BF16
# 单 token KV = 2 × 80 × 8 × 128 × 2 = 327,680 bytes = 320 KiB
LLAMA3_70B_GQA = ModelConfig(
    num_layers=80,
    hidden_size=8192,
    num_q_heads=64,
    num_kv_heads=8,
    head_dim=128,
    num_params_b=70.0,
    weight_bytes_per_param=2.0,
    kv_bytes_per_elem=2,
    name="Llama-3-70B (GQA 64/8, BF16)",
)


# ---------------------------------------------------------------------------
# 内置 GPU 硬件预设（SXM 稠密 FP16/BF16 Tensor Core 规格）
# ---------------------------------------------------------------------------

# NVIDIA H100 80GB SXM：3350 GB/s HBM3，989 TFLOPS 稠密 FP16/BF16
# 有效拐点 ≈ 236.2 FLOPs/Byte（默认 MFU=0.60, MBU=0.75）
H100_80GB = GpuConfig(
    name="NVIDIA H100 80GB SXM",
    vram_gb=80.0,
    memory_bw_gb_s=3350.0,
    fp16_tflops=989.0,
    utilization_compute=0.6,
    utilization_bw=0.75,
)

# NVIDIA A100 80GB SXM：2039 GB/s HBM2e，312 TFLOPS 稠密 FP16/BF16
# 有效拐点 ≈ 122.4 FLOPs/Byte（默认 MFU=0.60, MBU=0.75）
A100_80GB = GpuConfig(
    name="NVIDIA A100 80GB SXM",
    vram_gb=80.0,
    memory_bw_gb_s=2039.0,
    fp16_tflops=312.0,
    utilization_compute=0.6,
    utilization_bw=0.75,
)

MODEL_PRESETS: Dict[str, ModelConfig] = {
    "classic-7b-mha": CLASSIC_7B_MHA,
    "llama3-8b-gqa": LLAMA3_8B_GQA,
    "llama3-70b-gqa": LLAMA3_70B_GQA,
}

GPU_PRESETS: Dict[str, GpuConfig] = {
    "h100-80gb": H100_80GB,
    "a100-80gb": A100_80GB,
}
