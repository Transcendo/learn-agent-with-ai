"""离线回归评测集（12 条覆盖 4 类真实生产场景的查询，请勿修改）。

分类说明：
1. baseline_prose    (3 条) : 单轮常规架构/规范正文查询（健康基线，升级前后均应命中）
2. table_and_code    (3 条) : Markdown 表格行与围栏代码块查询（检验结构感知切分）
3. hybrid_exact_code (3 条) : 精确错误码/开关 + 自然语言症状混合查询（检验 RRF 融合）
4. multi_turn_coref  (3 条) : 多轮指代/省略追问与话题切换查询（检验多轮查询改写）
"""
from __future__ import annotations

from typing import Tuple

from pipeline import EvalCase, EvidenceSpec

EVAL_CASES: Tuple[EvalCase, ...] = (
    # ------------------------------------------------------------------
    # 1. baseline_prose（单轮正文基线，3 条）
    # ------------------------------------------------------------------
    EvalCase(
        case_id="Q01",
        category="baseline_prose",
        query="Phoenix API 网关默认采用哪种身份认证方式，客户端证书轮换周期是多少？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="phoenix_gateway",
                must_contain=("Phoenix", "mTLS", "30 天"),
            ),
        ),
        note="单轮正文基线：Phoenix 默认认证与证书轮换",
    ),
    EvalCase(
        case_id="Q02",
        category="baseline_prose",
        query="Orion 分布式任务调度器如何执行主备选举并防止双主脑裂？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="orion_scheduler",
                must_contain=("Orion", "Raft", "epoch"),
            ),
        ),
        note="单轮正文基线：Orion 主备选举与防脑裂",
    ),
    EvalCase(
        case_id="Q03",
        category="baseline_prose",
        query="Nebula Python SDK 默认维护多少条长连接，建连和读取超时分别是多久？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="nebula_sdk",
                must_contain=("Nebula", "64", "3 秒", "10 秒"),
            ),
        ),
        note="单轮正文基线：Nebula SDK 连接池与超时",
    ),

    # ------------------------------------------------------------------
    # 2. table_and_code（Markdown 表格与代码块，3 条）
    # ------------------------------------------------------------------
    EvalCase(
        case_id="Q04",
        category="table_and_code",
        query="Phoenix 网关错误码对照表中，ERR_4092 的触发条件和值班处理建议是什么？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="phoenix_gateway",
                must_contain=("触发条件", "值班处理建议", "ERR_4092", "只读降级缓存"),
            ),
        ),
        note="表格完整性：需在同一 chunk 内保留表头语义与深层数据行 ERR_4092",
    ),
    EvalCase(
        case_id="Q05",
        category="table_and_code",
        query="Atlas 计费档位与并发配额表中，Enterprise 档位的并发连接上限和超额计费单价分别是多少？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="atlas_billing",
                must_contain=("并发连接上限", "超额计费单价", "Enterprise", "5000", "$0.08/1k"),
            ),
        ),
        note="表格上下文：跨文档存在同名 Enterprise 行，需保留章节标题与表头列定义",
    ),
    EvalCase(
        case_id="Q06",
        category="table_and_code",
        query="Nebula Python SDK 的 ExponentialBackoffClient 收到 429 时如何计算退避延迟并注入随机抖动？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="nebula_sdk",
                must_contain=("class ExponentialBackoffClient", "compute_delay", "random.uniform"),
            ),
        ),
        note="代码块原子性：类定义、方法签名与核心退避抖动实现不得被硬切断裂",
    ),

    # ------------------------------------------------------------------
    # 3. hybrid_exact_code（BM25 精确码 + 稠密语义症状混合检索，3 条）
    # ------------------------------------------------------------------
    EvalCase(
        case_id="Q07",
        category="hybrid_exact_code",
        query="ORION_EPOCH_FENCE_312",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="orion_scheduler",
                must_contain=("ORION_EPOCH_FENCE_312", "50ms"),
            ),
        ),
        note="纯精确错误码直查（对照组：仅输入唯一错误码）",
    ),
    EvalCase(
        case_id="Q08",
        category="hybrid_exact_code",
        query="开关 F9X 怎么缓解 throttling 限流抖动？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="phoenix_gateway",
                must_contain=("F9X", "影子流量镜像"),
            ),
        ),
        note="混合检索双路叠加：BM25 精确命中 F9X，稠密被 throttled/throttler 干扰排名靠后",
    ),
    EvalCase(
        case_id="Q09",
        category="hybrid_exact_code",
        query="参数 H5Z 怎么缓解 rebalancing 分片抖动？",
        history=(),
        evidences=(
            EvidenceSpec(
                doc_id="helios_vector",
                must_contain=("H5Z", "单租户", "并发封顶"),
            ),
        ),
        note="混合检索双路叠加：BM25 精确命中 H5Z，稠密被 rebalanced/rebalancer 干扰排名靠后",
    ),

    # ------------------------------------------------------------------
    # 4. multi_turn_coref（多轮指代/省略追问与话题切换，3 条）
    # ------------------------------------------------------------------
    EvalCase(
        case_id="Q10",
        category="multi_turn_coref",
        query="它的降级策略和熔断恢复时间呢？",
        history=(
            {"role": "user", "content": "Phoenix API 网关默认按什么维度做租户限流？"},
            {
                "role": "assistant",
                "content": "默认按租户套餐级别实施令牌桶限流，超限请求返回 HTTP 429 并附带退避重试提示头。",
            },
        ),
        evidences=(
            EvidenceSpec(
                doc_id="phoenix_gateway",
                must_contain=("Phoenix", "静态兜底响应", "45 秒"),
            ),
        ),
        note="多轮代词指代：“它”指代上一轮 user 提到的 Phoenix（助手回复未重复服务名）",
    ),
    EvalCase(
        case_id="Q11",
        category="multi_turn_coref",
        query="那内存超限触发 OOM 时怎么降级保活？",
        history=(
            {"role": "user", "content": "Helios 向量检索引擎建库时怎么预估内存容量？"},
            {
                "role": "assistant",
                "content": "通常面向百万级到亿级向量提供毫秒级近似检索，建库阶段建议按向量维度预留双倍内存余量。",
            },
        ),
        evidences=(
            EvidenceSpec(
                doc_id="helios_vector",
                must_contain=("Helios", "DiskANN", "efSearch"),
            ),
        ),
        note="多轮主语省略：无显式代词，但省略了服务实体 Helios",
    ),
    EvalCase(
        case_id="Q12",
        category="multi_turn_coref",
        query="Vega 安全审计日志的冷数据合规归档周期是多少？",
        history=(
            {"role": "user", "content": "Phoenix API 网关的默认稳态限流阈值是多少？"},
            {
                "role": "assistant",
                "content": "默认稳态限流为 1200 req/s，突发桶容量 2400，超限后返回 HTTP 429。",
            },
        ),
        evidences=(
            EvidenceSpec(
                doc_id="vega_audit",
                must_contain=("Vega", "WORM", "7 年"),
            ),
        ),
        note="多轮话题切换：明确切换至新服务 Vega，不应被历史轮次噪声污染",
    ),
)
