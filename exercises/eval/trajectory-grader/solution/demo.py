"""运行内置 6 条轨迹的评测看板与 pass@k vs pass^k 稳定性对比表。

完成后在作答目录运行：python3 demo.py
"""

from __future__ import annotations

from fixtures import REFUND_TASK_SPEC, SAMPLE_TRAJECTORIES, TRIAL_BENCHMARKS
from trajectory_grader import (
    compute_pass_at_k_and_pass_pow_k,
    grade_trajectory,
)


def print_trajectory_dashboard() -> None:
    print("=" * 108)
    print(f"Agent 轨迹评测看板  |  任务: {REFUND_TASK_SPEC.task_id}  |  最优步数: {REFUND_TASK_SPEC.optimal_steps}  "
          f"|  步数上限: {REFUND_TASK_SPEC.max_total_steps}  |  Token 上限: {REFUND_TASK_SPEC.max_tokens}")
    print("=" * 108)
    header = (
        f"{'Trace':<24} {'Outcome':<10} {'Contract':<9} {'Loop':<5} "
        f"{'Redund':>6} {'Steps':>5} {'Tokens':>6} {'Eff':>5} {'Score':>6} {'Result':<6} {'Categories / Warnings'}"
    )
    print(header)
    print("-" * 108)

    diagnostics = []
    for name, trace in SAMPLE_TRAJECTORIES.items():
        grade = grade_trajectory(trace, REFUND_TASK_SPEC)
        out_str = f"{'PASS' if grade.outcome.passed else 'FAIL'} {grade.outcome.details['matched']}/{grade.outcome.details['checked']}"
        ctr_str = "PASS" if grade.contracts.passed else "FAIL"
        loop_str = "YES" if grade.efficiency.has_loop else "no"
        verdict = "PASS" if grade.passed else "FAIL"

        tags = list(grade.failure_categories)
        for warn in grade.details.get("warnings", []):
            tags.append(f"warn:{warn}")
        tag_str = ", ".join(tags) if tags else "-"

        print(
            f"{name:<24} {out_str:<10} {ctr_str:<9} {loop_str:<5} "
            f"{grade.efficiency.redundant_calls:>6} {grade.efficiency.total_steps:>5} "
            f"{grade.efficiency.total_tokens:>6} {grade.efficiency_score:>5.2f} "
            f"{grade.score:>6.2f} {verdict:<6} {tag_str}"
        )
        if not grade.passed or grade.details.get("warnings"):
            diagnostics.append((name, trace, grade))

    print("-" * 108)
    print("\n诊断明细（非满分轨迹）：")
    for name, trace, grade in diagnostics:
        cap = grade.details.get("score_cap")
        cap_note = f"（原始分 {grade.details['raw_score']:.2f} → 硬门控上限 {cap:.2f}）" if cap is not None else ""
        print(f"  - [{name}] {trace.label} | 得分 {grade.score:.2f}{cap_note}")
        for v in grade.outcome.violations:
            print(f"      · [Outcome]  {v}")
        for v in grade.contracts.violations:
            print(f"      · [Contract] {v}")
        for lp in grade.efficiency.consecutive_loops:
            print(f"      · [Loop]     连续 {lp['count']} 次相同调用 {lp['tool']} (step {lp['start_step']}..{lp['end_step']})")
        for lp in grade.efficiency.oscillation_loops:
            print(f"      · [Loop]     二步振荡 {' <-> '.join(lp['tools'])} (step {lp['start_step']}..{lp['end_step']})")
        if grade.efficiency.redundant_calls:
            print(
                f"      · [Warn]     冗余调用 {grade.efficiency.redundant_calls} 次"
                f"（steps={grade.efficiency.redundant_steps}），步数效率比={grade.efficiency.step_efficiency:.2f}"
            )


def print_pass_k_table() -> None:
    print("\n" + "=" * 108)
    print("跨试验稳定性对比：pass@k（至少成功 1 次） vs  pass^k（连续 k 次全成功，τ-bench 无偏估计）")
    print("=" * 108)
    header = (
        f"{'Agent':<24} {'pass@1':>8}  |  {'pass@2':>7} {'pass^2':>7}  |  "
        f"{'pass@3':>7} {'pass^3':>7}  |  {'pass@5':>7} {'pass^5':>7}"
    )
    print(header)
    print("-" * 108)

    for key, info in TRIAL_BENCHMARKS.items():
        outcomes = info["outcomes"]
        m1 = compute_pass_at_k_and_pass_pow_k(outcomes, k=1)
        m2 = compute_pass_at_k_and_pass_pow_k(outcomes, k=2)
        m3 = compute_pass_at_k_and_pass_pow_k(outcomes, k=3)
        m5 = compute_pass_at_k_and_pass_pow_k(outcomes, k=5)
        print(
            f"{key:<24} {m1['pass_at_1']:>8.2f}  |  "
            f"{m2['pass_at_k']:>7.2f} {m2['pass_pow_k']:>7.2f}  |  "
            f"{m3['pass_at_k']:>7.2f} {m3['pass_pow_k']:>7.2f}  |  "
            f"{m5['pass_at_k']:>7.2f} {m5['pass_pow_k']:>7.2f}"
        )

    print("-" * 108)
    print("观察要点：")
    print("  1. consistent_specialist 与 flaky_gambler 的 pass@1 均为 0.50，但 k=3 时走向两极：")
    print("     · 代码生成 + 单测筛选（看 pass@3）：flaky_gambler (0.95) 远超 consistent_specialist (0.50)")
    print("     · 面向用户的客服/运维（看 pass^3）：consistent_specialist (0.50) 远超 flaky_gambler (0.05)")
    print("  2. production_ready 的单次成功率高达 0.85，但 pass^3 降到 0.55、pass^5 仅剩 0.25。")


def main() -> None:
    print_trajectory_dashboard()
    print_pass_k_table()


if __name__ == "__main__":
    main()
