"""ex.rag.debug-recall-collapse 验收与回归测试套件（16 条用例）。

测试覆盖：
- TestBaselineHealth          : 健康基线（即使在未修复的 starter 上也应通过）
- TestStructureAwareChunking  : Bug 1 —— 结构感知 Markdown 切分（标题上下文、代码块原子性、表格表头保留）
- TestRRFFusion               : Bug 2 —— RRF 1-based 名次与跨路累加融合
- TestMultiTurnQueryRewrite   : Bug 3 —— 多轮指代消解、主语省略补全、话题切换不污染、最近实体优先
- TestEndToEndRecallRecovery  : 端到端 Recall@5 恢复 >= 0.85 与泛化/防硬编码检查
"""
from __future__ import annotations

import unittest

from corpus import DOCS, SERVICE_ENTITIES
from eval_queries import EVAL_CASES
from pipeline import (
    Chunk,
    EvidenceSpec,
    RAGPipeline,
    chunk_markdown,
    chunk_satisfies_evidence,
    evaluate_pipeline,
    recall_at_k,
    rewrite_query,
    rrf_fuse,
)


class TestBaselineHealth(unittest.TestCase):
    """健康基线测试：即使在故障版本 v2.4 上，单轮正文基线与指标函数也应正常工作。"""

    def test_baseline_single_turn_prose_queries_pass(self) -> None:
        pipeline = RAGPipeline(DOCS, known_entities=SERVICE_ENTITIES)
        baseline_cases = [c for c in EVAL_CASES if c.category == "baseline_prose"]
        report = evaluate_pipeline(pipeline, baseline_cases, k=5)
        self.assertEqual(
            report["overall_recall"],
            1.0,
            f"单轮正文基线应全部命中，当前 Recall@5={report['overall_recall']:.2f}",
        )

    def test_recall_at_k_metric_contract(self) -> None:
        chunks = [
            Chunk("d1#c0", "d1", "H", "alpha beta"),
            Chunk("d2#c0", "d2", "H", "gamma delta"),
        ]
        evs = (
            EvidenceSpec("d1", ("alpha",)),
            EvidenceSpec("d3", ("omega",)),
        )
        self.assertAlmostEqual(recall_at_k(chunks, evs, k=5), 0.5)
        with self.assertRaises(ValueError):
            recall_at_k(chunks, (), k=5)


