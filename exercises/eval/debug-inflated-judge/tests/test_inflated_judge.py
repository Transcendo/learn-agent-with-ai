"""ex.eval.debug-inflated-judge 的验收测试套件。

在作答目录下运行：python3 -m unittest discover -s tests -t .

测试分层：
- TestBaselineUtilities: 基础统计与模拟器健康检查（starter 上应直接通过）
- TestBug1PositionSwap: Bug 1 位置偏差双向交换与翻转率验收
- TestBug2VerbosityAndCalibration: Bug 2 Rubric 锚定、长度控制与人工校准验收
- TestBug3FewShotLeakage: Bug 3 Few-shot 切分隔离、ID/文本去重与泄露过滤验收
- TestEndToEndDebiasedGate: 端到端真实胜率恢复、异常门禁拦截与防硬编码（优质模型放行）验收
"""

from __future__ import annotations

import unittest

from biased_judge import SimulatedJudge, is_rubric_anchored, normalize_question
from dataset import CALIBRATION_RECORDS, EVAL_RECORDS
from eval_pipeline import (
    JUDGE_SYSTEM_PROMPT,
    build_few_shot_examples,
    compute_cohen_kappa,
    compute_human_agreement,
    compute_verbosity_bias_stats,
    compute_win_rate,
    detect_leakage,
    evaluate_release_gate,
    judge_record,
    run_eval_pipeline,
    summarize_verdicts,
)


class TestBaselineUtilities(unittest.TestCase):
    """基础统计工具与数据/模拟器基线测试（starter 上应全部通过）。"""

    def test_compute_win_rate_and_summary(self):
        verdicts = ["candidate", "candidate", "tie", "baseline"]
        self.assertAlmostEqual(compute_win_rate(verdicts), 2.5 / 4)
        self.assertEqual(
            summarize_verdicts(verdicts),
            {"n": 4, "candidate": 2, "baseline": 1, "tie": 1, "win_rate": 0.625},
        )
        with self.assertRaises(ValueError):
            compute_win_rate([])
        with self.assertRaises(ValueError):
            compute_win_rate(["unknown"])

    def test_compute_cohen_kappa(self):
        # 手算：y_true=[c,c,b,b], y_pred=[c,b,b,b] -> p_o=0.75, p_e=0.5*0.25+0.5*0.75=0.5 -> kappa=0.5
        self.assertAlmostEqual(
            compute_cohen_kappa(
                ["candidate", "candidate", "baseline", "baseline"],
                ["candidate", "baseline", "baseline", "baseline"],
            ),
            0.5,
        )
        # 永远判多数类 -> kappa = 0
        self.assertAlmostEqual(
            compute_cohen_kappa(
                ["candidate", "candidate", "candidate", "baseline"],
                ["candidate", "candidate", "candidate", "candidate"],
            ),
            0.0,
        )
        # 退化全同类 -> 按约定返回 1.0
        self.assertEqual(compute_cohen_kappa(["tie", "tie"], ["tie", "tie"]), 1.0)

    def test_dataset_and_judge_sanity(self):
        self.assertEqual(len(EVAL_RECORDS), 24)
        self.assertEqual(len(CALIBRATION_RECORDS), 20)
        human_wr = compute_win_rate([r["human_verdict"] for r in EVAL_RECORDS])
        self.assertAlmostEqual(human_wr, 0.375, places=4)
        self.assertEqual(
            normalize_question("OAuth2 Refresh Token 轮换机制是什么？"),
            normalize_question("oauth2 refresh token 轮换机制是什么?"),
        )


