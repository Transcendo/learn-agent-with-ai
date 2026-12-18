"""Replay the 12-turn Coding Agent session and inspect Prompt Cache telemetry.

Usage:
    python3 demo.py            # Show turn-by-turn cache hits, TTFT, and cost table
    python3 demo.py --diffs    # Also print exact token-level prefix divergence diagnostics
"""
from __future__ import annotations

import sys
from typing import List, Optional

from session_replay import replay_session


def main(argv: Optional[List[str]] = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    show_diffs = "--diffs" in args

    report = replay_session()

    print("=" * 98)
    print("  Coding Agent 12-Turn Session Replay — Prefix-KV Prompt Cache Telemetry")
    print("=" * 98)
    header = (
        f"{'Turn':>4} | {'Input Tok':>9} | {'Cached':>8} | {'Uncached':>8} | "
        f"{'Hit %':>6} | {'TTFT (ms)':>9} | {'Turn $':>8} | {'Cum $':>8} | {'First Diff Section':<18}"
    )
    print(header)
    print("-" * 98)

    cum_cost = 0.0
    for tm in report.turns:
        cum_cost += tm.input_cost_usd
        diff_label = tm.diff_section or "-"
        if tm.first_diff_token is not None:
            diff_label = f"{diff_label}@{tm.first_diff_token}"
        print(
            f"{tm.turn_number:>4} | {tm.total_input_tokens:>9,d} | "
            f"{tm.cached_tokens:>8,d} | {tm.uncached_tokens:>8,d} | "
            f"{tm.cache_hit_rate * 100:>5.1f}% | {tm.ttft_ms:>9.1f} | "
            f"${tm.input_cost_usd:>7.4f} | ${cum_cost:>7.4f} | {diff_label:<18}"
        )

    print("-" * 98)
    speedup = (
        report.uncached_turn12_ttft_ms / report.turn12_ttft_ms
        if report.turn12_ttft_ms > 0
        else 1.0
    )
    cost_factor = (
        report.uncached_baseline_cost_usd / report.total_cost_usd
        if report.total_cost_usd > 0
        else 1.0
    )
    print(
        f"Total Input Tokens : {report.total_input_tokens:,d} "
        f"(Cached: {report.total_cached_tokens:,d} | Uncached: {report.total_uncached_tokens:,d})"
    )
    print(f"Overall Cache Hit  : {report.overall_cache_hit_rate * 100:.1f}%  (SLO target: >= 80.0%)")
    print(
        f"Cumulative Cost    : ${report.total_cost_usd:.4f} vs Uncached ${report.uncached_baseline_cost_usd:.4f} "
        f"(Savings: {report.cost_savings_pct * 100:.1f}%, {cost_factor:.2f}x cheaper)"
    )
    print(
        f"TTFT Latency       : Avg {report.avg_ttft_ms:.1f} ms | Turn-12 {report.turn12_ttft_ms:.1f} ms "
        f"(vs Uncached {report.uncached_turn12_ttft_ms:.1f} ms, {speedup:.2f}x faster)"
    )

    if show_diffs or report.overall_cache_hit_rate < 0.80:
        print("\nPrefix Divergence Diagnostics (first 4 turns):")
        for tm in report.turns[:4]:
            print(f"  Turn {tm.turn_number:>2}: {tm.diff_detail}")

    if report.overall_cache_hit_rate >= 0.80 and report.cost_savings_pct >= 0.60:
        print("\n[OK] Prompt Cache SLO healthy — prefix reuse stabilized!")
    else:
        print(
            "\n[ALERT] Prompt Cache thrashing detected! Inspect `First Diff Section` above "
            "and run with `--diffs` or read `incident_log.txt`."
        )


if __name__ == "__main__":
    main()
