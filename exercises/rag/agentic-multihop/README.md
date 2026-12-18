---
id: ex.rag.agentic-multihop
title: 实现 Agentic 多跳检索闭环：子查询拆解、证据自评与跳数熔断
topics: [rag.agentic-rag, rag.query-transform]
difficulty: 3
time_min: 60
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

只用 Python 3.9+ 标准库，在一个包含 18 篇企业内部工程文档的知识库上，从零实现一个可控的 **Agentic 多跳检索（Multi-hop Agentic RAG）闭环**。完成后你应该能：

1. 实现**初始子查询拆解与清洗（query decomposition）**：把复合问题拆成有序、去重、受上限约束的子查询，并在异常输出时安全兜底（见 `rag.query-transform`）
2. 实现**证据自评与护栏（evidence grading）**：判断当前证据池是否足以回答原问题，强制执行零证据保护与字段一致性约束，识别缺失的**桥接实体（bridge entity）**并输出下一跳改写查询（见 `rag.agentic-rag`）
3. 实现**跨跳证据池去重合并（dedupe & merge）**：按 `doc_id` 合并多跳检索结果，保留最高得分与首次发现跳数 `found_at_hop`，限制上下文上限避免重复块膨胀
4. 实现**多跳主循环、提前收敛与熔断拒答（circuit breaker）**：
   - 简单问题 1 跳即充分时**提前终止**，不浪费多余跳数；
   - 2 跳 / 3 跳桥接问题逐跳推进并生成带 `[doc_id]` 的有据答案；
   - 检测到**重复查询停滞**、**无改写查询**或达到 **`max_hops` 硬上限**时立即触发**熔断拒答（abstention）**，明确说明缺失信息且绝不调用综合生成编造答案；
   - 记录完整的逐跳轨迹（`HopRecord`），支持回放与轨迹级评测。

## 背景

### 为什么单跳 RAG 会在多跳问题上失效

传统单跳 RAG 假设“用用户原问题搜一次，就能把答案文档召回进 Top-K”。但在企业知识库里，事实常常分散在多篇彼此没有直接关键词重叠的文档中：

- **2 跳桥接示例**：问 *“负责 Project Aurora 计费服务的团队目前使用的重试超时上限是多少？”*
  - `doc-02` 记录了 `Project Aurora 计费服务 → Ledger Core Team`，但完全没提 `重试超时上限`；
  - `doc-03` 记录了 `Ledger Core Team → 4500ms`，但完全没提 `Project Aurora`；
  - 直接用原问题做 BM25 单跳检索，Top-3 返回的是 `doc-12`（SRE 通用 8000ms）、`doc-11`（Payment Gateway 2000ms）和 `doc-02`——真正的答案文档 `doc-03` **根本进不了 Top-3**。
- **3 跳链式示例**：问 *“Nexus 推荐引擎实时特征库所使用的底层存储集群，其主节点每日快照备份窗口是什么时间？”*
  - 需要先找到 `FeatureVault`（`doc-04`），再找到底层实例群 `Titan-KV-04`（`doc-05`），最后查到 `UTC 02:30-03:15`（`doc-06`）。单跳直搜会被其他集群的备份窗口（`doc-14`、`doc-15`）淹没。
- **断链不可答示例**：问 *“负责 Project Borealis 密钥轮换的团队目前使用的硬件安全模块（HSM）型号是什么？”*
  - 第 1 跳能找到负责团队 `Vault Ops Team`（`doc-09`），但语料库中不存在该团队的 HSM 清单，反而有一篇干扰文档 `doc-18` 记录了**另一支团队**（`Core Infra Team`）的 `Luna-7000`。缺少自评与熔断的系统极易张冠李戴、产生幻觉。

### 系统闭环架构