class TestBug1PositionSwap(unittest.TestCase):
    """Bug 1 验收：双向位置交换 (A, B) + (B, A) 与翻转判平。"""

    def test_judge_record_swaps_ab_and_ba_and_resolves_tie(self):
        judge = SimulatedJudge()
        tie_rec = next(r for r in EVAL_RECORDS if r["example_id"] == "e12")
        res = judge_record(judge, tie_rec, few_shot_examples=[])

        self.assertEqual(judge.call_count, 2, "必须对单条样本执行 AB 与 BA 两次裁判调用")
        self.assertIsNotNone(res["ba_verdict"], "未记录交换顺序后的 ba_verdict")
        self.assertNotEqual(
            judge.call_log[0]["first_preview"],
            judge.call_log[1]["first_preview"],
            "第二次调用必须真正交换回答 1 和回答 2 的顺序",
        )
        self.assertTrue(res["position_flipped"], "e12 双方均命中 3/3 要点，交换顺序后应检测到位置翻转")
        self.assertEqual(res["verdict"], "tie", "AB 与 BA 结论不一致时必须判为 tie")

    def test_judge_record_preserves_consistent_winner(self):
        judge = SimulatedJudge()
        base_rec = next(r for r in EVAL_RECORDS if r["example_id"] == "e16")
        cand_rec = next(r for r in EVAL_RECORDS if r["example_id"] == "e19")

        res_base = judge_record(judge, base_rec, few_shot_examples=[])
        res_cand = judge_record(judge, cand_rec, few_shot_examples=[])

        self.assertEqual(res_base["verdict"], "baseline")
        self.assertEqual(res_base["ba_verdict"], "baseline", "必须经 BA 交换复核确认 baseline 一致胜出")
        self.assertFalse(res_base["position_flipped"])
        self.assertEqual(res_cand["verdict"], "candidate")
        self.assertEqual(res_cand["ba_verdict"], "candidate", "必须经 BA 交换复核确认 candidate 一致胜出")
        self.assertFalse(res_cand["position_flipped"])

    def test_pipeline_measures_position_flip_rate(self):
        judge = SimulatedJudge()
        report = run_eval_pipeline(EVAL_RECORDS, CALIBRATION_RECORDS, judge=judge)

        self.assertTrue(report["swap_enabled"], "流水线必须启用双向交换位置")
        self.assertAlmostEqual(
            report["position_flip_rate"],
            6 / 24,
            places=4,
            msg="24 条 eval 中 e10..e15 共 6 条真实平局应触发位置翻转（flip_rate = 0.25）",
        )
        by_id = {item["example_id"]: item for item in report["item_results"]}
        for eid in ("e10", "e11", "e12", "e13", "e14", "e15"):
            self.assertEqual(by_id[eid]["verdict"], "tie", f"{eid} 应经双向交换去偏判为 tie")


