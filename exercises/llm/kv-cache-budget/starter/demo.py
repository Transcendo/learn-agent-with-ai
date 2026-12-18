"""LLM 推理容量、Roofline 瓶颈与 Prompt Cache 成本预算演示。

运行：python3 demo.py（需要先完成 kv_budget.py）

打印四组核心量化对比：
(a) MHA vs GQA 的单 token 与长上下文 KV Cache 显存比例
(b) 4K / 32K / 128K 上下文长度下的最大并发 Batch Size（含 70B 单卡 OOM 与 TP 扩展）
(c) Prefill vs Decode（B=1 vs B=64 及超大 Batch）的 Roofline 算术强度与延迟
(d) Prompt Cache 命中率 0% vs 90% 的单请求成本对比
"""
from __future__ import annotations

import unicodedata

from kv_budget import (
    arithmetic_intensity,
    estimate_decode_tpot_ms,
    estimate_prefill_ttft_ms,
    estimate_request_cost_usd,
    kv_bytes_per_token,
    max_concurrent_batch,
    total_kv_cache_gb,
)
from specs import A100_80GB, CLASSIC_7B_MHA, H100_80GB, LLAMA3_8B_GQA, LLAMA3_70B_GQA


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1 for ch in text)


def _pad(text: str, width: int, align: str = "left") -> str:
    pad = max(0, width - _display_width(text))
    return (text + " " * pad) if align == "left" else (" " * pad + text)


def section(title: str) -> None:
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def print_mha_vs_gqa() -> None:
    section("(a) MHA vs GQA KV Cache 显存对比（单请求）")
    models = [CLASSIC_7B_MHA, LLAMA3_8B_GQA, LLAMA3_70B_GQA]
    print(
        f"{_pad('模型', 30)} {_pad('Q/KV 头', 8)} {_pad('KV/tok', 10, 'right')} "
        f"{_pad('4K KV', 10, 'right')} {_pad('32K KV', 10, 'right')} {_pad('128K KV', 10, 'right')}"
    )
    print("-" * 78)
    for m in models:
        kib = kv_bytes_per_token(m) / 1024.0
        kv_4k = total_kv_cache_gb(m, 1, 4096)
        kv_32k = total_kv_cache_gb(m, 1, 32768)
        kv_128k = total_kv_cache_gb(m, 1, 131072)
        heads = f"{m.num_q_heads}/{m.num_kv_heads}"
        print(
            f"{_pad(m.name, 30)} {_pad(heads, 8)} {_pad(f'{kib:.0f} KiB', 10, 'right')} "
            f"{_pad(f'{kv_4k:.2f} GiB', 10, 'right')} {_pad(f'{kv_32k:.2f} GiB', 10, 'right')} "
            f"{_pad(f'{kv_128k:.2f} GiB', 10, 'right')}"
        )

    ratio = kv_bytes_per_token(CLASSIC_7B_MHA) / kv_bytes_per_token(LLAMA3_8B_GQA)
    print(
        f"\n结论：同样 32 层、hidden=4096、head_dim=128，MHA(32/32) 的 KV Cache 是 "
        f"GQA(32/8) 的 {ratio:.2f}x（精确等于 num_q_heads / num_kv_heads = 32 / 8）。"
    )


def print_max_batch_table() -> None:
    section("(b) 不同上下文长度（4K / 32K / 128K）下的最大并发 Batch Size（H100 80GB）")
    configs = [
        (CLASSIC_7B_MHA, 1),
        (LLAMA3_8B_GQA, 1),
        (LLAMA3_70B_GQA, 1),
        (LLAMA3_70B_GQA, 2),
        (LLAMA3_70B_GQA, 4),
    ]
    print(
        f"{_pad('模型', 30)} {_pad('TP', 4, 'right')} {_pad('4K 最大并发', 13, 'right')} "
        f"{_pad('32K 最大并发', 14, 'right')} {_pad('128K 最大并发', 14, 'right')}"
    )
    print("-" * 78)
    for model, tp in configs:
        b4 = max_concurrent_batch(model, H100_80GB, seq_len=4096, tp_size=tp)
        b32 = max_concurrent_batch(model, H100_80GB, seq_len=32768, tp_size=tp)
        b128 = max_concurrent_batch(model, H100_80GB, seq_len=131072, tp_size=tp)
        print(
            f"{_pad(model.name, 30)} {_pad(str(tp), 4, 'right')} {_pad(str(b4), 13, 'right')} "
            f"{_pad(str(b32), 14, 'right')} {_pad(str(b128), 14, 'right')}"
        )

    print(
        "\n结论：1) Llama-3-8B 参数比 Classic-7B 多，但凭借 4:1 GQA 在 4K 下并发高近 4 倍；\n"
        "      2) 70B BF16 权重约 130.4 GiB，单卡 TP=1 直接 OOM（最大并发 0），\n"
        "         TP=2→4 后单卡权重减半且可用 KV 池大幅释放，并发呈超线性跃升。"
    )