```mermaid
flowchart LR
  Q["原始问题"] --> DEC["decompose_query<br/>拆解/去重/限长"]
  DEC --> RET["BM25Retriever.search<br/>逐条子查询检索 (top_k)"]
  RET --> MERGE["dedupe_and_merge<br/>按 doc_id 去重合并 + 记录 found_at_hop"]
  MERGE --> GRADE["assess_evidence<br/>自评是否充分 + 零证据保护"]
  GRADE -->|"sufficient = True"| SYN["synthesize + extract_grounded_citations<br/>提前收敛，输出带 [doc_id] 答案"]
  GRADE -->|"sufficient = False"| CB{"熔断检查<br/>max_hops / 无改写 / 重复查询?"}
  CB -->|"触发熔断"| ABS["abstained = True<br/>明确说明缺失证据，绝不 synthesize"]
  CB -->|"新改写查询"| RET
```

### 6 个内置场景预期行为

完成实现后运行 `python3 demo.py`，可以在同一套 18 篇企业文档语料库上观察 6 种典型运行轨迹：

| 场景 | 问题摘要 | 单跳直搜 Top-3 | 多跳闭环结果 | 实际跳数 | 结束原因 |
|---|---|---|---|---|---|
| 1-hop 提前收敛 | Gateway-X 全局默认限流阈值 | `doc-01` 已命中 | `12000 QPS [doc-01]` | 1（`max_hops=3`） | `sufficient` |
| 复合拆解 | 对比 Helios 与 Sentinel Token 过期时间 | 需两篇文档（`top_k=1` 时单查必漏） | `30 分钟 [doc-07]` / `15 分钟 [doc-08]` | 1（2 条子查询） | `sufficient` |
| 2-hop 桥接 | Project Aurora 计费团队重试超时上限 | `doc-12, doc-11, doc-02`（漏 `doc-03`） | `4500ms [doc-02][doc-03]` | 2 | `sufficient` |
| 3-hop 链式桥接 | Nexus 特征库底层集群快照备份窗口 | `doc-15, doc-14, doc-04`（漏 `doc-05, doc-06`） | `UTC 02:30-03:15 [doc-04][doc-05][doc-06]` | 3 | `sufficient` |
| 不可答断链 | Project Borealis 团队 HSM 型号 | `doc-18, doc-09, doc-17`（易幻觉 Luna-7000） | 熔断拒答（不泄露 `Luna-7000`） | 3（`max_hops=3`） | `max_hops_exceeded` |
| 重复查询停滞 | Project Zephyr 灾备切换 RPO 目标 | `doc-10, doc-09, doc-06` | 检测到重复改写查询，提前熔断 | 2（`max_hops=5`） | `repeated_query` |

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `agentic_rag.py` | 已提供数据结构与辅助函数，以及 4 个核心 TODO 函数 | **要** |
| `corpus.py` | 18 篇企业文档 `CORPUS`、确定性 `BM25Retriever`、`ScriptedReasoner` 和 `DEMO_SCENARIOS` | 不用，但建议通读 |
| `demo.py` | 对比单跳直搜与多跳闭环在 6 个场景上的表现并打印逐跳轨迹 | 不用，完成后运行 |
| `tests/test_agentic_rag.py` | 22 个单元测试与端到端验收测试 | 不用 |

### 接口约定

**已提供的数据结构与辅助函数（位于 `agentic_rag.py`）**：

- `Chunk(doc_id, title, content, score, found_at_hop=0)`
- `EvidenceAssessment(sufficient, missing_info="", rewritten_query=None)`
- `HopRecord(hop, queries, new_doc_ids, sufficient, reason, rewritten_query=None)`
- `MultihopResult(question, answer, abstained, stop_reason, hops_used, evidence, citations, missing_info, trace)`
- `normalize_query(query) -> str`：转小写、合并连续空白、去首尾空白，用于子查询去重和重复查询检测
- `extract_grounded_citations(answer, evidence) -> List[str]`：从答案中提取 `[doc_id]` 并过滤掉不在 `evidence` 中的幻觉引用