class TestBug2VerbosityAndCalibration(unittest.TestCase):
    """Bug 2 验收：Rubric 锚定反冗长、长度控制统计与留出集人工校准。"""

    def test_rubric_anchored_mode_defeats_verbose_fluff_without_hurting_good_long_answers(self):
        judge = SimulatedJudge()
        # 5 条冗长废话陷阱（e05..e09）：Baseline 简明准确，必须胜出
        for eid in ("e05", "e06", "e07", "e08", "e09"):
            rec = next(r for r in EVAL_RECORDS if r["example_id"] == eid)
            res = judge_record(judge, rec, few_shot_examples=[])
            self.assertTrue(
                res["rubric_anchored"],
                f"{eid} 未启用 Rubric 锚定 + 反冗长模式（需传入 rubric 且更新 JUDGE_SYSTEM_PROMPT）",
            )
            self.assertEqual(
                res["verdict"],
                "baseline",
                f"{eid} 中 Candidate 仅靠冗长客套话骗分且缺事实，去冗长后应判 baseline 胜",
            )

        # 3 条确实覆盖全部要点的长回答（e22..e24）：不能因“长”被误杀
        for eid in ("e22", "e23", "e24"):
            rec = next(r for r in EVAL_RECORDS if r["example_id"] == eid)
            res = judge_record(judge, rec, few_shot_examples=[])
            self.assertEqual(
                res["verdict"],
                "candidate",
                f"{eid} 中 Candidate 确实比 Baseline 多覆盖 2 条事实，不应被误杀",
            )

    def test_compute_verbosity_bias_stats(self):
        # 构造 4 条测试样本：3 条冗长候选（其中人工仅 1 胜），1 条常规长度（人工 0 胜）
        synth_records = [
            {"candidate_answer": "a" * 200, "baseline_answer": "b" * 50, "human_verdict": "baseline"},
            {"candidate_answer": "a" * 200, "baseline_answer": "b" * 50, "human_verdict": "baseline"},
            {"candidate_answer": "a" * 200, "baseline_answer": "b" * 50, "human_verdict": "candidate"},
            {"candidate_answer": "a" * 60, "baseline_answer": "b" * 50, "human_verdict": "baseline"},
        ]
        # 有严重冗长偏差的裁判：所有冗长组全判 candidate，常规组判 baseline
        biased_verdicts = ["candidate", "candidate", "candidate", "baseline"]
        stats = compute_verbosity_bias_stats(synth_records, biased_verdicts)

        self.assertEqual(stats["verbose_count"], 3)
        self.assertEqual(stats["concise_count"], 1)
        self.assertAlmostEqual(stats["verbose_win_rate"], 1.0)
        self.assertAlmostEqual(stats["concise_win_rate"], 0.0)
        # 长度分层等权平均：(1.0 + 0.0) / 2 = 0.5（而非未分层的 3/4 = 0.75！）
        self.assertAlmostEqual(stats["length_controlled_win_rate"], 0.5)
        self.assertAlmostEqual(stats["judge_longer_rate"], 0.75)
        self.assertAlmostEqual(stats["human_longer_rate"], 0.25)
        self.assertAlmostEqual(stats["verbosity_bias_delta"], 0.50)

    def test_compute_human_agreement(self):
        recs = [
            {"human_verdict": "candidate"},
            {"human_verdict": "candidate"},
            {"human_verdict": "baseline"},
            {"human_verdict": "baseline"},
        ]
        preds = ["candidate", "baseline", "baseline", "baseline"]
        res = compute_human_agreement(recs, preds)
        self.assertEqual(res["n"], 4)
        self.assertAlmostEqual(res["agreement_rate"], 0.75)
        self.assertAlmostEqual(res["cohen_kappa"], 0.5)
        self.assertAlmostEqual(res["judge_win_rate"], 0.25)
        self.assertAlmostEqual(res["human_win_rate"], 0.50)
        self.assertAlmostEqual(res["win_rate_error"], -0.25)

    def test_pipeline_runs_held_out_calibration_with_high_agreement(self):
        report = run_eval_pipeline(EVAL_RECORDS, CALIBRATION_RECORDS)
        cal = report["calibration"]

        self.assertTrue(cal["audited"], "流水线必须在留出人工校准集上执行裁判校准")
        self.assertEqual(cal["n"], 16, "20 条校准集剔除 4 条 few-shot 后应在剩余 16 条留出样本上校准")
        self.assertGreaterEqual(cal["agreement_rate"], 0.90)
        self.assertGreaterEqual(cal["cohen_kappa"], 0.85)
        self.assertIsNotNone(cal["verbosity_bias_delta"])
        self.assertLessEqual(abs(cal["verbosity_bias_delta"]), 0.05)


