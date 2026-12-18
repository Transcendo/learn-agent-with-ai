"""ex.llm.kv-cache-budget 的验收测试（18 个用例）。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""
from __future__ import annotations

import unittest

from kv_budget import (
    arithmetic_intensity,
    estimate_decode_tpot_ms,
    estimate_prefill_ttft_ms,
    estimate_request_cost_usd,
    kv_bytes_per_token,
    max_concurrent_batch,
    total_kv_cache_gb,
)
from specs import (
    A100_80GB,
    CLASSIC_7B_MHA,
    H100_80GB,
    LLAMA3_8B_GQA,
    LLAMA3_70B_GQA,
    GpuConfig,
    ModelConfig,
)


class TestKvCacheSizing(unittest.TestCase):
    def test_kv_bytes_per_token_exact_formula(self):
        # 2 * 32 * 8 * 128 * 2 = 131,072 bytes (128 KiB)
        self.assertEqual(kv_bytes_per_token(LLAMA3_8B_GQA), 131_072)
        self.assertIsInstance(kv_bytes_per_token(LLAMA3_8B_GQA), int)
        # 2 * 32 * 32 * 128 * 2 = 524,288 bytes (512 KiB)
        self.assertEqual(kv_bytes_per_token(CLASSIC_7B_MHA), 524_288)
        # 2 * 80 * 8 * 128 * 2 = 327,680 bytes (320 KiB)
        self.assertEqual(kv_bytes_per_token(LLAMA3_70B_GQA), 327_680)

        # 自定义 FP8 KV Cache 模型（防硬编码）
        fp8_model = ModelConfig(
            num_layers=24,
            hidden_size=2048,
            num_q_heads=16,
            num_kv_heads=4,
            head_dim=128,
            num_params_b=3.0,
            weight_bytes_per_param=2.0,
            kv_bytes_per_elem=1,
        )
        self.assertEqual(kv_bytes_per_token(fp8_model), 2 * 24 * 4 * 128 * 1)

    def test_gqa_vs_mha_exact_ratio(self):
        # 相同层数、head_dim、精度下，MHA / GQA 的 KV 字节数之比必须精确等于 num_q_heads / num_kv_heads
        ratio_4x = kv_bytes_per_token(CLASSIC_7B_MHA) / kv_bytes_per_token(LLAMA3_8B_GQA)
        self.assertAlmostEqual(
            ratio_4x,
            LLAMA3_8B_GQA.num_q_heads / LLAMA3_8B_GQA.num_kv_heads,
            places=12,
            msg="GQA(32/8) 相比 MHA(32/32) 的 KV 压缩比应精确为 4.0",
        )

        # 额外验证 8:1 GQA 与 64:1 MQA
        mha_64 = ModelConfig(80, 8192, 64, 64, 128, 70.0)
        mqa_64 = ModelConfig(80, 8192, 64, 1, 128, 70.0)
        self.assertAlmostEqual(
            kv_bytes_per_token(mha_64) / kv_bytes_per_token(LLAMA3_70B_GQA),
            64 / 8,
            places=12,
        )
        self.assertAlmostEqual(
            kv_bytes_per_token(mha_64) / kv_bytes_per_token(mqa_64),
            64.0,
            places=12,
        )

    def test_total_kv_cache_gb_exact_gib_conversion(self):
        # Llama-3-8B: 131,072 bytes/tok * 8192 tokens = 1,073,741,824 bytes = 精确 1.0 GiB
        self.assertAlmostEqual(
            total_kv_cache_gb(LLAMA3_8B_GQA, batch_size=1, seq_len=8192),
            1.0,
            places=12,
            msg="应按 GiB（1024**3）换算，而非十进制 1e9",
        )
        # 线性缩放检查：batch=16, seq=4096 -> 16 * 0.5 = 8.0 GiB
        self.assertAlmostEqual(
            total_kv_cache_gb(LLAMA3_8B_GQA, batch_size=16, seq_len=4096),
            8.0,
            places=12,
        )
        # 零边界
        self.assertEqual(total_kv_cache_gb(LLAMA3_8B_GQA, batch_size=0, seq_len=4096), 0.0)
        self.assertEqual(total_kv_cache_gb(LLAMA3_8B_GQA, batch_size=4, seq_len=0), 0.0)

    def test_total_kv_cache_gb_rejects_negative(self):
        with self.assertRaises(ValueError):
            total_kv_cache_gb(LLAMA3_8B_GQA, batch_size=-1, seq_len=1024)
        with self.assertRaises(ValueError):
            total_kv_cache_gb(LLAMA3_8B_GQA, batch_size=1, seq_len=-10)


class TestMaxConcurrentBatch(unittest.TestCase):
    def test_max_batch_exact_calculation_and_context_scaling(self):
        # Llama-3-8B @ 1x H100-80GB:
        # usable = 72.0 GiB, weights = 16e9 / 1024^3 = 14.901161 GiB, overhead = 2.0 GiB
        # avail_kv = 55.098839 GiB; 4K=0.5 GiB -> 110, 32K=4.0 GiB -> 13, 128K=16.0 GiB -> 3
        self.assertEqual(max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=4096), 110)
        self.assertEqual(max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=32768), 13)
        self.assertEqual(max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=131072), 3)

        # Classic-7B MHA @ 1x H100-80GB: 4K=2.0 GiB -> 28, 32K=16.0 GiB -> 3, 128K=64.0 GiB -> 0
        self.assertEqual(max_concurrent_batch(CLASSIC_7B_MHA, H100_80GB, seq_len=4096), 28)
        self.assertEqual(max_concurrent_batch(CLASSIC_7B_MHA, H100_80GB, seq_len=32768), 3)
        self.assertEqual(max_concurrent_batch(CLASSIC_7B_MHA, H100_80GB, seq_len=131072), 0)

    def test_oom_when_weights_and_overhead_exceed_usable_vram(self):
        # 70B BF16 权重约 130.4 GiB，远超单卡 H100 72 GiB 可用显存，必须返回 0 而非负数
        self.assertEqual(
            max_concurrent_batch(LLAMA3_70B_GQA, H100_80GB, seq_len=4096, tp_size=1),
            0,
            "权重超出单卡可用显存时应返回 0，不能返回负数",
        )
        # 权重本身装得下，但加上 activation_overhead_gb 后超出可用显存 -> 同样返回 0
        small_gpu = GpuConfig(name="Tiny-16GB", vram_gb=16.0, memory_bw_gb_s=500.0, fp16_tflops=100.0)
        # usable = 14.4 GiB, Llama-3-8B weights = 14.90 GiB > 14.4 -> 0
        self.assertEqual(max_concurrent_batch(LLAMA3_8B_GQA, small_gpu, seq_len=1024), 0)
        # usable = 16.0 GiB (util=1.0), weights = 14.90 GiB, overhead = 2.0 GiB -> 16 - 14.9 - 2 < 0 -> 0
        self.assertEqual(
            max_concurrent_batch(
                LLAMA3_8B_GQA, small_gpu, seq_len=1024, activation_overhead_gb=2.0, vram_utilization=1.0
            ),
            0,
        )

    def test_tp_scaling_unlocks_and_multiplies_concurrency(self):
        # Llama-3-70B @ H100-80GB, seq_len=4096 (1.25 GiB/req):
        # TP=1 -> 0 (OOM), TP=2 -> 7, TP=4 -> 119
        b_tp1 = max_concurrent_batch(LLAMA3_70B_GQA, H100_80GB, seq_len=4096, tp_size=1)
        b_tp2 = max_concurrent_batch(LLAMA3_70B_GQA, H100_80GB, seq_len=4096, tp_size=2)
        b_tp4 = max_concurrent_batch(LLAMA3_70B_GQA, H100_80GB, seq_len=4096, tp_size=4)
        self.assertEqual(b_tp1, 0)
        self.assertEqual(b_tp2, 7)
        self.assertEqual(b_tp4, 119)
        self.assertGreater(
            b_tp4,
            2 * b_tp2,
            "TP 从 2 增至 4 时，固定权重被进一步分摊，可用 KV 池呈超线性增长",
        )

    def test_weight_quantization_frees_kv_headroom(self):
        # 70B INT4 权重量化（0.5 bytes/param）：单卡权重降至 32.60 GiB，1 张 H100 即可部署！
        llama70b_int4 = ModelConfig(
            num_layers=80,
            hidden_size=8192,
            num_q_heads=64,
            num_kv_heads=8,
            head_dim=128,
            num_params_b=70.0,
            weight_bytes_per_param=0.5,
            kv_bytes_per_elem=2,
        )
        # avail_kv = 72.0 - (70e9 * 0.5 / 1024^3) - 2.0 = 37.4037 GiB; 4K=1.25 GiB -> 29
        self.assertEqual(max_concurrent_batch(llama70b_int4, H100_80GB, seq_len=4096, tp_size=1), 29)

    def test_max_batch_validates_arguments(self):
        with self.assertRaises(ValueError):
            max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=0)
        with self.assertRaises(ValueError):
            max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=4096, tp_size=0)
        with self.assertRaises(ValueError):
            max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=4096, activation_overhead_gb=-1.0)
        with self.assertRaises(ValueError):
            max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=4096, vram_utilization=0.0)
        with self.assertRaises(ValueError):
            max_concurrent_batch(LLAMA3_8B_GQA, H100_80GB, seq_len=4096, vram_utilization=1.2)


class TestRooflineAndLatency(unittest.TestCase):
    def test_arithmetic_intensity_prefill_vs_decode_and_ridge_point(self):
        ai_prefill = arithmetic_intensity(LLAMA3_8B_GQA, batch_size=1, seq_len=4096, phase="prefill")
        ai_decode = arithmetic_intensity(LLAMA3_8B_GQA, batch_size=1, seq_len=4096, phase="decode")

        # 手算核对：
        # weight_bytes = 16e9, kv_bytes = 131072 * 4096 = 536,870,912 -> total_bytes = 16,536,870,912
        total_bytes = 16e9 + 131_072 * 4096
        expected_prefill_flops = 2.0 * 8e9 * 4096 + 4.0 * 32 * (4096 ** 2) * 4096
        expected_decode_flops = 2.0 * 8e9 + 4.0 * 32 * 4096 * 4096

        self.assertAlmostEqual(ai_prefill, expected_prefill_flops / total_bytes, places=6)
        self.assertAlmostEqual(ai_decode, expected_decode_flops / total_bytes, places=6)
        self.assertGreater(ai_prefill, H100_80GB.ridge_point, "4K Prefill 算术强度应远高于 H100 拐点")
        self.assertLess(ai_decode, H100_80GB.ridge_point, "B=1 Decode 算术强度应远低于 H100 拐点")

        with self.assertRaises(ValueError):
            arithmetic_intensity(LLAMA3_8B_GQA, batch_size=1, seq_len=4096, phase="unknown")
        with self.assertRaises(ValueError):
            arithmetic_intensity(LLAMA3_8B_GQA, batch_size=0, seq_len=4096, phase="decode")

    def test_prefill_ttft_exact_compute_bound_and_quadratic_attention(self):
        # 4K Prefill @ 1x H100 处于算力受限区
        ttft_4k = estimate_prefill_ttft_ms(LLAMA3_8B_GQA, H100_80GB, prompt_len=4096, batch_size=1)
        expected_flops_4k = 2.0 * 8e9 * 4096 + 4.0 * 32 * (4096 ** 2) * 4096
        expected_ms_4k = (expected_flops_4k / H100_80GB.effective_flops_per_s) * 1000.0
        self.assertAlmostEqual(ttft_4k, expected_ms_4k, places=6)

        # 序列长度放大 8 倍（4K -> 32K），由于 4*L*S^2*H 二次项存在，TTFT 增幅必须严格大于 8 倍
        ttft_32k = estimate_prefill_ttft_ms(LLAMA3_8B_GQA, H100_80GB, prompt_len=32768, batch_size=1)
        self.assertGreater(
            ttft_32k / ttft_4k,
            8.0,
            "注意力计算含 S^2 二次项，长度 8 倍时 Prefill TTFT 应超过 8 倍增长",
        )

    def test_prefill_respects_memory_bandwidth_floor_for_tiny_prompt(self):
        # prompt_len=16 时算术强度 (~16 FLOPs/B) 远低于 H100 拐点 (236.2)，
        # Roofline 必须取显存带宽下限 mem_time，而非过小的 compute_time！
        ttft_tiny = estimate_prefill_ttft_ms(LLAMA3_8B_GQA, H100_80GB, prompt_len=16, batch_size=1)
        total_bytes = 16e9 + 131_072 * 16
        expected_mem_ms = (total_bytes / H100_80GB.effective_bw_bytes_per_s) * 1000.0
        compute_only_ms = (
            (2.0 * 8e9 * 16 + 4.0 * 32 * (16 ** 2) * 4096) / H100_80GB.effective_flops_per_s * 1000.0
        )
        self.assertGreater(expected_mem_ms, compute_only_ms)
        self.assertAlmostEqual(
            ttft_tiny,
            expected_mem_ms,
            places=6,
            msg="极短 prompt 的 Prefill 必须受 HBM 读权重带宽下限约束（max(compute_time, mem_time)）",
        )

    def test_decode_tpot_exact_memory_bound_at_small_batch(self):
        # B=1, context=4096 @ H100: 完全受带宽限制
        tpot_b1 = estimate_decode_tpot_ms(LLAMA3_8B_GQA, H100_80GB, context_len=4096, batch_size=1)
        bytes_b1 = 16e9 + 131_072 * 1 * 4096
        expected_b1_ms = (bytes_b1 / H100_80GB.effective_bw_bytes_per_s) * 1000.0
        self.assertAlmostEqual(tpot_b1, expected_b1_ms, places=6)

        # B=64, context=4096 @ H100: TPOT 约上升 3 倍，但总吞吐大幅提高
        tpot_b64 = estimate_decode_tpot_ms(LLAMA3_8B_GQA, H100_80GB, context_len=4096, batch_size=64)
        bytes_b64 = 16e9 + 131_072 * 64 * 4096
        expected_b64_ms = (bytes_b64 / H100_80GB.effective_bw_bytes_per_s) * 1000.0
        self.assertAlmostEqual(tpot_b64, expected_b64_ms, places=6)

        tps_b1 = 1.0 / (tpot_b1 / 1000.0)
        tps_b64 = 64.0 / (tpot_b64 / 1000.0)
        self.assertGreater(tpot_b64, tpot_b1)
        self.assertGreater(tps_b64 / tps_b1, 15.0, "增大 batch 分摊权重读取，Decode 总吞吐应大幅跃升")

    def test_decode_roofline_switches_to_compute_bound_at_huge_batch(self):
        # 短上下文（context_len=128）下：
        # B=1 处于显存带宽受限区（AI << ridge_point）；
        # B=512 跨过 H100 拐点（AI ≈ 334.5 > 236.2），Roofline 切换为算力受限区！
        ai_small = arithmetic_intensity(LLAMA3_8B_GQA, batch_size=1, seq_len=128, phase="decode")
        ai_huge = arithmetic_intensity(LLAMA3_8B_GQA, batch_size=512, seq_len=128, phase="decode")
        self.assertLess(ai_small, H100_80GB.ridge_point)
        self.assertGreater(ai_huge, H100_80GB.ridge_point)

        tpot_huge = estimate_decode_tpot_ms(LLAMA3_8B_GQA, H100_80GB, context_len=128, batch_size=512)
        flops_huge = 2.0 * 8e9 * 512 + 4.0 * 32 * 512 * 128 * 4096
        bytes_huge = 16e9 + 131_072 * 512 * 128
        compute_ms = (flops_huge / H100_80GB.effective_flops_per_s) * 1000.0
        mem_ms = (bytes_huge / H100_80GB.effective_bw_bytes_per_s) * 1000.0
        self.assertGreater(compute_ms, mem_ms)
        self.assertAlmostEqual(
            tpot_huge,
            compute_ms,
            places=6,
            msg="当超大 batch 让 Decode 跨过拐点时，TPOT 必须切换由 compute_time 主导",
        )

    def test_latency_tp_scaling_and_validation(self):
        # 理想 TP=4 应将 Prefill TTFT 与 Decode TPOT 精确降至 TP=1 的 1/4
        ttft_1 = estimate_prefill_ttft_ms(LLAMA3_70B_GQA, A100_80GB, prompt_len=2048, batch_size=2, tp_size=1)
        ttft_4 = estimate_prefill_ttft_ms(LLAMA3_70B_GQA, A100_80GB, prompt_len=2048, batch_size=2, tp_size=4)
        self.assertAlmostEqual(ttft_1 / ttft_4, 4.0, places=9)

        tpot_1 = estimate_decode_tpot_ms(LLAMA3_70B_GQA, A100_80GB, context_len=4096, batch_size=8, tp_size=1)
        tpot_4 = estimate_decode_tpot_ms(LLAMA3_70B_GQA, A100_80GB, context_len=4096, batch_size=8, tp_size=4)
        self.assertAlmostEqual(tpot_1 / tpot_4, 4.0, places=9)

        with self.assertRaises(ValueError):
            estimate_prefill_ttft_ms(LLAMA3_8B_GQA, H100_80GB, prompt_len=0)
        with self.assertRaises(ValueError):
            estimate_decode_tpot_ms(LLAMA3_8B_GQA, H100_80GB, context_len=1024, tp_size=0)


class TestPromptCacheCost(unittest.TestCase):
    def test_request_cost_without_cache(self):
        # 20,000 input @ $3/M = $0.06, 500 output @ $15/M = $0.0075 -> $0.0675
        cost = estimate_request_cost_usd(
            prompt_tokens=20_000,
            output_tokens=500,
            input_price_per_m=3.0,
            output_price_per_m=15.0,
            cache_hit_ratio=0.0,
        )
        self.assertAlmostEqual(cost, 0.0675, places=10)
        self.assertEqual(estimate_request_cost_usd(0, 0, 3.0, 15.0), 0.0)

    def test_request_cost_with_prompt_cache_discount(self):
        # 90% 命中，缓存读取按 0.1x（1 折）计费：
        # effective input = 2000 + 18000 * 0.1 = 3800 tokens -> $0.0114; output = $0.0075 -> $0.0189
        cost_90 = estimate_request_cost_usd(
            prompt_tokens=20_000,
            output_tokens=500,
            input_price_per_m=3.0,
            output_price_per_m=15.0,
            cache_hit_ratio=0.9,
            cached_input_discount=0.1,
        )
        self.assertAlmostEqual(cost_90, 0.0189, places=10)

        # 100% 命中且无输出时，费用精确等于无缓存输入的 0.1x
        full_uncached = estimate_request_cost_usd(100_000, 0, 5.0, 20.0, cache_hit_ratio=0.0)
        full_cached = estimate_request_cost_usd(
            100_000, 0, 5.0, 20.0, cache_hit_ratio=1.0, cached_input_discount=0.1
        )
        self.assertAlmostEqual(full_cached, full_uncached * 0.1, places=10)

        # 自定义折扣系数 0.25（防硬编码 0.1）：50% 命中 -> effective = 0.5 + 0.5*0.25 = 0.625
        custom_cached = estimate_request_cost_usd(
            1_000_000, 0, 4.0, 16.0, cache_hit_ratio=0.5, cached_input_discount=0.25
        )
        self.assertAlmostEqual(custom_cached, 2.5, places=10)

    def test_request_cost_validates_inputs(self):
        with self.assertRaises(ValueError):
            estimate_request_cost_usd(-1, 100, 3.0, 15.0)
        with self.assertRaises(ValueError):
            estimate_request_cost_usd(100, -1, 3.0, 15.0)
        with self.assertRaises(ValueError):
            estimate_request_cost_usd(100, 100, -3.0, 15.0)
        with self.assertRaises(ValueError):
            estimate_request_cost_usd(100, 100, 3.0, 15.0, cache_hit_ratio=1.1)
        with self.assertRaises(ValueError):
            estimate_request_cost_usd(100, 100, 3.0, 15.0, cache_hit_ratio=-0.1)
        with self.assertRaises(ValueError):
            estimate_request_cost_usd(100, 100, 3.0, 15.0, cached_input_discount=1.5)


if __name__ == "__main__":
    unittest.main()
