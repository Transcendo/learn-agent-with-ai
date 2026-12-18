"""离线 A/B 裁判评测审计看板（可直接运行，用于排障前后对比）。

运行：python3 demo.py
"""

from __future__ import annotations

from biased_judge import SimulatedJudge
from dataset import CALIBRATION_RECORDS, EVAL_RECORDS
from eval_pipeline import compute_win_rate, run_eval_pipeline, summarize_verdicts


def _fmt_pct(value) -> str:
    if value is None:
        return "N/A"
    return f"{value * 100:.1f}%"


def _fmt_float(value, signed: bool = False) -> str:
    if value is None:
        return "N/A"
    return f"{value:+.3f}" if signed else f"{value:.3f}"


def main() -> None:
    judge = SimulatedJudge()
    report = run_eval_pipeline(EVAL_RECORDS, CALIBRATION_RECORDS, judge=judge)

    counts = report["verdict_counts"]
    leakage = report["leakage"]
    vstats = report["verbosity_stats"]
    cal = report["calibration"]

    # 事后盲审人工真相（仅用于事故审计对照，绝不参与裁判推理）
    human_verdicts = [rec["human_verdict"] for rec in EVAL_RECORDS]
    human_summary = summarize_verdicts(human_verdicts)
    true_human_wr = compute_win_rate(human_verdicts)
    inflation_pp = (report["headline_win_rate"] - true_human_wr) * 100.0

    # 统计实际触发泄露捷径的样本数（来自 judge.call_log，帮排障者定位隐藏泄露）
    triggered_leak_items = sum(1 for item in report["item_results"] if item["leakage_triggered"])

    print("=" * 76)
    print("  LLM-as-a-Judge 离线 A/B 评测审计面板  (Candidate-V2 vs Baseline-V1)")
    print("=" * 76)
    print(f"  评测样本数 (evaluated / total) : {report['evaluated_count']} / {len(EVAL_RECORDS)}"
          f"  (过滤泄露: {report['excluded_leaked_count']})")
    print(f"  裁判总调用次数 (judge calls)   : {judge.call_count}")
    print(f"  Few-shot 示例 IDs              : {report['few_shot_ids']}")
    print(f"  检测到 Few-shot 泄露           : {leakage['leaked_count']} 条"
          f"  (ID 重叠: {len(leakage['id_overlap_ids'])} | 文本重叠: {len(leakage['text_overlap_ids'])}"
          f" | 实际触发记忆捷径: {triggered_leak_items})")
    swap_label = "已启用" if report["swap_enabled"] else "未启用"
    flip_count = sum(1 for item in report["item_results"] if item["position_flipped"])
    print(f"  双向位置交换 (A/B + B/A)       : {swap_label}"
          f"  (Position Flip Rate: {_fmt_pct(report['position_flip_rate'])}, {flip_count}/{report['evaluated_count']} 翻转判平)")
    anchored_label = "已启用" if report["rubric_anchored_rate"] == 1.0 else "未启用/不完整"
    print(f"  Rubric 锚定反冗长模式          : {_fmt_pct(report['rubric_anchored_rate'])}  ({anchored_label})")
    print("-" * 76)
    print(f"  [离线报告] Candidate-V2 胜率   : {_fmt_pct(report['headline_win_rate'])}"
          f"  (胜 {counts['candidate']} / 平 {counts['tie']} / 负 {counts['baseline']})")
    print(f"  [长度控制] 分层胜率            : {_fmt_pct(report['length_controlled_win_rate'])}"
          f"  (冗长组 {_fmt_pct(vstats['verbose_win_rate'])} [n={vstats['verbose_count']}]"
          f" | 常规组 {_fmt_pct(vstats['concise_win_rate'])} [n={vstats['concise_count']}])")
    if cal.get("audited"):
        print(f"  [人工校准] 一致率 / Kappa      : {_fmt_pct(cal['agreement_rate'])} / {_fmt_float(cal['cohen_kappa'])}"
              f"  (n={cal['n']} 留出校准集)")
        print(f"  [冗长偏差] Verbosity Delta     : {_fmt_float(cal['verbosity_bias_delta'], signed=True)}"
              f"  (Judge 选长 {_fmt_pct(cal['judge_longer_rate'])} vs Human 选长 {_fmt_pct(cal['human_longer_rate'])})")
    else:
        print("  [人工校准] 一致率 / Kappa      : 未运行校准 (N/A)")
        print("  [冗长偏差] Verbosity Delta     : N/A (未校准)")
    print(f"  [上线门禁] Gate Verdict        : {report['gate_decision']}"
          f"  (理由: {report['gate_reasons']})")
    print("-" * 76)
    print("  [事后人工金标对照 (Post-Mortem Reference — 仅审计展示，不参与裁判)]")
    print(f"  真实人工胜率 (24 条 eval)      : {_fmt_pct(true_human_wr)}"
          f"  (胜 {human_summary['candidate']} / 平 {human_summary['tie']} / 负 {human_summary['baseline']})")
    status_note = (
        "校准通过，成功拦截劣质版本！"
        if abs(inflation_pp) <= 5.0 and report["gate_decision"] == "BLOCK"
        else "严重失真，请排查 eval_pipeline.py！"
    )
    print(f"  离线胜率虚高偏差 (Report-True) : {inflation_pp:+.1f}pp  <-- {status_note}")
    print("=" * 76)


if __name__ == "__main__":
    main()