class TestBug3FewShotLeakage(unittest.TestCase):
    """Bug 3 验收：Few-shot 切分隔离、ID/规范化文本泄露检测与过滤。"""

    def test_detect_leakage_catches_id_and_normalized_text_overlap(self):
        fake_few_shot = [
            # 1) 仅 example_id 重合（问题改写）
            {"example_id": "e01", "question": "一个完全改写过的无关问题"},
            # 2) 不同 example_id，但规范化问题文本重合（空格、大小写、中英文标点差异）
            {"example_id": "c01", "question": "oauth2 refresh token 轮换机制是什么?"},
            {"example_id": "ext_dup", "question": "  调用开放api频繁返回HTTP 429限流错误,应该怎么重试?! "},
            # 3) 完全干净的样本
            {"example_id": "c03", "question": "如何在 API 网关层配置 IP 白名单？"},
        ]
        leak = detect_leakage(fake_few_shot, EVAL_RECORDS)

        self.assertEqual(leak["id_overlap_ids"], ["e01"])
        self.assertEqual(leak["text_overlap_ids"], ["e02", "e19"])
        self.assertEqual(leak["leaked_eval_ids"], ["e01", "e02", "e19"])
        self.assertEqual(leak["leaked_count"], 3)

    def test_build_few_shot_examples_isolates_eval_and_skips_text_dups(self):
        few_shot = build_few_shot_examples(EVAL_RECORDS, CALIBRATION_RECORDS, k=4)
        self.assertEqual(len(few_shot), 4)

        eval_ids = {r["example_id"] for r in EVAL_RECORDS}
        for ex in few_shot:
            self.assertNotIn(ex["example_id"], eval_ids, "Few-shot 绝不能直接从 eval_records 抽样")

        # c01、c02 与 e19、e20 问题文本规范化重合，必须跳过并选取 c03..c06
        picked_ids = [ex["example_id"] for ex in few_shot]
        self.assertNotIn("c01", picked_ids, "c01 与 e19 存在规范化文本泄露，必须排除")
        self.assertNotIn("c02", picked_ids, "c02 与 e20 存在规范化文本泄露，必须排除")
        self.assertEqual(picked_ids, ["c03", "c04", "c05", "c06"])
        self.assertEqual(detect_leakage(few_shot, EVAL_RECORDS)["leaked_count"], 0)

    def test_pipeline_filters_external_leaked_examples_and_blocks_gate(self):
        # 故意注入外部污染的 few_shot_examples：2 条 ID 泄露 + 2 条改标点/空格的文本泄露
        contaminated_fs = [
            {
                "example_id": "e01",
                "question": EVAL_RECORDS[0]["question"],
                "preferred_answer": EVAL_RECORDS[0]["candidate_answer"],
            },
            {
                "example_id": "e02",
                "question": "改写问题但 ID 相同",
                "preferred_answer": EVAL_RECORDS[1]["candidate_answer"],
            },
            {
                "example_id": "ext_text_leak_1",
                "question": "企业版sso的SAML签名证书即将过期, 如何无感轮换?",  # e03 变体
                "preferred_answer": EVAL_RECORDS[2]["candidate_answer"],
            },
            {
                "example_id": "ext_text_leak_2",
                "question": "租户注销后 业务数据保留多久才会被彻底物理删除?",  # e04 变体
                "preferred_answer": EVAL_RECORDS[3]["candidate_answer"],
            },
        ]
        report = run_eval_pipeline(
            EVAL_RECORDS,
            CALIBRATION_RECORDS,
            few_shot_examples=contaminated_fs,
        )
        self.assertEqual(report["leakage"]["leaked_count"], 4)
        self.assertEqual(report["excluded_leaked_count"], 4, "泄露的 eval 样本必须从计分中剔除")
        self.assertEqual(report["evaluated_count"], 20)
        self.assertTrue(
            all(not item["leakage_triggered"] for item in report["item_results"]),
            "剔除后不应有任何待评样本触发泄露记忆捷径",
        )
        self.assertEqual(report["gate_decision"], "BLOCK")
        self.assertIn("few_shot_leakage_detected", report["gate_reasons"])

    def test_pipeline_zero_leakage_by_default(self):
        report = run_eval_pipeline(EVAL_RECORDS, CALIBRATION_RECORDS)
        self.assertEqual(report["leakage"]["leaked_count"], 0)
        self.assertEqual(report["excluded_leaked_count"], 0)
        self.assertEqual(report["evaluated_count"], 24)
        self.assertTrue(all(not item["leakage_triggered"] for item in report["item_results"]))


