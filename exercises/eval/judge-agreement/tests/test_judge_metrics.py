"""ex.eval.judge-agreement 的验收测试。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""

import unittest

from dataset import RECORDS
from judge_metrics import (
    agreement_rate,
    cohen_kappa,
    confusion_matrix,
    debiased_verdict,
    judge_labels,
    position_bias,
    to_label,
)

HUMAN = [r["human"] for r in RECORDS]


class TestToLabel(unittest.TestCase):
    def test_ab_order(self):
        self.assertEqual(to_label("first", "AB"), "A")
        self.assertEqual(to_label("second", "AB"), "B")

    def test_ba_order(self):
        self.assertEqual(to_label("first", "BA"), "B", "B 放在第一个位置时，选 first 就是选 B")
        self.assertEqual(to_label("second", "BA"), "A")

    def test_tie(self):
        self.assertEqual(to_label("tie", "AB"), "tie")
        self.assertEqual(to_label("tie", "BA"), "tie")

    def test_invalid(self):
        with self.assertRaises(ValueError):
            to_label("A", "AB")
        with self.assertRaises(ValueError):
            to_label("first", "BB")


class TestDebiased(unittest.TestCase):
    def test_consistent_kept(self):
        self.assertEqual(debiased_verdict("first", "second"), "A")
        self.assertEqual(debiased_verdict("second", "first"), "B")
        self.assertEqual(debiased_verdict("tie", "tie"), "tie")

    def test_position_bias_becomes_tie(self):
        self.assertEqual(debiased_verdict("first", "first"), "tie", "两次都选第一个位置 = A 一次、B 一次，不一致")
        self.assertEqual(debiased_verdict("second", "second"), "tie")

    def test_half_tie_becomes_tie(self):
        self.assertEqual(debiased_verdict("tie", "second"), "tie")
        self.assertEqual(debiased_verdict("first", "tie"), "tie")

    def test_judge_labels_modes(self):
        recs = [{"judge_ab": "first", "judge_ba": "first"}, {"judge_ab": "second", "judge_ba": "first"}]
        self.assertEqual(judge_labels(recs, "ab"), ["A", "B"])
        self.assertEqual(judge_labels(recs, "ba"), ["B", "B"])
        self.assertEqual(judge_labels(recs, "debiased"), ["tie", "B"])
        with self.assertRaises(ValueError):
            judge_labels(recs, "both")


class TestAgreementAndKappa(unittest.TestCase):
    def test_agreement(self):
        self.assertEqual(agreement_rate(["A", "A", "B", "B"], ["A", "B", "B", "B"]), 0.75)

    def test_length_mismatch_and_empty(self):
        with self.assertRaises(ValueError):
            agreement_rate(["A"], ["A", "B"])
        with self.assertRaises(ValueError):
            agreement_rate([], [])
        with self.assertRaises(ValueError):
            cohen_kappa([], [])

    def test_kappa_hand_computed(self):
        # p_o = 3/4；人工 A、B 各 1/2，裁判 A 1/4、B 3/4 → p_e = 1/2·1/4 + 1/2·3/4 = 1/2
        # kappa = (3/4 − 1/2) / (1 − 1/2) = 0.5
        self.assertAlmostEqual(cohen_kappa(["A", "A", "B", "B"], ["A", "B", "B", "B"]), 0.5)

    def test_kappa_perfect_and_opposite(self):
        self.assertAlmostEqual(cohen_kappa(["A", "B", "tie"], ["A", "B", "tie"]), 1.0)
        # p_o = 0，p_e = 1/2 → kappa = −1
        self.assertAlmostEqual(cohen_kappa(["A", "B"], ["B", "A"]), -1.0)

    def test_majority_baseline_has_zero_kappa(self):
        y_true = ["A", "A", "A", "B"]
        y_pred = ["A", "A", "A", "A"]   # 永远判 A
        self.assertEqual(agreement_rate(y_true, y_pred), 0.75, "一致率看起来不错……")
        self.assertAlmostEqual(cohen_kappa(y_true, y_pred), 0.0, msg="……但 kappa 为 0：和随机猜一样")

    def test_kappa_degenerate(self):
        self.assertEqual(cohen_kappa(["A", "A"], ["A", "A"]), 1.0, "p_e = 1 时按约定返回 1.0，不能除以 0")

    def test_kappa_three_labels(self):
        # 人工 A A B tie，裁判 A B B B：p_o = 2/4
        # p_e = (2/4)(1/4) + (1/4)(3/4) + (1/4)(0) = 5/16 → kappa = (1/2 − 5/16) / (11/16) = 3/11
        self.assertAlmostEqual(cohen_kappa(["A", "A", "B", "tie"], ["A", "B", "B", "B"]), 3 / 11)


class TestConfusionMatrix(unittest.TestCase):
    def test_all_cells_present(self):
        m = confusion_matrix(["A", "B"], ["A", "A"])
        self.assertEqual(m, {"A": {"A": 1, "B": 0, "tie": 0},
                             "B": {"A": 1, "B": 0, "tie": 0},
                             "tie": {"A": 0, "B": 0, "tie": 0}})

    def test_rows_are_human_columns_are_judge(self):
        m = confusion_matrix(["tie"], ["B"])
        self.assertEqual(m["tie"]["B"], 1, "matrix[人工][裁判]")
        self.assertEqual(m["B"]["tie"], 0)

    def test_unknown_label(self):
        with self.assertRaises(ValueError):
            confusion_matrix(["A"], ["C"])


class TestPositionBias(unittest.TestCase):
    def test_small(self):
        recs = [{"judge_ab": "first", "judge_ba": "first"},
                {"judge_ab": "first", "judge_ba": "second"},
                {"judge_ab": "second", "judge_ba": "second"},
                {"judge_ab": "tie", "judge_ba": "first"}]
        self.assertEqual(position_bias(recs), {"n": 4, "consistent": 1, "inconsistent": 3, "flip_rate": 0.75,
                                               "prefers_first": 1, "prefers_second": 1})

    def test_empty(self):
        with self.assertRaises(ValueError):
            position_bias([])


class TestOnDataset(unittest.TestCase):
    """在 dataset.py 的 20 条记录上，数字和 README 中的表格一致。"""

    def test_position_bias(self):
        self.assertEqual(position_bias(RECORDS), {"n": 20, "consistent": 12, "inconsistent": 8, "flip_rate": 0.4,
                                                  "prefers_first": 7, "prefers_second": 0})

    def test_single_order_ab(self):
        pred = judge_labels(RECORDS, "ab")
        self.assertAlmostEqual(agreement_rate(HUMAN, pred), 0.60)
        # p_e = (10·14 + 6·4 + 4·2) / 400 = 0.43 → kappa = 0.17 / 0.57
        self.assertAlmostEqual(cohen_kappa(HUMAN, pred), 17 / 57)

    def test_single_order_ba(self):
        pred = judge_labels(RECORDS, "ba")
        self.assertAlmostEqual(agreement_rate(HUMAN, pred), 0.70)
        # p_e = (10·8 + 6·11 + 4·1) / 400 = 0.375 → kappa = 0.325 / 0.625
        self.assertAlmostEqual(cohen_kappa(HUMAN, pred), 0.52)

    def test_debiased(self):
        pred = judge_labels(RECORDS, "debiased")
        self.assertAlmostEqual(agreement_rate(HUMAN, pred), 0.60)
        # p_e = (10·7 + 6·4 + 4·9) / 400 = 0.325 → kappa = 0.275 / 0.675
        self.assertAlmostEqual(cohen_kappa(HUMAN, pred), 11 / 27)
        self.assertEqual(confusion_matrix(HUMAN, pred), {"A": {"A": 6, "B": 1, "tie": 3},
                                                         "B": {"A": 0, "B": 3, "tie": 3},
                                                         "tie": {"A": 1, "B": 0, "tie": 3}})

    def test_same_agreement_different_kappa(self):
        ab = judge_labels(RECORDS, "ab")
        deb = judge_labels(RECORDS, "debiased")
        self.assertEqual(agreement_rate(HUMAN, ab), agreement_rate(HUMAN, deb))
        self.assertGreater(cohen_kappa(HUMAN, deb), cohen_kappa(HUMAN, ab),
                           "一致率相同，但去偏后的 kappa 更高：只看 AB 的裁判靠多判 A（多数类）蹭到了一致")

    def test_majority_baseline(self):
        always_a = ["A"] * len(RECORDS)
        self.assertAlmostEqual(agreement_rate(HUMAN, always_a), 0.50)
        self.assertAlmostEqual(cohen_kappa(HUMAN, always_a), 0.0)


if __name__ == "__main__":
    unittest.main()
