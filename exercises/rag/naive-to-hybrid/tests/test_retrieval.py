"""ex.rag.naive-to-hybrid 的验收测试。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""

import math
import unittest

from corpus import DOCS, QUERIES
from retrieval import (
    METHODS,
    bm25_scores,
    char_ngrams,
    cosine,
    dense_scores,
    evaluate,
    fit_idf,
    recall_at_k,
    rrf_fuse,
    search,
    tfidf_vector,
)


class TestBM25(unittest.TestCase):
    # 三篇文档的词数分别为 2、3、1，avgdl = 2，N = 3
    DOCS = ["a b", "a c c", "d"]

    def test_hand_computed_single_term(self):
        scores = bm25_scores("c", self.DOCS)
        self.assertEqual(len(scores), 3, "每篇文档返回一个分数")
        # idf(c) = ln(1 + (3 - 1 + 0.5) / (1 + 0.5)) = ln(8/3)
        # 文档 1：tf = 2，|d| = 3 → 2 × 2.5 / (2 + 1.5 × (0.25 + 0.75 × 3/2)) = 5 / 4.0625
        self.assertAlmostEqual(scores[1], math.log(8 / 3) * 5 / 4.0625, places=9)
        self.assertEqual(scores[0], 0.0)
        self.assertEqual(scores[2], 0.0)

    def test_hand_computed_two_terms(self):
        scores = bm25_scores("a d", self.DOCS)
        idf_a = math.log(1 + (3 - 2 + 0.5) / (2 + 0.5))  # ln(1.6)
        idf_d = math.log(8 / 3)
        self.assertAlmostEqual(scores[0], idf_a * 2.5 / 2.5, places=9)      # tf=1, |d|=2=avgdl
        self.assertAlmostEqual(scores[1], idf_a * 2.5 / 3.0625, places=9)   # tf=1, |d|=3
        self.assertAlmostEqual(scores[2], idf_d * 2.5 / 1.9375, places=9)   # tf=1, |d|=1

    def test_repeated_query_terms_count_once(self):
        for a, b in zip(bm25_scores("c c c", self.DOCS), bm25_scores("c", self.DOCS)):
            self.assertAlmostEqual(a, b, places=12, msg="查询中重复的词只算一次（对 set(query 的词) 求和）")

    def test_unknown_term_scores_zero(self):
        self.assertEqual(bm25_scores("zzz", self.DOCS), [0.0, 0.0, 0.0])

    def test_rare_term_weighs_more(self):
        docs = ["r c", "c x", "c y"]
        self.assertGreater(bm25_scores("r", docs)[0], bm25_scores("c", docs)[0],
                           "只出现在 1 篇文档中的词，idf 应高于出现在 3 篇中的词")

    def test_length_normalization_controlled_by_b(self):
        docs = ["x y", "x y z w"]
        short, long_ = bm25_scores("x", docs, b=0.75)
        self.assertGreater(short, long_, "b > 0 时，词频相同的短文档得分更高")
        short, long_ = bm25_scores("x", docs, b=0.0)
        self.assertAlmostEqual(short, long_, places=12, msg="b = 0 时不做长度归一化")

    def test_term_frequency_saturates(self):
        docs = ["x q", "x x q", "x x x x q", "q"]
        s1, s2, s4, _ = bm25_scores("x", docs, b=0.0)
        self.assertLess(s1, s2)
        self.assertLess(s2, s4)
        self.assertLess(s2, 2 * s1, "词频翻倍，得分应该不到翻倍（饱和）")
        idf_x = math.log(1 + (4 - 3 + 0.5) / (3 + 0.5))
        self.assertLess(s4, idf_x * (1.5 + 1), "单个词的得分上限是 idf × (k1 + 1)")

    def test_chinese_tokens(self):
        scores = bm25_scores("向量检索", ["向量检索很快", "关键词匹配"])
        self.assertGreater(scores[0], 0)
        self.assertEqual(scores[1], 0.0)


class TestCharNgramTfidf(unittest.TestCase):
    def test_char_ngrams(self):
        self.assertEqual(char_ngrams("abcd", ns=(2,)), ["ab", "bc", "cd"])
        self.assertEqual(char_ngrams("abcd"), ["ab", "bc", "cd", "abc", "bcd"],
                         "默认 ns=(2, 3)：先全部 2-gram，再全部 3-gram")
        self.assertEqual(char_ngrams("向量检索", ns=(2,)), ["向量", "量检", "检索"])

    def test_char_ngrams_normalizes_first(self):
        self.assertEqual(char_ngrams("Re-Rank!", ns=(3,)), ["re ", "e r", " ra", "ran", "ank"],
                         "应先 normalize：转小写、标点变空格、去首尾空格")

    def test_char_ngrams_short_text(self):
        self.assertEqual(char_ngrams("a", ns=(2,)), [])

    def test_fit_idf_values(self):
        idf = fit_idf(["ab", "ab", "cd"])
        self.assertEqual(set(idf), {"ab", "cd"})
        self.assertAlmostEqual(idf["ab"], math.log(4 / 3) + 1, places=12)
        self.assertAlmostEqual(idf["cd"], math.log(4 / 2) + 1, places=12)
        self.assertGreater(idf["cd"], idf["ab"], "越少见的 n-gram，idf 越高")

    def test_fit_idf_counts_documents_not_occurrences(self):
        idf = fit_idf(["abab", "cd"])
        self.assertAlmostEqual(idf["ab"], math.log(3 / 2) + 1, places=12,
                               msg="df 是包含该 n-gram 的文档数，同一文档里出现两次也只算 1")

    def test_tfidf_vector(self):
        idf = fit_idf(["abab", "cd"])
        w = math.log(3 / 2) + 1
        vec = tfidf_vector("abab", idf)
        self.assertEqual(set(vec), {"ab", "ba", "aba", "bab"})
        self.assertAlmostEqual(vec["ab"], 2 * w, places=12, msg="权重 = 出现次数 × idf")
        self.assertAlmostEqual(vec["ba"], w, places=12)

    def test_tfidf_vector_drops_unknown_ngrams(self):
        idf = fit_idf(["abab", "cd"])
        vec = tfidf_vector("abxy", idf)
        self.assertEqual(set(vec), {"ab"}, "文档集里没出现过的 n-gram 要丢弃")

    def test_cosine_basic_properties(self):
        u = {"a": 1.0, "b": 2.0}
        self.assertAlmostEqual(cosine(u, u), 1.0, places=12)
        self.assertAlmostEqual(cosine(u, {"a": 3.0, "b": 6.0}), 1.0, places=12, msg="与向量长度无关")
        self.assertAlmostEqual(cosine({"a": 1.0}, {"b": 1.0}), 0.0, places=12)
        self.assertAlmostEqual(cosine({"a": 1.0, "b": 1.0}, {"a": 1.0}), 1 / math.sqrt(2), places=12)
        v = {"a": 0.5, "c": 1.0}
        self.assertAlmostEqual(cosine(u, v), cosine(v, u), places=12)

    def test_cosine_empty_vector(self):
        self.assertEqual(cosine({}, {"a": 1.0}), 0.0)
        self.assertEqual(cosine({}, {}), 0.0)

    def test_dense_scores(self):
        docs = ["向量检索", "关键词检索", "量化压缩"]
        scores = dense_scores("向量检索", docs)
        self.assertEqual(len(scores), 3)
        self.assertAlmostEqual(scores[0], 1.0, places=9, msg="和文档完全相同的查询，余弦相似度为 1")
        self.assertGreater(scores[1], scores[2], "共享“检索”的文档应比毫无重叠的文档更相似")
        self.assertEqual(scores[2], 0.0)

    def test_dense_matches_word_variants_but_bm25_cannot(self):
        docs = ["reranker 打分", "关键词检索"]
        self.assertGreater(dense_scores("reranking", docs)[0], 0, "字符 n-gram 能匹配同一个词的不同形式")
        self.assertEqual(bm25_scores("reranking", docs), [0.0, 0.0], "BM25 只做整词匹配")


class TestRRF(unittest.TestCase):
    def test_hand_example(self):
        fused = rrf_fuse([["a", "b", "c"], ["b", "c", "d"]], k=60)
        self.assertEqual([doc_id for doc_id, _ in fused], ["b", "c", "a", "d"])
        expected = {"b": 1 / 62 + 1 / 61, "c": 1 / 63 + 1 / 62, "a": 1 / 61, "d": 1 / 63}
        for doc_id, score in fused:
            self.assertAlmostEqual(score, expected[doc_id], places=12)

    def test_default_k_is_60(self):
        fused = rrf_fuse([["a"]])
        self.assertAlmostEqual(fused[0][1], 1 / 61, places=12)

    def test_custom_k(self):
        fused = rrf_fuse([["a", "b"]], k=0)
        self.assertEqual(fused[0][0], "a")
        self.assertAlmostEqual(fused[0][1], 1.0, places=12)
        self.assertAlmostEqual(fused[1][1], 0.5, places=12)

    def test_ties_broken_by_doc_id(self):
        fused = rrf_fuse([["y", "x"], ["x", "y"]])
        self.assertEqual([doc_id for doc_id, _ in fused], ["x", "y"], "分数相同时按 doc_id 升序")
        self.assertAlmostEqual(fused[0][1], fused[1][1], places=12)

    def test_empty(self):
        self.assertEqual(rrf_fuse([]), [])


class TestRecallAtK(unittest.TestCase):
    def test_values(self):
        retrieved = ["a", "b", "c", "d"]
        self.assertEqual(recall_at_k(retrieved, ["b", "d"], 1), 0.0)
        self.assertEqual(recall_at_k(retrieved, ["b", "d"], 2), 0.5)
        self.assertEqual(recall_at_k(retrieved, ["b", "d"], 4), 1.0)
        self.assertEqual(recall_at_k(retrieved, ["b", "d"], 10), 1.0, "retrieved 不足 k 个时用全部")
        self.assertAlmostEqual(recall_at_k(retrieved, ["a", "x", "y"], 3), 1 / 3, places=12)

    def test_empty_relevant_raises(self):
        with self.assertRaises(ValueError):
            recall_at_k(["a"], [], 3)


class TestEndToEnd(unittest.TestCase):
    """在 corpus.py 的 10 条标注查询上比较三种方法。"""

    @classmethod
    def setUpClass(cls):
        cls.recall = {m: evaluate(m, DOCS, QUERIES, k=3) for m in METHODS}
        cls.per_query = {
            m: [recall_at_k(search(m, q["query"], DOCS), q["relevant"], 3) for q in QUERIES]
            for m in METHODS
        }

    def test_hybrid_not_worse_than_single_methods(self):
        r = self.recall
        msg = f"recall@3：{r}"
        self.assertGreaterEqual(r["hybrid"], r["bm25"], msg)
        self.assertGreaterEqual(r["hybrid"], r["dense"], msg)

    def test_methods_are_complementary(self):
        """每种单一方法都会漏掉一些查询，而这些查询能被另一种方法和混合检索找回。"""
        p = self.per_query
        n = len(QUERIES)
        bm25_only_miss = [QUERIES[i]["query"] for i in range(n)
                          if p["bm25"][i] < 1 and p["dense"][i] == 1 and p["hybrid"][i] == 1]
        dense_only_miss = [QUERIES[i]["query"] for i in range(n)
                           if p["dense"][i] < 1 and p["bm25"][i] == 1 and p["hybrid"][i] == 1]
        hint = "如果单元测试都通过而这里失败，请对照文档字符串检查 BM25 / TF-IDF 公式的细节。"
        self.assertTrue(bm25_only_miss, "应存在 BM25 漏掉、dense 和 hybrid 找回的查询（词形变化类）。" + hint)
        self.assertTrue(dense_only_miss, "应存在 dense 漏掉、BM25 和 hybrid 找回的查询（精确关键词类）。" + hint)


if __name__ == "__main__":
    unittest.main()
