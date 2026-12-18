"""内置企业多跳知识库、确定性 BM25 检索器与脚本化推理器（无需外部 API）。

设计要点：
1. CORPUS 共 18 篇企业内部工程文档，包含：
   - 1 跳直答文档（Gateway-X 限流配置）
   - 2 跳桥接链（Project Aurora 计费服务 -> Ledger Core Team -> 重试超时上限 4500ms）
   - 3 跳桥接链（Nexus 推荐引擎 -> FeatureVault -> Titan-KV-04 -> 快照备份窗口 UTC 02:30-03:15）
   - 复合拆解双文档（Helios 鉴权服务 Token vs Sentinel 审计服务 Token）
   - 断链不可答（Project Borealis -> Vault Ops Team -> 语料库中无其 HSM 型号，但存在其他团队干扰项 Luna-7000）
   - 停滞不可答（Project Zephyr 尚未定稿 RPO）
   - 多篇同主题干扰文档，确保“单跳检索”在多跳问题上真实失效。
2. BM25Retriever：纯标准库实现的 BM25 检索器，返回按分数降序排列的 Chunk 列表。
3. ScriptedReasoner：确定性假 LLM，根据传入的真实证据池决定是否充分、抽取桥接实体并生成下一跳改写查询，
   且记录 decompose / grade_evidence / synthesize 调用次数，便于测试“提前终止”与“熔断不幻觉”。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Sequence, Tuple

from agentic_rag import Chunk

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*|[\u4e00-\u9fff]")


@dataclass(frozen=True)
class Document:
    """语料库中的单篇原始文档。"""

    doc_id: str
    title: str
    content: str
    tags: Tuple[str, ...] = ()


CORPUS: List[Document] = [
    # --- 1-hop target ---
    Document(
        doc_id="doc-01",
        title="Gateway-X API 网关生产配置手册",
        content=(
            "Gateway-X API 网关在生产环境启用全局令牌桶限流：全局默认限流阈值为 12000 QPS，"
            "单租户突发上限为 2500 QPS，超限请求返回 HTTP 429 并写入限流审计日志。"
        ),
        tags=("gateway", "rate-limit", "production"),
    ),
    # --- 2-hop chain: Project Aurora -> Ledger Core Team -> 4500ms ---
    Document(
        doc_id="doc-02",
        title="Project Aurora 架构归属清单",
        content=(
            "Project Aurora 后端核心模块职责划分：计费服务（Aurora Billing Service）由 "
            "Ledger Core Team 负责日常研发、发布与值班；账单对账报表由 FinOps Analytics 团队协管。"
        ),
        tags=("aurora", "ownership", "billing"),
    ),
    Document(
        doc_id="doc-03",
        title="Ledger Core Team 服务 SLA 与弹性规范",
        content=(
            "Ledger Core Team 旗下全部核心微服务统一采用指数退避策略，"
            "单次 RPC 重试超时上限配置为 4500ms，最大重试次数为 3 次，熔断半开探测间隔 30 秒。"
        ),
        tags=("ledger-core", "sla", "retry"),
    ),
    # --- 3-hop chain: Nexus -> FeatureVault -> Titan-KV-04 -> UTC 02:30-03:15 ---
    Document(
        doc_id="doc-04",
        title="Nexus 推荐引擎在线数据架构",
        content=(
            "Nexus 推荐引擎的在线精排阶段需要毫秒级读取用户实时特征，"
            "全链路实时特征库统一依赖内部名为 FeatureVault 的特征存储服务，本地辅以 LRU 缓存。"
        ),
        tags=("nexus", "recommendation", "feature-store"),
    ),
    Document(
        doc_id="doc-05",
        title="FeatureVault 生产运维登记表",
        content=(
            "FeatureVault 在线写入与低延迟点查流量全部托管于底层实例群 Titan-KV-04，"
            "要求主从同步延迟低于 15ms，跨机房读流量通过只读副本分担。"
        ),
        tags=("featurevault", "ops", "cluster"),
    ),
    Document(
        doc_id="doc-06",
        title="Titan-KV-04 容灾与维护窗口说明",
        content=(
            "Titan-KV-04 部署于 cn-east-2b 可用区，主节点每日快照备份窗口为 "
            "UTC 02:30-03:15，期间自动限速后台 Compaction 以保障在线尾延迟。"
        ),
        tags=("titan-kv-04", "backup", "storage"),
    ),
    # --- Compound 1-hop decomposition targets: Helios vs Sentinel ---
    Document(
        doc_id="doc-07",
        title="Helios 鉴权服务安全规范",
        content=(
            "Helios 鉴权服务签发的访问令牌（Access Token）过期时间为 30 分钟，"
            "刷新令牌（Refresh Token）有效期为 7 天，统一采用 RS256 非对称签名。"
        ),
        tags=("helios", "auth", "token"),
    ),
    Document(
        doc_id="doc-08",
        title="Sentinel 审计服务接入指南",
        content=(
            "Sentinel 审计服务提供日志批量导出接口，导出专用临时 Token 过期时间为 15 分钟，"
            "且仅允许单次下载并在下载完成后立即吊销。"
        ),
        tags=("sentinel", "audit", "token"),
    ),
    # --- Unanswerable missing bridge target: Project Borealis -> Vault Ops Team -> (no HSM doc!) ---
    Document(
        doc_id="doc-09",
        title="Project Borealis 安全架构归属",
        content=(
            "Project Borealis 的密钥轮换与证书托管子系统由 Vault Ops Team 接管维护，"
            "密钥自动轮换周期为 90 天，合规复核每半年执行一次。"
        ),
        tags=("borealis", "security", "ownership"),
    ),
    # --- Stalled unanswerable doc: Project Zephyr ---
    Document(
        doc_id="doc-10",
        title="Project Zephyr 立项备忘录",
        content=(
            "Project Zephyr 仍处于早期立项评审阶段，核心业务链路与跨区灾备切换方案尚未冻结，"
            "具体 RPO 与 RTO 指标待下季度架构评审会最终敲定。"
        ),
        tags=("zephyr", "dr", "proposal"),
    ),
    # --- Distractors for 2-hop Aurora chain ---
    Document(
        doc_id="doc-11",
        title="Payment Gateway 团队重试配置说明",
        content=(
            "Payment Gateway 团队负责外部支付渠道回调网关，对外联调用的重试超时上限配置为 2000ms，"
            "避免上游渠道积压导致线程池耗尽。"
        ),
        tags=("payment-gateway", "retry", "distractor"),
    ),
    Document(
        doc_id="doc-12",
        title="SRE 通用客户端重试规范",
        content=(
            "SRE 通用客户端 SDK 建议非核心异步任务的重试超时上限设为 8000ms；"
            "涉及账务与计费的核心链路不得直接套用通用默认值，必须遵循各业务负责团队自己的 SLA 规范。"
        ),
        tags=("sre", "retry", "guideline"),
    ),
    Document(
        doc_id="doc-13",
        title="Project Aurora 前端门户发布说明",
        content=(
            "Project Aurora 计费看板前端门户由 Aurora Console Team 维护，"
            "采用静态构建产物托管至边缘 CDN，不参与后端计费结算与 RPC 重试策略。"
        ),
        tags=("aurora", "frontend", "distractor"),
    ),
    # --- Distractors for 3-hop Nexus chain ---
    Document(
        doc_id="doc-14",
        title="Titan-KV-01 底层存储集群备份窗口记录",
        content=(
            "Titan-KV-01 为历史遗留底层存储集群，其主节点每日快照备份窗口为 UTC 05:00-06:00，"
            "当前仅承载离线回归压测数据，计划于下季度下线回收。"
        ),
        tags=("titan-kv-01", "backup", "distractor"),
    ),
    Document(
        doc_id="doc-15",
        title="Orbit 离线底层存储集群备份策略",
        content=(
            "Orbit 离线数仓底层存储集群用于 T+1 报表统计，主节点每日快照备份窗口为 "
            "UTC 01:00-02:00，不承载推荐引擎实时特征库在线读取。"
        ),
        tags=("orbit", "backup", "distractor"),
    ),
    Document(
        doc_id="doc-16",
        title="Nexus 推荐引擎双塔召回模块说明",
        content=(
            "Nexus 推荐引擎粗排之前的双塔向量召回索引托管于 VectorMesh 检索集群，"
            "每 6 小时执行一次全量索引构建，与实时特征存储相互独立。"
        ),
        tags=("nexus", "recall", "distractor"),
    ),
    # --- Distractors for unanswerable Borealis HSM chain ---
    Document(
        doc_id="doc-17",
        title="CloudKMS 硬件加密合规指引",
        content=(
            "根据安全合规基线，各业务线可根据 FIPS 140-3 等级自选硬件安全模块（HSM）型号，"
            "采购后须在对应资产清单中单独登记备案，统一目录不做汇总展示。"
        ),
        tags=("kms", "hsm", "guideline"),
    ),
    Document(
        doc_id="doc-18",
        title="Core Infra Team 硬件资产清单",
        content=(
            "Core Infra Team 负责公司根证书签发与底层网络信任根，目前采购并使用的硬件安全模块（HSM）"
            "型号为 Luna-7000，双机热备部署于主机房安全笼内。"
        ),
        tags=("core-infra", "hsm", "distractor"),
    ),
]


def tokenize(text: str) -> List[str]:
    """中英混合分词：保留连字符标识符（如 Titan-KV-04、4500ms），每个汉字单独成词。"""
    return _TOKEN_RE.findall(text.lower())


class BM25Retriever:
    """纯标准库实现的确定性 BM25 检索器。"""

    def __init__(
        self,
        documents: Sequence[Document] = CORPUS,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.documents: List[Document] = list(documents)
        self.k1 = k1
        self.b = b
        self._doc_tfs: List[Counter] = []
        self._doc_lens: List[int] = []
        self._df: Counter = Counter()

        for doc in self.documents:
            tokens = tokenize(f"{doc.title} {doc.content}")
            tf = Counter(tokens)
            self._doc_tfs.append(tf)
            self._doc_lens.append(len(tokens))
            for term in tf:
                self._df[term] += 1

        self._n = len(self.documents)
        self._avgdl = (sum(self._doc_lens) / self._n) if self._n else 0.0
        self.search_history: List[Tuple[str, int]] = []

    def search(self, query: str, top_k: int = 3) -> List[Chunk]:
        """按 BM25 得分检索前 top_k 篇得分大于 0 的文档，同分按 doc_id 升序。"""
        self.search_history.append((query, top_k))
        if top_k <= 0 or not self.documents or self._avgdl == 0.0:
            return []

        query_terms = set(tokenize(query))
        if not query_terms:
            return []

        scored: List[Tuple[float, Document]] = []
        for idx, doc in enumerate(self.documents):
            tf_map = self._doc_tfs[idx]
            dl = self._doc_lens[idx]
            score = 0.0
            for term in query_terms:
                tf = tf_map.get(term, 0)
                if tf == 0:
                    continue
                df = self._df[term]
                idf = math.log(1.0 + (self._n - df + 0.5) / (df + 0.5))
                denom = tf + self.k1 * (1.0 - self.b + self.b * dl / self._avgdl)
                score += idf * tf * (self.k1 + 1.0) / denom
            if score > 0.0:
                scored.append((score, doc))

        scored.sort(key=lambda pair: (-pair[0], pair[1].doc_id))
        return [
            Chunk(
                doc_id=doc.doc_id,
                title=doc.title,
                content=doc.content,
                score=round(score, 6),
                found_at_hop=0,
            )
            for score, doc in scored[:top_k]
        ]


# ---------------------------------------------------------------------------
# 演示与测试用典型问题集合
# ---------------------------------------------------------------------------

DEMO_SCENARIOS: List[Dict[str, Any]] = [
    {
        "name": "1-hop 提前收敛（简单事实）",
        "question": "Gateway-X API 网关在生产环境的全局默认限流阈值是多少？",
        "max_hops": 3,
        "expected_behavior": "第 1 跳命中 doc-01 即判定充分，不浪费第 2、3 跳",
    },
    {
        "name": "复合拆解（1 跳双子查询）",
        "question": "对比 Helios 鉴权服务和 Sentinel 审计服务的 Token 过期时间分别是多久？",
        "max_hops": 3,
        "expected_behavior": "拆解为 2 条子查询并在第 1 跳同时召回 doc-07 与 doc-08",
    },
    {
        "name": "2-hop 桥接推理（Project Aurora）",
        "question": "负责 Project Aurora 计费服务的团队目前使用的重试超时上限是多少？",
        "max_hops": 3,
        "expected_behavior": "Hop 1 发现桥接实体 Ledger Core Team (doc-02) → Hop 2 查得 4500ms (doc-03)",
    },
    {
        "name": "3-hop 链式桥接（Nexus 推荐引擎）",
        "question": "Nexus 推荐引擎实时特征库所使用的底层存储集群，其主节点每日快照备份窗口是什么时间？",
        "max_hops": 3,
        "expected_behavior": "Hop 1 FeatureVault (doc-04) → Hop 2 Titan-KV-04 (doc-05) → Hop 3 UTC 02:30-03:15 (doc-06)",
    },
    {
        "name": "不可答断链（跳数上限熔断拒答）",
        "question": "负责 Project Borealis 密钥轮换的团队目前使用的硬件安全模块（HSM）型号是什么？",
        "max_hops": 3,
        "expected_behavior": "发现 Vault Ops Team 后语料库无其 HSM 记录，耗尽 3 跳触发熔断且不幻觉 Luna-7000",
    },
    {
        "name": "重复查询停滞（提前熔断）",
        "question": "Project Zephyr 灾备切换 RPO 目标是多少？",
        "max_hops": 5,
        "expected_behavior": "第 2 跳推理器重复输出相同改写查询，在第 2 跳即刻提前熔断，不浪费后续跳数",
    },
]


class ScriptedReasoner:
    """确定性的模拟 LLM 推理器，基于当前真实证据池做出拆解、自评改写与带引用综合。

    为了保证测试可重复、不依赖真实外部 API，本类将常见 LLM 行为确定化：
    - decompose(question) -> List[str]
    - grade_evidence(question, chunks) -> Dict[str, Any]
    - synthesize(question, chunks) -> str

    所有判断都严格检查传入的 chunks 内容，不会“作弊”跳过检索直接给出答案。
    """

    def __init__(self) -> None:
        self.decompose_calls: int = 0
        self.grade_calls: int = 0
        self.synthesize_calls: int = 0

    def reset_stats(self) -> None:
        self.decompose_calls = 0
        self.grade_calls = 0
        self.synthesize_calls = 0

    def decompose(self, question: str) -> List[str]:
        self.decompose_calls += 1
        q = question.strip()

        if "Gateway-X" in q:
            return ["Gateway-X API 网关 生产环境 全局默认限流阈值"]

        if "Helios" in q and "Sentinel" in q:
            return [
                "Helios 鉴权服务 Token 过期时间",
                "Sentinel 审计服务 Token 过期时间",
            ]

        if "Project Aurora" in q and "计费服务" in q:
            return ["Project Aurora 计费服务 负责团队"]

        if "Nexus" in q and "特征库" in q:
            return ["Nexus 推荐引擎 实时特征库 存储服务"]

        if "Project Borealis" in q and "密钥轮换" in q:
            return ["Project Borealis 密钥轮换 负责团队"]

        if "Project Zephyr" in q:
            return ["Project Zephyr 灾备切换 RPO 目标"]

        return [q] if q else []

    def grade_evidence(self, question: str, chunks: Sequence[Chunk]) -> Dict[str, Any]:
        self.grade_calls += 1
        by_id = {c.doc_id: c for c in chunks}
        joined_text = "\n".join(f"{c.title} {c.content}" for c in chunks)

        # 1-hop: Gateway-X
        if "Gateway-X" in question:
            if "12000 QPS" in joined_text and "Gateway-X" in joined_text:
                return {"sufficient": True, "missing_info": "", "rewritten_query": None}
            return {
                "sufficient": False,
                "missing_info": "缺少 Gateway-X 生产环境全局默认限流阈值记录",
                "rewritten_query": "Gateway-X 限流阈值 12000 QPS 生产配置手册",
            }

        # Compound 1-hop: Helios vs Sentinel
        if "Helios" in question and "Sentinel" in question:
            has_helios = "Helios 鉴权服务" in joined_text and "30 分钟" in joined_text
            has_sentinel = "Sentinel 审计服务" in joined_text and "15 分钟" in joined_text
            if has_helios and has_sentinel:
                return {"sufficient": True, "missing_info": "", "rewritten_query": None}
            if not has_helios:
                return {
                    "sufficient": False,
                    "missing_info": "缺少 Helios 鉴权服务的 Token 过期时间",
                    "rewritten_query": "Helios 鉴权服务 访问令牌 过期时间",
                }
            return {
                "sufficient": False,
                "missing_info": "缺少 Sentinel 审计服务的 Token 过期时间",
                "rewritten_query": "Sentinel 审计服务 临时 Token 过期时间",
            }

        # 2-hop: Project Aurora -> Ledger Core Team -> 4500ms
        if "Project Aurora" in question and "重试超时上限" in question:
            has_owner = "Project Aurora" in joined_text and "Ledger Core Team" in joined_text
            has_sla = "Ledger Core Team" in joined_text and "4500ms" in joined_text
            if has_owner and has_sla:
                return {"sufficient": True, "missing_info": "", "rewritten_query": None}
            if has_owner:
                return {
                    "sufficient": False,
                    "missing_info": "已确认 Project Aurora 计费服务由 Ledger Core Team 负责，但缺少该团队的重试超时上限配置",
                    "rewritten_query": "Ledger Core Team 重试超时上限 SLA",
                }
            return {
                "sufficient": False,
                "missing_info": "尚未定位负责 Project Aurora 计费服务的团队名称",
                "rewritten_query": "Project Aurora 架构归属 计费服务 团队",
            }

        # 3-hop: Nexus -> FeatureVault -> Titan-KV-04 -> UTC 02:30-03:15
        if "Nexus" in question and "快照备份窗口" in question:
            has_fv = "Nexus" in joined_text and "FeatureVault" in joined_text
            has_titan = "FeatureVault" in joined_text and "Titan-KV-04" in joined_text
            has_window = "Titan-KV-04" in joined_text and "UTC 02:30-03:15" in joined_text
            if has_fv and has_titan and has_window:
                return {"sufficient": True, "missing_info": "", "rewritten_query": None}
            if has_fv and has_titan:
                return {
                    "sufficient": False,
                    "missing_info": "已确认 FeatureVault 底层托管于 Titan-KV-04 集群，但缺少 Titan-KV-04 主节点每日快照备份窗口",
                    "rewritten_query": "Titan-KV-04 主节点 每日快照 备份窗口",
                }
            if has_fv:
                return {
                    "sufficient": False,
                    "missing_info": "已确认 Nexus 推荐引擎实时特征库依赖 FeatureVault，但缺少 FeatureVault 的底层存储集群信息",
                    "rewritten_query": "FeatureVault 生产运维登记 托管 底层实例群",
                }
            return {
                "sufficient": False,
                "missing_info": "尚未查明 Nexus 推荐引擎实时特征库所依赖的特征存储服务名称",
                "rewritten_query": "Nexus 推荐引擎 在线数据架构 实时特征库",
            }

        # Unanswerable: Project Borealis -> Vault Ops Team -> missing HSM model
        if "Project Borealis" in question and "HSM" in question:
            has_owner = "Project Borealis" in joined_text and "Vault Ops Team" in joined_text
            if not has_owner:
                return {
                    "sufficient": False,
                    "missing_info": "尚未查明负责 Project Borealis 密钥轮换的团队名称",
                    "rewritten_query": "Project Borealis 安全架构归属 密钥轮换",
                }
            # 注意：doc-18 中的 Luna-7000 属于 Core Infra Team，而非 Vault Ops Team！
            if "doc-17" not in by_id:
                return {
                    "sufficient": False,
                    "missing_info": "已确认 Project Borealis 密钥轮换由 Vault Ops Team 负责，但缺少 Vault Ops Team 使用的 HSM 型号",
                    "rewritten_query": "Vault Ops Team HSM 硬件安全模块 型号",
                }
            return {
                "sufficient": False,
                "missing_info": (
                    "已确认负责团队为 Vault Ops Team，但知识库中缺少 Vault Ops Team 的 HSM 硬件型号与资产清单记录"
                    "（仅有其他基础设施团队的设备记录，无法套用）"
                ),
                "rewritten_query": "Vault Ops Team 硬件资产清单 登记备案",
            }

        # Stalled repeated query: Project Zephyr
        if "Project Zephyr" in question:
            return {
                "sufficient": False,
                "missing_info": "Project Zephyr 处于立项阶段，知识库中尚未冻结灾备切换 RPO 目标",
                "rewritten_query": "Project Zephyr 灾备 RPO 架构方案",
            }

        return {
            "sufficient": False,
            "missing_info": "当前证据池中没有与该问题直接匹配的事实依据",
            "rewritten_query": None,
        }

    def synthesize(self, question: str, chunks: Sequence[Chunk]) -> str:
        self.synthesize_calls += 1
        by_id = {c.doc_id: c for c in chunks}

        if "Gateway-X" in question and "doc-01" in by_id:
            return (
                "Gateway-X API 网关在生产环境的全局默认限流阈值为 12000 QPS"
                "（单租户突发上限 2500 QPS，超限返回 HTTP 429）[doc-01]。"
            )

        if "Helios" in question and "Sentinel" in question and "doc-07" in by_id and "doc-08" in by_id:
            return (
                "Helios 鉴权服务的 Access Token 过期时间为 30 分钟（Refresh Token 为 7 天）[doc-07]；"
                "Sentinel 审计服务的导出专用临时 Token 过期时间为 15 分钟且单次下载后立即吊销 [doc-08]。"
            )

        if "Project Aurora" in question and "doc-02" in by_id and "doc-03" in by_id:
            return (
                "Project Aurora 计费服务由 Ledger Core Team 负责 [doc-02]，"
                "根据该团队的服务 SLA 与弹性规范，单次 RPC 重试超时上限配置为 4500ms（最大重试 3 次）[doc-03]。"
            )

        if "Nexus" in question and {"doc-04", "doc-05", "doc-06"}.issubset(by_id):
            return (
                "Nexus 推荐引擎的实时特征库依赖 FeatureVault [doc-04]，"
                "FeatureVault 底层托管于 Titan-KV-04 存储集群 [doc-05]，"
                "该集群部署于 cn-east-2b，主节点每日快照备份窗口为 UTC 02:30-03:15 [doc-06]。"
            )

        cited = " ".join(f"[{c.doc_id}]" for c in chunks[:2])
        return f"基于已检索到的证据，可综合回答该问题 {cited}。".strip()