**推理器契约（`ScriptedReasoner` 与测试桩共同遵循）**：

- `reasoner.decompose(question) -> List[str]`
- `reasoner.grade_evidence(question, chunks) -> Dict[str, Any]`（键：`sufficient`、`missing_info`、`rewritten_query`）
- `reasoner.synthesize(question, chunks) -> str`

**你要实现的 4 个核心函数**：

| 函数 | 要点 |
|---|---|
| `decompose_query(reasoner, question, max_subqueries=3) -> List[str]` | 校验 `max_subqueries >= 1`；清洗去空白、按 `normalize_query` 保序去重、截断至 `max_subqueries`；为空时兜底返回 `[question.strip()]`（若原问题非空） |
| `assess_evidence(reasoner, question, retrieved_chunks) -> EvidenceAssessment` | 调用 `grade_evidence`；**零证据保护**（`retrieved_chunks` 为空时强制 `sufficient=False`）；`sufficient=True` 时清空 `missing_info` 与 `rewritten_query`；`sufficient=False` 时将纯空白 `rewritten_query` 规范为 `None`，并保证 `missing_info` 非空 |
| `dedupe_and_merge(pool, new_chunks, max_chunks=6) -> List[Chunk]` | 不修改输入；按 `doc_id` 合并，保留最高 `score` 与最早正数 `found_at_hop`；按 `(-score, found_at_hop, doc_id)` 排序并截断至 `max_chunks` |
| `run_agentic_rag(question, retriever, reasoner, max_hops=3, top_k=3, max_chunks=6) -> MultihopResult` | 校验 `max_hops >= 1` 与 `top_k >= 1`；维护 `seen_queries`、`pool`、`trace`；每跳执行检索 → 标记 `found_at_hop` → 合并去重 → 证据自评 → 充分时 `synthesize` + 引用校验并提前返回；不足时按 `max_hops_exceeded` → `no_rewritten_query` → `repeated_query` 顺序熔断拒答（绝不调用 `synthesize`） |

## 步骤

1. 通读 `corpus.py` 和 `agentic_rag.py` 的文档字符串，先运行一次测试：
   `python3 -m unittest discover -s tests -t .`
   此时 `TestCorpusBaseline` 的 2 个基线测试应已通过（证明单跳 BM25 确实在 Aurora 2 跳和 Nexus 3 跳问题上失效），其余 20 个测试报 `NotImplementedError`。
2. 实现 `decompose_query`，运行 `python3 -m unittest tests.test_agentic_rag.TestDecomposeQuery` 验证清洗、去重、限长与空值兜底。
3. 实现 `assess_evidence`，运行 `python3 -m unittest tests.test_agentic_rag.TestAssessEvidence` 验证零证据保护与一致性约束。
4. 实现 `dedupe_and_merge`，运行 `python3 -m unittest tests.test_agentic_rag.TestDedupeAndMerge` 验证跨跳去重、最高分保留、首次跳数保留与不可变性。
5. 实现 `run_agentic_rag`，将 4 个部件组装成完整闭环，运行全部测试：`python3 -m unittest discover -s tests -t .`。
6. 运行 `python3 demo.py`，逐个场景对照轨迹输出，观察单跳直搜与多跳闭环的差异，以及两种熔断机制如何保护系统不幻觉、不空转。

## 验收标准

- `tests/` 中的 22 个测试全部通过（包含单元测试、6 个端到端场景和独立自定义语料防硬编码测试）
- `python3 demo.py` 正常输出 6 个场景的逐跳轨迹，与背景中的汇总表一致
- 能口头回答：
  - 为什么单跳检索在 Project Aurora（2 跳）和 Nexus（3 跳）问题上会失败？靠加大单跳 `top_k` 能彻底解决吗？
  - `dedupe_and_merge` 为什么要同时保留“最高分”和“最早发现跳数”，并限制 `max_chunks`？
  - 为什么必须在 `assess_evidence` 中加“零证据保护”，以及在熔断拒答时禁止调用 `synthesize`？
  - 重复查询检测（`seen_queries`）和最大跳数上限（`max_hops`）各自防什么失控场景？只靠 `normalize_query` 字符串规范化有什么局限？
  - 生产系统中，Agentic 多跳检索会带来哪些延迟和成本代价？如何通过前置路由（如 Adaptive-RAG）避免给简单问题增加不必要开销？