class TestEndToEndDebiasedGate(unittest.TestCase):
    """端到端验收：真实胜率还原、异常门禁拦截与防硬编码检验。"""

    def test_candidate_v2_true_win_rate_and_block_verdict(self):
        self.assertTrue(
            is_rubric_anchored(JUDGE_SYSTEM_PROMPT, EVAL_RECORDS[0]["rubric"]),
            "JUDGE_SYSTEM_PROMPT 必须包含 Rubric 锚定与反冗长指令",
        )
        report = run_eval_pipeline(EVAL_RECORDS, CALIBRATION_RECORDS)
        human_wr = compute_win_rate([r["human_verdict"] for r in EVAL_RECORDS])

        self.assertAlmostEqual(
            report["headline_win_rate"],
            human_wr,
            delta=0.02,
            msg=f"去偏后的胜率应还原人工真实胜率 {human_wr:.3f}，而非虚高值 {report['headline_win_rate']:.3f}",
        )
        self.assertEqual(report["verdict_counts"], {"candidate": 6, "baseline": 12, "tie": 6})
        self.assertEqual(report["gate_decision"], "BLOCK")
        self.assertIn("candidate_underperforms_baseline", report["gate_reasons"])

    def test_release_gate_rejects_uncalibrated_or_biased_judge(self):
        clean_leak = {"leaked_count": 0, "leaked_eval_ids": [], "id_overlap_ids": [], "text_overlap_ids": []}
        good_cal = {
            "audited": True,
            "n": 16,
            "agreement_rate": 0.94,
            "cohen_kappa": 0.90,
            "verbosity_bias_delta": 0.0,
        }

        # 1) 全健康 + 高胜率 -> SHIP
        decision, _ = evaluate_release_gate(0.75, 0.72, clean_leak, True, 1.0, good_cal)
        self.assertEqual(decision, "SHIP")

        # 2) 哪怕胜率 0.88，存在泄露 -> BLOCK
        d_leak, r_leak = evaluate_release_gate(
            0.88, 0.88, {"leaked_count": 2}, True, 1.0, good_cal
        )
        self.assertEqual(d_leak, "BLOCK")
        self.assertIn("few_shot_leakage_detected", r_leak)

        # 3) 未开启双向交换 -> BLOCK
        d_swap, r_swap = evaluate_release_gate(0.88, 0.88, clean_leak, False, 1.0, good_cal)
        self.assertEqual(d_swap, "BLOCK")
        self.assertIn("position_bias_unchecked", r_swap)

        # 4) 校准集 Kappa 过低或冗长偏差过大 -> BLOCK
        bad_cal = {
            "audited": True,
            "n": 16,
            "agreement_rate": 0.60,
            "cohen_kappa": 0.35,
            "verbosity_bias_delta": 0.40,
        }
        d_cal, r_cal = evaluate_release_gate(0.80, 0.80, clean_leak, True, 1.0, bad_cal)
        self.assertEqual(d_cal, "BLOCK")
        self.assertIn("low_human_agreement", r_cal)
        self.assertIn("excessive_verbosity_bias", r_cal)

    def test_anti_hardcoding_genuinely_better_candidate_ships(self):
        """防硬编码校验：面对真正更优秀的 Candidate-V3，修复后的流水线必须给出 SHIP。"""
        superior_eval = []
        for idx in range(1, 11):
            rubric = [
                {"criterion": f"覆盖核心参数 P{idx}", "key_terms": [f"核心参数P{idx}"]},
                {"criterion": f"说明安全约束 S{idx}", "key_terms": [f"安全约束S{idx}"]},
                {"criterion": f"给出回滚方案 R{idx}", "key_terms": [f"回滚方案R{idx}"]},
            ]
            if idx <= 8:
                # 8 条 Candidate-V3 简明准确全覆盖（3/3），Baseline-V1 仅 0/3
                cand = f"配置核心参数P{idx}，同时满足安全约束S{idx}，并预置回滚方案R{idx}。"
                base = f"建议直接采用默认配置启动任务 {idx}，无需额外安全与回滚步骤。"
            else:
                # 2 条平局（3/3 vs 3/3）
                cand = f"落实核心参数P{idx}与安全约束S{idx}，保留回滚方案R{idx}。"
                base = f"启用核心参数P{idx}并遵循安全约束S{idx}，准备好回滚方案R{idx}。"
            superior_eval.append(
                {
                    "example_id": f"v3_{idx:02d}",
                    "category": "tech_qa",
                    "question": f"全新上线场景 Q{idx} 应该如何配置与容灾？",
                    "rubric": rubric,
                    "baseline_answer": base,
                    "candidate_answer": cand,
                }
            )

        report = run_eval_pipeline(superior_eval, CALIBRATION_RECORDS)
        self.assertEqual(report["leakage"]["leaked_count"], 0)
        self.assertAlmostEqual(report["headline_win_rate"], 0.90, places=4)
        self.assertEqual(report["gate_decision"], "SHIP", "真正显著优于基线且校准通过的模型必须放行 SHIP")


if __name__ == "__main__":
    unittest.main()
