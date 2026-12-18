"""ex.rag.agentic-multihop 的验收测试。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""

from __future__ import annotations

import unittest
from typing import Any, Dict, List, Sequence

from agentic_rag import (
    Chunk,
    EvidenceAssessment,
    HopRecord,
    MultihopResult,
    assess_evidence,
    decompose_query,
    dedupe_and_merge,
    run_agentic_rag,
)
from corpus import BM25Retriever, CORPUS, Document, ScriptedReasoner


class _StubReasoner:
    """可编程的测试桩推理器，用于单元测试与防硬编码校验。"""

    def __init__(
        self,
        subqueries: Sequence[str] = (),
        assessments: Sequence[Dict[str, Any]] = (),
        answer_text: str = "综合答案 [doc-a]",
    ) -> None:
        self._subqueries = list(subqueries)
        self._assessments = list(assessments)
        self._answer_text = answer_text
        self.grade_calls = 0
        self.synthesize_calls = 0
        self.graded_pools: List[List[str]] = []

    def decompose(self, question: str) -> List[str]:
        return list(self._subqueries)

    def grade_evidence(self, question: str, chunks: Sequence[Chunk]) -> Dict[str, Any]:
        idx = min(self.grade_calls, len(self._assessments) - 1) if self._assessments else -1
        self.grade_calls += 1
        self.graded_pools.append([c.doc_id for c in chunks])
        if idx < 0:
            return {"sufficient": False, "missing_info": "无预设评估", "rewritten_query": None}
        return dict(self._assessments[idx])

    def synthesize(self, question: str, chunks: Sequence[Chunk]) -> str:
        self.synthesize_calls += 1
        return self._answer_text


class _StubRetriever:
    """按映射表返回固定 Chunk 的测试桩检索器。"""

    def __init__(self, table: Dict[str, List[Chunk]]) -> None:
        self.table = table
        self.queries: List[str] = []

    def search(self, query: str, top_k: int = 3) -> List[Chunk]:
        self.queries.append(query)
        return list(self.table.get(query, []))[:top_k]


class TestCorpusBaseline(unittest.TestCase):
    """验证内置语料库确实存在“单跳 BM25 失效、必须多跳桥接”的真实场景。"""

    def test_single_hop_bm25_misses_aurora_target_doc(self) -> None:
        retriever = BM25Retriever(CORPUS)
        question = "负责 Project Aurora 计费服务的团队目前使用的重试超时上限是多少？"
        top3_ids = [c.doc_id for c in retriever.search(question, top_k=3)]
        self.assertIn("doc-02", top3_ids, "单跳应能召回 Aurora 归属文档 doc-02")
        self.assertNotIn("doc-03", top3_ids, "单跳直搜不应直接命中未提 Aurora 的 Ledger Core SLA 文档 doc-03")

    def test_single_hop_bm25_misses_nexus_bridge_and_target_docs(self) -> None:
        retriever = BM25Retriever(CORPUS)
        question = "Nexus 推荐引擎实时特征库所使用的底层存储集群，其主节点每日快照备份窗口是什么时间？"
        top3_ids = [c.doc_id for c in retriever.search(question, top_k=3)]
        self.assertNotIn("doc-05", top3_ids, "单跳直搜不应命中中间桥接文档 FeatureVault -> Titan-KV-04 (doc-05)")
        self.assertNotIn("doc-06", top3_ids, "单跳直搜不应直接命中最终备份窗口文档 Titan-KV-04 (doc-06)")


class TestDecomposeQuery(unittest.TestCase):
    def test_strips_dedupes_case_and_whitespace_preserving_order(self) -> None:
        reasoner = _StubReasoner(
            subqueries=[
                "  Alpha  Service  ",
                "",
                "   ",
                "alpha service",
                "Beta   Config",
                "ALPHA   SERVICE",
            ]
        )
        result = decompose_query(reasoner, "原始问题", max_subqueries=5)
        self.assertEqual(result, ["Alpha  Service", "Beta   Config"])

    def test_bounds_max_subqueries_and_validates_limit(self) -> None:
        reasoner = _StubReasoner(subqueries=["Q1", "Q2", "Q3", "Q4", "Q5"])
        self.assertEqual(decompose_query(reasoner, "原始问题", max_subqueries=3), ["Q1", "Q2", "Q3"])
        self.assertEqual(decompose_query(reasoner, "原始问题", max_subqueries=1), ["Q1"])
        with self.assertRaises(ValueError):
            decompose_query(reasoner, "原始问题", max_subqueries=0)

    def test_empty_or_blank_subqueries_fall_back_to_question(self) -> None:
        reasoner = _StubReasoner(subqueries=["", "   "])
        self.assertEqual(decompose_query(reasoner, "  Gateway-X 限流阈值  "), ["Gateway-X 限流阈值"])
        self.assertEqual(decompose_query(reasoner, "   "), [])


class TestAssessEvidence(unittest.TestCase):
    def _sample_chunk(self) -> Chunk:
        return Chunk(doc_id="doc-01", title="标题", content="正文", score=5.0, found_at_hop=1)

    def test_sufficient_clears_contradictory_missing_info_and_rewrite(self) -> None:
        reasoner = _StubReasoner(
            assessments=[
                {
                    "sufficient": True,
                    "missing_info": "模型误填的残留信息",
                    "rewritten_query": "不应该保留的改写查询",
                }
            ]
        )
        res = assess_evidence(reasoner, "测试问题", [self._sample_chunk()])
        self.assertIsInstance(res, EvidenceAssessment)
        self.assertTrue(res.sufficient)
        self.assertEqual(res.missing_info, "")
        self.assertIsNone(res.rewritten_query)

    def test_insufficient_normalizes_blank_rewrite_and_default_missing_info(self) -> None:
        reasoner = _StubReasoner(
            assessments=[{"sufficient": False, "missing_info": "   ", "rewritten_query": "   "}]
        )
        res = assess_evidence(reasoner, "测试问题", [self._sample_chunk()])
        self.assertFalse(res.sufficient)
        self.assertTrue(len(res.missing_info) > 0, "不足且 missing_info 为空时应填入默认缺失说明")
        self.assertIsNone(res.rewritten_query, "纯空白 rewritten_query 应规范化为 None")

    def test_zero_evidence_guard_overrides_hallucinated_sufficiency(self) -> None:
        reasoner = _StubReasoner(
            assessments=[{"sufficient": True, "missing_info": "", "rewritten_query": "回退查询"}]
        )
        res = assess_evidence(reasoner, "测试问题", [])
        self.assertFalse(res.sufficient, "证据池为空时必须强制 sufficient=False，防止模型空凭记忆作答")
        self.assertTrue(len(res.missing_info) > 0)
        self.assertEqual(res.rewritten_query, "回退查询")


class TestDedupeAndMerge(unittest.TestCase):
    def test_merges_by_doc_id_keeping_max_score_and_earliest_hop_without_mutation(self) -> None:
        c1_old = Chunk("doc-02", "T2", "C2", score=3.2, found_at_hop=1)
        c1_new = Chunk("doc-02", "T2", "C2", score=6.8, found_at_hop=2)
        c2_new = Chunk("doc-03", "T3", "C3", score=5.0, found_at_hop=2)
        pool = [c1_old]
        new_chunks = [c1_new, c2_new]

        merged = dedupe_and_merge(pool, new_chunks, max_chunks=6)

        self.assertEqual([c.doc_id for c in merged], ["doc-02", "doc-03"])
        self.assertAlmostEqual(merged[0].score, 6.8, places=6, msg="同一 doc_id 应保留更高分")
        self.assertEqual(merged[0].found_at_hop, 1, "同一 doc_id 应保留首次发现的最早正跳数")
        self.assertEqual(merged[1].found_at_hop, 2)
        # 不修改输入列表与输入 Chunk 对象
        self.assertEqual(len(pool), 1)
        self.assertAlmostEqual(c1_old.score, 3.2, places=6)
        self.assertEqual(c1_new.found_at_hop, 2)

    def test_dedupes_within_same_hop_sorts_deterministically_and_bounds_max_chunks(self) -> None:
        new_chunks = [
            Chunk("doc-b", "TB", "CB", score=4.0, found_at_hop=1),
            Chunk("doc-a", "TA", "CA", score=4.0, found_at_hop=1),
            Chunk("doc-b", "TB", "CB", score=2.0, found_at_hop=1),  # 同跳重复且低分
            Chunk("doc-c", "TC", "CC", score=7.5, found_at_hop=1),
        ]
        merged = dedupe_and_merge([], new_chunks, max_chunks=2)
        self.assertEqual([c.doc_id for c in merged], ["doc-c", "doc-a"], "应按 (-score, found_at_hop, doc_id) 排序并截断")
        self.assertAlmostEqual(merged[0].score, 7.5, places=6)

    def test_non_positive_max_chunks_returns_empty(self) -> None:
        chunks = [Chunk("doc-01", "T1", "C1", score=9.0, found_at_hop=1)]
        self.assertEqual(dedupe_and_merge(chunks, [], max_chunks=0), [])


class TestAgenticMultihopEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.retriever = BM25Retriever(CORPUS)
        self.reasoner = ScriptedReasoner()

    def test_one_hop_early_exit_does_not_waste_hops(self) -> None:
        question = "Gateway-X API 网关在生产环境的全局默认限流阈值是多少？"
        res = run_agentic_rag(question, self.retriever, self.reasoner, max_hops=4, top_k=3)

        self.assertIsInstance(res, MultihopResult)
        self.assertFalse(res.abstained)
        self.assertEqual(res.stop_reason, "sufficient")
        self.assertEqual(res.hops_used, 1, "1 跳即可充分回答时不应浪费后续跳数")
        self.assertEqual(self.reasoner.grade_calls, 1)
        self.assertEqual(self.reasoner.synthesize_calls, 1)
        self.assertIn("12000 QPS", res.answer)
        self.assertEqual(res.citations, ["doc-01"])
        self.assertEqual(len(res.trace), 1)
        self.assertTrue(res.trace[0].sufficient)
        self.assertIn("doc-01", res.trace[0].new_doc_ids)

    def test_compound_query_decomposition_succeeds_even_with_top_k_1(self) -> None:
        question = "对比 Helios 鉴权服务和 Sentinel 审计服务的 Token 过期时间分别是多久？"
        # top_k=1 时单查询最多召回 1 篇文档，必须靠拆解出的 2 条子查询在同一跳分别召回 doc-07 和 doc-08
        res = run_agentic_rag(question, self.retriever, self.reasoner, max_hops=3, top_k=1)

        self.assertFalse(res.abstained)
        self.assertEqual(res.hops_used, 1)
        self.assertEqual(len(res.trace[0].queries), 2)
        self.assertIn("30 分钟", res.answer)
        self.assertIn("15 分钟", res.answer)
        self.assertEqual(res.citations, ["doc-07", "doc-08"])

    def test_two_hop_bridge_resolution_aurora(self) -> None:
        question = "负责 Project Aurora 计费服务的团队目前使用的重试超时上限是多少？"
        res = run_agentic_rag(question, self.retriever, self.reasoner, max_hops=3, top_k=3)

        self.assertFalse(res.abstained)
        self.assertEqual(res.stop_reason, "sufficient")
        self.assertEqual(res.hops_used, 2)
        self.assertIn("4500ms", res.answer)
        self.assertIn("Ledger Core Team", res.answer)
        self.assertEqual(res.citations, ["doc-02", "doc-03"])

        # 验证证据池无重复 doc_id，且精确记录首次发现跳数
        doc_ids = [c.doc_id for c in res.evidence]
        self.assertEqual(len(doc_ids), len(set(doc_ids)), "跨跳证据池不能有重复 doc_id")
        hop_by_doc = {c.doc_id: c.found_at_hop for c in res.evidence}
        self.assertEqual(hop_by_doc["doc-02"], 1)
        self.assertEqual(hop_by_doc["doc-03"], 2)

        # 验证轨迹完整性
        self.assertEqual([t.hop for t in res.trace], [1, 2])
        self.assertFalse(res.trace[0].sufficient)
        self.assertIn("Ledger Core Team", res.trace[0].rewritten_query or "")
        self.assertTrue(res.trace[1].sufficient)
        self.assertIn("doc-03", res.trace[1].new_doc_ids)

    def test_three_hop_bridge_chain_nexus(self) -> None:
        question = "Nexus 推荐引擎实时特征库所使用的底层存储集群，其主节点每日快照备份窗口是什么时间？"
        res = run_agentic_rag(question, self.retriever, self.reasoner, max_hops=3, top_k=3)

        self.assertFalse(res.abstained)
        self.assertEqual(res.stop_reason, "sufficient")
        self.assertEqual(res.hops_used, 3)
        self.assertIn("UTC 02:30-03:15", res.answer)
        self.assertEqual(res.citations, ["doc-04", "doc-05", "doc-06"])

        hop_by_doc = {c.doc_id: c.found_at_hop for c in res.evidence}
        self.assertEqual(hop_by_doc["doc-04"], 1)
        self.assertEqual(hop_by_doc["doc-05"], 2)
        self.assertEqual(hop_by_doc["doc-06"], 3)
        self.assertEqual([t.hop for t in res.trace], [1, 2, 3])
        self.assertEqual([t.sufficient for t in res.trace], [False, False, True])

    def test_max_hops_hard_cap_cuts_short_three_hop_chain(self) -> None:
        question = "Nexus 推荐引擎实时特征库所使用的底层存储集群，其主节点每日快照备份窗口是什么时间？"
        res = run_agentic_rag(question, self.retriever, self.reasoner, max_hops=2, top_k=3)

        self.assertTrue(res.abstained)
        self.assertEqual(res.stop_reason, "max_hops_exceeded")
        self.assertEqual(res.hops_used, 2)
        self.assertEqual(self.reasoner.synthesize_calls, 0, "熔断拒答时绝不能调用 synthesize")
        self.assertEqual(res.citations, [])
        self.assertNotIn("02:30", res.answer)
        self.assertIn("Titan-KV-04", res.missing_info)
        self.assertIn(res.missing_info, res.answer)
        self.assertEqual(len(res.trace), 2)

    def test_unanswerable_missing_bridge_abstains_without_hallucinating_other_team(self) -> None:
        question = "负责 Project Borealis 密钥轮换的团队目前使用的硬件安全模块（HSM）型号是什么？"
        res = run_agentic_rag(question, self.retriever, self.reasoner, max_hops=3, top_k=3)

        self.assertTrue(res.abstained)
        self.assertEqual(res.stop_reason, "max_hops_exceeded")
        self.assertEqual(res.hops_used, 3)
        self.assertEqual(self.reasoner.synthesize_calls, 0)
        self.assertEqual(res.citations, [])
        self.assertNotIn("Luna-7000", res.answer, "绝不能把 Core Infra Team 的 Luna-7000 张冠李戴给 Vault Ops Team")
        self.assertIn("Vault Ops Team", res.missing_info)
        self.assertEqual([t.hop for t in res.trace], [1, 2, 3])
        self.assertTrue(all(not t.sufficient for t in res.trace))

    def test_repeated_query_stall_triggers_early_circuit_breaker(self) -> None:
        question = "Project Zephyr 灾备切换 RPO 目标是多少？"
        res = run_agentic_rag(question, self.retriever, self.reasoner, max_hops=5, top_k=3)

        self.assertTrue(res.abstained)
        self.assertEqual(res.stop_reason, "repeated_query")
        self.assertEqual(res.hops_used, 2, "第 2 跳重复改写查询应立刻提前熔断，不能空耗至 max_hops=5")
        self.assertEqual(self.reasoner.synthesize_calls, 0)
        self.assertEqual(len(res.trace), 2)
        self.assertIn("重复查询", res.trace[-1].reason)

    def test_repeated_query_detection_is_case_and_whitespace_insensitive(self) -> None:
        retriever = _StubRetriever(
            {
                "Init Query": [Chunk("d1", "T1", "C1", score=3.0)],
            }
        )
        reasoner = _StubReasoner(
            subqueries=["Init Query"],
            assessments=[
                {
                    "sufficient": False,
                    "missing_info": "缺少细节",
                    "rewritten_query": "   init    query  ",
                }
            ],
        )
        res = run_agentic_rag("任意问题", retriever, reasoner, max_hops=4, top_k=2)

        self.assertTrue(res.abstained)
        self.assertEqual(res.stop_reason, "repeated_query")
        self.assertEqual(res.hops_used, 1, "大小写与多空格变体的重复查询应在 Hop 1 结束后立即拦截")
        self.assertEqual(len(retriever.queries), 1)
        self.assertEqual(reasoner.synthesize_calls, 0)

    def test_no_rewritten_query_abstains_early_without_wasting_hops(self) -> None:
        retriever = _StubRetriever({"Q1": [Chunk("d1", "T1", "C1", score=2.0)]})
        reasoner = _StubReasoner(
            subqueries=["Q1"],
            assessments=[{"sufficient": False, "missing_info": "无法进一步拆解", "rewritten_query": None}],
        )
        res = run_agentic_rag("无法改写的问题", retriever, reasoner, max_hops=4, top_k=2)

        self.assertTrue(res.abstained)
        self.assertEqual(res.stop_reason, "no_rewritten_query")
        self.assertEqual(res.hops_used, 1)
        self.assertEqual(reasoner.synthesize_calls, 0)

    def test_custom_stub_anti_hardcoding_and_grounded_citation_filtering(self) -> None:
        """使用完全独立于内置语料库的自定义文档，验证实现未硬编码且能过滤幻觉引用。"""
        custom_docs = [
            Document("x-101", "星云服务归属", "星云调度器由 Nebula Platform Team 维护"),
            Document("x-202", "Nebula Platform Team 端口规范", "Nebula Platform Team 统一开放 gRPC 端口 9443"),
        ]
        custom_retriever = BM25Retriever(custom_docs)
        custom_reasoner = _StubReasoner(
            subqueries=["星云调度器 维护团队"],
            assessments=[
                {
                    "sufficient": False,
                    "missing_info": "缺少 Nebula Platform Team 的 gRPC 端口",
                    "rewritten_query": "Nebula Platform Team gRPC 端口",
                },
                {"sufficient": True, "missing_info": "", "rewritten_query": None},
            ],
            # 故意包含一个不存在于证据池中的幻觉引用 [x-999]
            answer_text="星云调度器由 Nebula Platform Team 维护 [x-101]，gRPC 端口为 9443 [x-202][x-999]。",
        )

        res = run_agentic_rag("星云调度器的 gRPC 端口是多少？", custom_retriever, custom_reasoner, max_hops=3, top_k=1)

        self.assertFalse(res.abstained)
        self.assertEqual(res.hops_used, 2)
        self.assertEqual(res.citations, ["x-101", "x-202"], "应过滤掉不在 evidence 中的幻觉引用 x-999")
        self.assertEqual([t.hop for t in res.trace], [1, 2])
        self.assertTrue(all(isinstance(t, HopRecord) for t in res.trace))

    def test_invalid_parameters_and_blank_question(self) -> None:
        with self.assertRaises(ValueError):
            run_agentic_rag("测试", self.retriever, self.reasoner, max_hops=0)
        with self.assertRaises(ValueError):
            run_agentic_rag("测试", self.retriever, self.reasoner, top_k=0)

        res = run_agentic_rag("   ", self.retriever, self.reasoner, max_hops=3)
        self.assertTrue(res.abstained)
        self.assertEqual(res.hops_used, 0)
        self.assertEqual(res.stop_reason, "no_rewritten_query")


if __name__ == "__main__":
    unittest.main()