class TestStructureAwareChunking(unittest.TestCase):
    """Bug 1 验收：结构感知 Markdown 切分。"""

    def test_heading_context_injected_into_chunks(self) -> None:
        chunks = chunk_markdown("phoenix_gateway", DOCS["phoenix_gateway"], max_chars=480)
        err_chunks = [c for c in chunks if "ERR_4092" in c.text]
        self.assertTrue(err_chunks, "应存在包含 ERR_4092 的检索块")
        target = err_chunks[0]
        self.assertTrue(
            target.heading_path,
            "结构感知切分应填充 chunk.heading_path，不能留空",
        )
        self.assertIn("Phoenix", target.text, "深层表格块文本应保留文档标题上下文（Phoenix）")
        self.assertIn("错误码", target.text, "深层表格块文本应保留章节标题上下文（错误码对照表）")

    def test_fenced_code_block_remains_atomic(self) -> None:
        # 1) 验证真实语料中的 Nebula SDK 退避代码块未被截断
        nebula_chunks = chunk_markdown("nebula_sdk", DOCS["nebula_sdk"], max_chars=480)
        code_chunks = [
            c
            for c in nebula_chunks
            if "class ExponentialBackoffClient" in c.text
            and "def compute_delay" in c.text
            and "random.uniform" in c.text
        ]
        self.assertTrue(
            code_chunks,
            "围栏代码块应保持原子完整，不能将 class 定义与 compute_delay/random.uniform 切到不同块",
        )

        # 2) 防硬编码：验证任意自定义超长代码块也保持完整
        custom_md = (
            "# Demo SDK 指南\n\n"
            "## 令牌桶实现\n\n"
            "```python\n"
            "class TokenBucketLimiter:\n"
            "    def __init__(self, rate: float, capacity: int):\n"
            "        self.rate = rate\n"
            "        self.capacity = capacity\n"
            "        self.tokens = float(capacity)\n\n"
            "    def allow(self, elapsed: float, cost: float = 1.0) -> bool:\n"
            "        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)\n"
            "        if self.tokens < cost:\n"
            "            return False\n"
            "        self.tokens -= cost\n"
            "        return True\n"
            "```\n"
        )
        custom_chunks = chunk_markdown("demo_sdk", custom_md, max_chars=260)
        intact = [
            c
            for c in custom_chunks
            if "class TokenBucketLimiter" in c.text and "self.tokens -= cost" in c.text
        ]
        self.assertTrue(intact, "自定义围栏代码块也不应在函数体中间被硬切断裂")

    def test_markdown_table_keeps_header_with_deep_rows(self) -> None:
        atlas_chunks = chunk_markdown("atlas_billing", DOCS["atlas_billing"], max_chars=480)
        ent_chunks = [c for c in atlas_chunks if "Enterprise" in c.text and "$0.08/1k" in c.text]
        self.assertTrue(ent_chunks, "应能找到包含 Atlas Enterprise 计费行的块")
        chunk = ent_chunks[0]
        self.assertIn("并发连接上限", chunk.text, "表格数据行所在块必须保留表头列定义（并发连接上限）")
        self.assertIn("超额计费单价", chunk.text, "表格数据行所在块必须保留表头列定义（超额计费单价）")
        self.assertIn("Atlas", chunk.text, "表格块必须携带文档/章节上下文以区分跨文档同名档位")

    def test_large_table_splits_on_row_boundaries_repeating_header(self) -> None:
        rows = [
            f"| ITEM_{i:02d} | region-{i % 3} | limit={100 * (i + 1)} | action_code_{i:02d} |"
            for i in range(10)
        ]
        large_table_md = (
            "# Quota 手册\n\n"
            "## 全局配额明细\n\n"
            "| 编号 | 区域 | 配额上限 | 处置码 |\n"
            "|---|---|---|---|\n"
            + "\n".join(rows)
            + "\n"
        )
        chunks = chunk_markdown("quota_doc", large_table_md, max_chars=260)
        self.assertGreater(len(chunks), 1, "超长表格在较小 max_chars 下应按行拆分为多个块")
        for idx, ch in enumerate(chunks):
            self.assertIn("| 编号 | 区域 | 配额上限 | 处置码 |", ch.text, f"第 {idx} 个表格子块缺少表头")
            self.assertIn("|---|", ch.text, f"第 {idx} 个表格子块缺少表头分隔行")
        for i in range(10):
            marker = f"| ITEM_{i:02d} | region-{i % 3} | limit={100 * (i + 1)} | action_code_{i:02d} |"
            self.assertTrue(
                any(marker in ch.text for ch in chunks),
                f"表格行 ITEM_{i:02d} 被截断或丢失，未完整保留在任何子块中",
            )


