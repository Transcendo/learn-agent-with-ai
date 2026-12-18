---
id: q.rag.0022
title: 实战编码：实现 Agentic 多跳检索闭环（子查询拆解、证据自评与跳数熔断）
topics: [rag.agentic-rag, rag.query-transform]
type: coding
difficulty: 3
roles: [role.agent-engineer, role.llm-app-engineer]
exercise: ex.rag.agentic-multihop
interview_weight: high
time_min: 20
sources:
  - id: src.paper-agentic-rag-survey
  - id: src.paper-self-rag
  - id: src.paper-crag
  - id: src.paper-ircot
status: reviewed
updated: 2026-12-18
---

## 题目

在动手实验 `ex.rag.agentic-multihop` 中，单跳 BM25 检索面对多跳桥接问题（如“负责 Project Aurora 计费服务的团队，其重试超时上限是多少？”——第 1 跳查到归属团队 `Ledger Core Team`，第 2 跳才能查到该团队的 SLA 配置 `4500ms`）会直接召回失败。

请用纯 Python 标准库实现一个确定性的 **Agentic 多跳检索闭环**（`decompose_query`、`assess_evidence`、`dedupe_and_merge`、`run_agentic_rag`），要求：
1. 简单单跳题在证据充分时 **第 1 跳立刻早停**，绝不白跑后续跳数；
2. 跨跳去重合并证据池（按 `doc_id` 保留最高分并记录 `found_at_hop`），防止上下文被重复文档撑爆；
3. 识别**重复/停滞查询（Repeated-Query Stall）**提前触发熔断，并在 `max_hops` 耗尽仍证据不足时**显式拒答（Abstain）**，绝不编造相似实体的配置；
4. 仅引用真实存在于证据池中的 `[doc_id]` 并产出完整逐跳 Trace。

完成实现后跑通 `tests/test_agentic_rag.py` 全部 22 个用例，并解释你在多跳早停、去重与拒答边界的处理。

## 考察意图

考察候选人是否真正掌握 Agentic RAG 的核心控制流（拆解 → 检索合并 → 证据充分性自评 → 桥接改写 → 熔断拒答），避免写出“死跑满 3 跳、重复检同一篇文档、证据缺失硬胡编”的玩具多跳循环。

## 参考答案要点

1. **子查询拆解（`decompose_query`）**：清理空白、大小写规范化去重（保持原序）并限制单跳最大子查询数量，防止复合查询无限扩散放大延迟。
2. **证据池去重合并（`dedupe_and_merge`）**：以 `doc_id` 为唯一键合并新旧检索块，命中重复文档时保留更高 `score`（保留首次发现的 `found_at_hop` 便于归因），按分数降序截断至 `max_chunks`，保证上下文信噪比与固定预算。
3. **证据充分性自评与早停（`assess_evidence`）**：在每一跳结束后评估当前合并证据池是否已足以回答原始问题；若 `sufficient=True`，立即调用综合生成并**早停退出循环**，让简单 1 跳查询的额外延迟趋近于零。
4. **停滞检测、跳数熔断与 grounded 拒答**：
   - 维护历史已执行规范化查询集合 `seen_queries`；当自评给出的 `rewritten_query` 为空或已出现在 `seen_queries` 中（原地踏步），不等耗尽 `max_hops` 立即触发 `repeated_query` 早熔断；
   - 触及 `max_hops` 仍不充分时，置 `abstained=True`，输出明确缺失哪一跳桥接信息，绝不把干扰文档里的相似实体（如把另一个团队的配置）张冠李戴；
   - 输出引用通过 `extract_grounded_citations` 与证据池求交集，剔除幻觉引用 ID。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | `decompose_query` 与 `dedupe_and_merge` 正确去重、保最高分、保留 `found_at_hop` 并按预算截断 | 2 |
| 2 | 实现每跳证据充分性自评并在充分时立刻早停，简单单跳题不浪费多余跳数 | 3 |
| 3 | 实现规范化 `seen_queries` 停滞熔断与 `max_hops` 硬上限，无桥接证据时显式拒答不编造 | 3 |
| 4 | 过滤幻觉引用 ID 并记录完整逐跳 Trace（含 queries / new_doc_ids / reason），通过自动化验证 | 2 |

## 追问链

1. **追问**：为什么在 Agentic RAG 里，“证据充分性自评（CRAG / Self-RAG 裁判）”往往是整个系统最脆弱的一环？如果自评模型偏乐观或偏悲观，线上分别会出什么问题？
   - **深水区踩分点**：① **偏乐观（假阳性）**：明明缺少桥接跳（只拿到了团队名没拿到配置），自评却误判“够了”，导致早停并把干扰文档里的错误数值编进答案（静默幻觉）；② **偏悲观（假阴性）**：证据其实已经够了还一直要求继续改写补检，导致所有简单题都被拖满 `max_hops`，延迟和 Token 账单暴涨 3–5 倍。工程上必须单独构建“充分 vs 缺桥接 vs 无答案”三分类黄金集校准自评器的 Precision/Recall，并强制要求自评输出具体 `missing_info`（写不出具体缺什么就倾向停止）。
   - **伪回答警示**：认为“只要在 Prompt 里问大模型‘这些资料够不够回答问题，回答 yes 或 no’就很准”，没分析假阳性和假阴性的非对称线上代价。
2. **追问**：线上多跳查询延迟太高（3 跳串行耗时 6 秒），怎么在不明显牺牲多跳召回率的前提下把延迟压下来？
   - **深水区踩分点**：① **入口路由分流**：80%+ 单跳事实题走普通 Hybrid + Rerank 固定流水线，只在复杂度分类器判定为多跳/对比/缺证据时才进入 Agentic 循环；② **同跳子查询并发执行**：对“比较 A 与 B 的 Token TTL”这类可独立拆解的复合问题，第 1 跳并行检索所有子查询（1 跳拿到全部证据而非串行 2 跳）；③ **快慢模型分工**：拆解、自评、查询改写全部交给低延迟轻量小模型（或专职小分类器），只有最终带引用合成才调用强模型。
   - **伪回答警示**：回答“把 `max_hops` 改成 1”（等于退回普通单跳 RAG，直接废掉了多跳能力）或“把 BM25 换成更快的向量库”（瓶颈在多轮串行 LLM 调用而非毫秒级检索）。
3. **追问**：如果第 2 跳的桥接文档里写的是另一个团队的近似配置（高词面重合的干扰项），怎么防止最终综合模型把干扰项当成目标实体答出来？
   - **深水区踩分点**：① **结构化实体绑定（Entity-Scoped Evidence）**：要求自评与合成阶段显式核对“文档主语是否与前一跳解析出的桥接实体严格一致”，不一致则标为不相关；② **显式缺失槽位拒答模板**：把自评发现的 `missing_info`（如“未找到 Vault Ops Team 的 HSM 型号”）明确作为拒答边界条件，且将 `abstained=True` 路径走确定性拒答模板而非交给自由生成模型强行凑字数。
   - **伪回答警示**：只说“加大 Rerank 权重就能把干扰文档排掉”（高词面重合的近义实体干扰文档往往连 Cross-Encoder Rerank 分数也很高）。

## 常见错误 / 减分项

- 不论简单题还是难题都固定跑满 `max_hops`，缺少第 1 跳充分即早停机制
- 跨跳合并直接 `pool.extend(new_chunks)` 不按 `doc_id` 去重，导致同一高分文档霸占全部上下文槽位
- 缺少已查询集合检测，陷入反复改写出同一查询词的空转循环
- 证据不足时依然调用自由生成让模型“尽量回答”，导致把相似团队/项目的干扰数据编成最终答案