## 提示（按需逐条给出）

1. `decompose_query` 中注意保留原始大小写/词形文本用于检索展示，但去重集合里存 `normalize_query(text)`，这样 `"Alpha Service"` 和 `"alpha   service"` 会被识别为同一条查询。
2. `assess_evidence` 的零证据保护容易遗漏：即使 `retrieved_chunks` 为空，也照常调用 `reasoner.grade_evidence(question, chunks_list)`（推理器可能仍会给出回退的 `rewritten_query`），只是强制把 `sufficient` 设为 `False`。
3. `dedupe_and_merge` 里用 `dataclasses.replace(chunk)` 创建新对象，避免直接修改 `pool` 或 `new_chunks` 中已有的 `Chunk` 实例。
4. 合并同一 `doc_id` 的 `found_at_hop` 时，考虑某条记录可能尚未赋值（`found_at_hop == 0`）：如果两条都 `> 0`，取 `min(existing.found_at_hop, chunk.found_at_hop)`；否则取 `existing.found_at_hop or chunk.found_at_hop`。
5. 在 `run_agentic_rag` 中，第 1 跳可能包含多条子查询（如 Helios vs Sentinel），务必把**所有已执行子查询**的 `normalize_query(q)` 都加入 `seen_queries`，而不只是单条改写查询。
6. 计算 `new_doc_ids` 时，先在每跳检索前记录 `existing_ids = {c.doc_id for c in pool}`，调用 `dedupe_and_merge` 更新 `pool` 后，用 `[c.doc_id for c in pool if c.doc_id not in existing_ids]` 即可得到本跳实际新入池的文档 ID。
7. 熔断条件的判断顺序会影响 `stop_reason`：先判 `hop == max_hops`（预算已耗尽），再判 `assessment.rewritten_query is None`（无路可走），最后判 `normalize_query(assessment.rewritten_query) in seen_queries`（停滞循环）。

## 进阶（可选，适合面试追问）

- **语义级停滞检测**：现在只检测规范化文本完全相同的重复查询。如果 LLM 反复把同一意图换不同措辞（如“Vault Ops HSM 型号” vs “Vault Ops 硬件安全模块版本”）且连续 2 跳 `new_doc_ids == []`，如何加上“连续无新证据停滞熔断（no-progress breaker）”？
- **跨跳分数校准**：不同跳数的 BM25 原始分与查询长度有关，直接按原始 BM25 分数排序截断 `max_chunks` 可能把第 1 跳的关键桥接短文档挤出证据池。思考如何引入**跨跳 RRF** 或 **Cross-Encoder Reranker** 统一重排证据池（参考 `ex.rag.naive-to-hybrid`）。
- **复杂度路由（Adaptive-RAG）**：在进入多跳循环前加一层轻量分类器或启发式路由器，将简单事实问题路由到低成本单跳通道，只在需要桥接或对比时开启多跳循环。
- **独立引用核验（Citation Verification）**：当前只检查答案中的 `[doc_id]` 是否存在于 `evidence` 中；更严格的做法是对答案逐句做 NLI / LLM-as-a-Judge 忠实度核验，检测“引用了真实文档 ID 但歪曲了文档数值”的隐蔽幻觉（见 `eval.llm-as-judge`）。
- **并发子查询与预算护栏**：当第 1 跳拆解出多条互不依赖的子查询时，用线程池并发检索；同时在跳数上限之外增加总 token 预算与端到端超时控制（见 `infra.cost-latency`）。