class TestRRFFusion(unittest.TestCase):
    """Bug 2 验收：RRF 倒数排名融合（1-based 名次 + 跨路累加）。"""

    def test_rrf_uses_one_based_ranks(self) -> None:
        fused = dict(rrf_fuse([["c1", "c2"]], k=60))
        self.assertAlmostEqual(
            fused["c1"],
            1.0 / 61.0,
            places=8,
            msg="RRF 第 1 名的名次必须从 1 开始计算（1/(60+1)），不能是 0-based（1/60）",
        )
        self.assertAlmostEqual(fused["c2"], 1.0 / 62.0, places=8)

    def test_rrf_accumulates_across_rankings_and_boosts_dual_hits(self) -> None:
        bm25_ranking = ["target", "bm_only_1", "bm_only_2"]
        dense_ranking = ["d1", "d2", "d3", "d4", "d5", "d6", "d7", "target"]
        fused = rrf_fuse([bm25_ranking, dense_ranking], k=60)
        self.assertEqual(
            fused[0][0],
            "target",
            "同时命中 BM25(#1) 与 Dense(#8) 的文档必须跨路累加分数并排在第 1，不能被后一路覆盖",
        )
        self.assertAlmostEqual(fused[0][1], 1.0 / 61.0 + 1.0 / 68.0, places=8)

    def test_rrf_deterministic_tie_breaking_dedup_and_custom_k(self) -> None:
        self.assertEqual(rrf_fuse([]), [])
        # 同分按 chunk_id 升序
        tied = rrf_fuse([["c_beta"], ["c_alpha"]], k=10)
        self.assertEqual([cid for cid, _ in tied], ["c_alpha", "c_beta"])
        self.assertAlmostEqual(tied[0][1], 1.0 / 11.0, places=8)
        # 单路内重复 ID 不应重复计分
        deduped = dict(rrf_fuse([["dup", "other", "dup"]], k=60))
        self.assertAlmostEqual(deduped["dup"], 1.0 / 61.0, places=8)

    def test_hybrid_exact_code_queries_recalled_in_top_5(self) -> None:
        pipeline = RAGPipeline(DOCS, known_entities=SERVICE_ENTITIES)
        hybrid_cases = [c for c in EVAL_CASES if c.category == "hybrid_exact_code"]
        report = evaluate_pipeline(pipeline, hybrid_cases, k=5)
        self.assertEqual(
            report["overall_recall"],
            1.0,
            f"修复 RRF 融合后，3 条精确码混合查询应全部进入 Top-5，实际={report['overall_recall']:.2f}",
        )


class TestMultiTurnQueryRewrite(unittest.TestCase):
    """Bug 3 验收：多轮对话指代消解与话题切换隔离。"""

    def test_first_turn_and_topic_switch_not_polluted(self) -> None:
        first_turn = "Phoenix API 网关默认采用哪种身份认证方式？"
        self.assertEqual(rewrite_query(first_turn, (), known_entities=SERVICE_ENTITIES), first_turn)

        history = (
            {"role": "user", "content": "Phoenix API 网关默认按什么维度做租户限流？"},
            {"role": "assistant", "content": "默认按租户套餐级别实施令牌桶限流，超限返回 HTTP 429。"},
        )
        topic_switch = "Vega 安全审计日志的冷数据合规归档周期是多少？"
        rewritten = rewrite_query(topic_switch, history, known_entities=SERVICE_ENTITIES)
        self.assertEqual(
            rewritten,
            topic_switch,
            f"显式切换至新服务 Vega 时不应混入旧对话内容，实际改写为：{rewritten!r}",
        )

    def test_pronoun_coreference_carries_user_entity_without_boilerplate(self) -> None:
        history = (
            {"role": "user", "content": "Phoenix API 网关默认按什么维度做租户限流？"},
            {"role": "assistant", "content": "默认按租户套餐级别实施令牌桶限流，超限返回 HTTP 429。"},
        )
        rewritten = rewrite_query("它的降级策略和熔断恢复时间呢？", history, known_entities=SERVICE_ENTITIES)
        self.assertIn("Phoenix", rewritten, "指代消解必须从 user 历史补全实体 Phoenix")
        self.assertNotIn("令牌桶", rewritten, "不应盲目拼接上一轮助手回复中的无关噪声")
        self.assertNotIn("429", rewritten, "不应盲目拼接上一轮助手回复中的无关状态码")

        # 防硬编码：未知新服务名 Zephyr 同样可泛化解析
        custom_history = (
            {"role": "user", "content": "Zephyr 网关的默认连接超时是多少？"},
            {"role": "assistant", "content": "默认建连超时为 3 秒，支持按路由覆盖。"},
        )
        custom_rewritten = rewrite_query("它的重试策略是什么？", custom_history)
        self.assertIn("Zephyr", custom_rewritten, "对非预设服务名 Zephyr 也应能泛化消解指代")
        self.assertNotIn("3 秒", custom_rewritten)

    def test_elliptical_followup_without_pronoun_carries_entity(self) -> None:
        history = (
            {"role": "user", "content": "Helios 向量检索引擎建库时怎么预估内存容量？"},
            {"role": "assistant", "content": "建议按向量维度预留双倍内存余量。"},
        )
        rewritten = rewrite_query("那内存超限触发 OOM 时怎么降级保活？", history, known_entities=SERVICE_ENTITIES)
        self.assertIn("Helios", rewritten, "主语省略的追问必须自动补全活跃实体 Helios")
        self.assertIn("OOM", rewritten)
        self.assertNotIn("双倍内存", rewritten, "不应把上一轮助手解释硬拼到当前查询")

    def test_multi_turn_entity_switch_prefers_latest_user_entity(self) -> None:
        history = (
            {"role": "user", "content": "Orion 分布式任务调度器的主备选举协议是什么？"},
            {"role": "assistant", "content": "基于 Raft 共识协议执行主备选举。"},
            {"role": "user", "content": "那 Atlas 实时计费系统怎么保证幂等入账？"},
            {
                "role": "assistant",
                "content": "使用事件 ID 作为幂等键并在入账前经布隆过滤器去重（调度侧可由 Orion 触发批次任务）。",
            },
        )
        rewritten = rewrite_query("这个服务的对账补偿窗口和死信回放机制是什么？", history, known_entities=SERVICE_ENTITIES)
        self.assertIn("Atlas", rewritten, "多轮切换实体后应选取最近一轮 user 提到的 Atlas")
        self.assertNotIn("Orion", rewritten, "不应被更早轮次或助手旁引的 Orion 劫持")

        # 端到端验证：基于改写结果能够检索到 Atlas 72 小时对账补偿窗口
        pipeline = RAGPipeline(DOCS, known_entities=SERVICE_ENTITIES)
        chunks = pipeline.retrieve("这个服务的对账补偿窗口和死信回放机制是什么？", history=history, top_k=5)
        ev = EvidenceSpec("atlas_billing", ("Atlas", "72 小时", "死信队列"))
        self.assertTrue(
            any(chunk_satisfies_evidence(ch, ev) for ch in chunks),
            "多轮切换至 Atlas 后的追问应在 Top-5 中命中 Atlas 对账补偿文档",
        )