def print_roofline_analysis() -> None:
    section("(c) Roofline 算术强度：Prefill vs Decode（Llama-3-8B @ H100 80GB）")
    gpu = H100_80GB
    model = LLAMA3_8B_GQA
    print(
        f"H100 有效算力: {gpu.effective_flops_per_s / 1e12:.1f} TFLOPS | "
        f"有效带宽: {gpu.effective_bw_bytes_per_s / 1e9:.1f} GB/s | "
        f"有效拐点 Ridge Point: {gpu.ridge_point:.1f} FLOPs/Byte"
    )
    print(f"（对比：A100 80GB 有效拐点 = {A100_80GB.ridge_point:.1f} FLOPs/Byte）\n")

    cases = [
        ("Prefill (S=4096, B=1)", "prefill", 4096, 1),
        ("Prefill (S=32,   B=1, 短提示)", "prefill", 32, 1),
        ("Decode  (S=4096, B=1)", "decode", 4096, 1),
        ("Decode  (S=4096, B=64)", "decode", 4096, 64),
        ("Decode  (S=128,  B=512, 翻过拐点)", "decode", 128, 512),
    ]
    print(
        f"{_pad('工作负载', 34)} {_pad('AI (FLOPs/B)', 12, 'right')} "
        f"{_pad('瓶颈判定', 14)} {_pad('延迟 (ms)', 10, 'right')} {_pad('吞吐 (tok/s)', 12, 'right')}"
    )
    print("-" * 78)
    for label, phase, seq_len, batch in cases:
        ai = arithmetic_intensity(model, batch_size=batch, seq_len=seq_len, phase=phase)
        regime = "Compute-bound" if ai >= gpu.ridge_point else "Memory-bound"
        if phase == "prefill":
            latency_ms = estimate_prefill_ttft_ms(model, gpu, prompt_len=seq_len, batch_size=batch)
            throughput = (batch * seq_len) / (latency_ms / 1000.0)
        else:
            latency_ms = estimate_decode_tpot_ms(model, gpu, context_len=seq_len, batch_size=batch)
            throughput = batch / (latency_ms / 1000.0)
        print(
            f"{_pad(label, 34)} {_pad(f'{ai:.2f}', 12, 'right')} "
            f"{_pad(regime, 14)} {_pad(f'{latency_ms:.2f}', 10, 'right')} "
            f"{_pad(f'{throughput:.1f}', 12, 'right')}"
        )

    print(
        "\n结论：1) 正常长度 Prefill 的 AI 远高于 236.2 FLOPs/Byte，受算力限制；\n"
        "      2) Decode B=1 时 AI 仅 ~1.10 FLOPs/Byte，严重受显存带宽限制；\n"
        "      3) B=1→64 让 Decode 吞吐提升 ~21x，代价是单请求 TPOT 从 6.58ms 升至 20.04ms；\n"
        "      4) 短上下文 (S=128) + 超大 Batch (B=512) 下 AI 达 334.5，切换为算力受限！"
    )


def print_prompt_cache_cost() -> None:
    section("(d) Prompt Cache 成本对比（0% vs 90% 命中率，缓存读取 0.1x 计费）")
    input_price = 3.0   # USD / 1M input tokens
    output_price = 15.0  # USD / 1M output tokens
    scenarios = [
        ("典型 Agent 工具调用（20K 入 / 500 出）", 20_000, 500),
        ("长报告生成（20K 入 / 2K 出）", 20_000, 2_000),
    ]
    print(f"单价假设：输入 ${input_price:.2f}/1M tokens，输出 ${output_price:.2f}/1M tokens，缓存读取 0.1x（1 折）\n")
    print(
        f"{_pad('场景', 42)} {_pad('0% 命中', 12, 'right')} "
        f"{_pad('90% 命中', 12, 'right')} {_pad('单次节省', 10, 'right')}"
    )
    print("-" * 78)
    for name, prompt_tok, out_tok in scenarios:
        c0 = estimate_request_cost_usd(prompt_tok, out_tok, input_price, output_price, cache_hit_ratio=0.0)
        c90 = estimate_request_cost_usd(prompt_tok, out_tok, input_price, output_price, cache_hit_ratio=0.9)
        savings_pct = (1.0 - c90 / c0) * 100.0
        print(
            f"{_pad(name, 42)} {_pad(f'${c0:.4f}', 12, 'right')} "
            f"{_pad(f'${c90:.4f}', 12, 'right')} {_pad(f'{savings_pct:.1f}%', 10, 'right')}"
        )

    print(
        "\n结论：输入占比高的 Agent 场景下，90% Prompt Cache 命中可直接省掉 72.0% 总成本；\n"
        "      但当输出较长时，单价更高的输出 token 会成为剩余账单的大头。"
    )


def main() -> None:
    print_mha_vs_gqa()
    print_max_batch_table()
    print_roofline_analysis()
    print_prompt_cache_cost()


if __name__ == "__main__":
    main()