class TestEndToEndRecallRecovery(unittest.TestCase):
    """端到端 SLA 恢复与防硬编码泛化回归测试。"""

    def test_overall_recall_at_5_recovers_above_sla(self) -> None:
        pipeline = RAGPipeline(DOCS, known_entities=SERVICE_ENTITIES)
        report = evaluate_pipeline(pipeline, EVAL_CASES, k=5)
        summary = ", ".join(
            f"{cat}={stat['recall']:.2f}({int(stat['hits'])}/{stat['total']})"
            for cat, stat in report["by_category"].items()
        )
        self.assertGreaterEqual(
            report["overall_recall"],
            0.85,
            f"修复 3 处缺陷后 Overall Recall@5 应恢复至 >= 0.85，当前={report['overall_recall']:.2f}（{summary}）",
        )

    def test_all_categories_healthy_and_generalizes_beyond_eval_set(self) -> None:
        pipeline = RAGPipeline(DOCS, known_entities=SERVICE_ENTITIES)
        report = evaluate_pipeline(pipeline, EVAL_CASES, k=5)
        self.assertEqual(report["by_category"]["baseline_prose"]["recall"], 1.0)
        self.assertGreaterEqual(report["by_category"]["table_and_code"]["recall"], 2.0 / 3.0)
        self.assertGreaterEqual(report["by_category"]["hybrid_exact_code"]["recall"], 2.0 / 3.0)
        self.assertGreaterEqual(report["by_category"]["multi_turn_coref"]["recall"], 2.0 / 3.0)

        # 评测集外泛化检查：Chronos 缓存穿透 SingleFlightCache 代码块查询
        chronos_chunks = pipeline.retrieve(
            "Chronos 缓存穿透防护模板里的 SingleFlightCache 如何处理负缓存 TTL？",
            top_k=5,
        )
        chronos_ev = EvidenceSpec(
            "chronos_cache",
            ("class SingleFlightCache", "def get_or_load", "negative_ttl"),
        )
        self.assertTrue(
            any(chunk_satisfies_evidence(ch, chronos_ev) for ch in chronos_chunks),
            "评测集外的 Chronos SingleFlightCache 代码块查询也应在 Top-5 中完整命中",
        )


if __name__ == "__main__":
    unittest.main()
