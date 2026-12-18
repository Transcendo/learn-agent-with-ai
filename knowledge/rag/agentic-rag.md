---
id: rag.agentic-rag
title: Agentic RAG
level: L3
prerequisites: [rag.retrieval, agent.tool-use]
tags: [agentic-rag, iterative-retrieval, self-rag, crag, adaptive-rag, multi-hop, routing]
interview_weight: medium
sources:
  - id: src.paper-agentic-rag-survey
  - id: src.paper-self-rag
  - id: src.paper-crag
  - id: src.paper-ircot
  - id: src.paper-flare
  - id: src.paper-adaptive-rag
  - id: src.anthropic-building-effective-agents
  - id: src.rag-techniques
    path: all_rag_techniques/Agentic_RAG.ipynb
related_questions: [q.rag.0018, q.rag.0019, q.rag.0022]
related_exercises: [ex.rag.agentic-multihop]
status: reviewed
updated: 2026-12-18
---

## TL;DR

Agentic RAG 把检索从固定流水线中的一个步骤，变成 Agent 可以**按需调用的工具**。模型自己决定：要不要检索、用什么查询、查哪个数据源、结果够不够、是否需要换个角度再查一轮，直到能够作答为止。它适合多跳问题、需要多个数据源或需要核验的问题，代价是更高的延迟和成本，以及更低的可预测性。

## 为什么需要它

传统 RAG 隐含了几个假设，而这些假设经常不成立：

- **每个问题都需要检索**：寒暄、常识问题、纯计算问题强行检索，只会引入噪声。Self-RAG 的出发点之一，就是不加区分地检索固定数量的段落会损害效果。
- **检索一次就够**：多跳问题中，下一步查什么取决于上一步查到了什么。IRCoT 指出，这种情况下“检索一次再阅读”不够用。
- **只有一个数据源**：真实系统往往同时有向量库、关系数据库、网页搜索和内部 API。
- **检索结果一定有用**：检索错误时，模型仍然会基于错误资料作答。CRAG 正是针对“检索出错时怎么办”提出的。

## 核心原理

按“控制权交给模型的程度”从低到高排列：

1. **路由**（routing）：用分类器或 LLM 为每个问题选择数据源或策略。Adaptive-RAG 训练一个小模型判断问题复杂度，在“不检索 / 单步检索 / 多步迭代检索”之间切换。
2. **主动与迭代检索**：
   - IRCoT：思维链每写出一句，就用这句话作为查询检索一次，检索结果再引导下一步推理。
   - FLARE：先预测下一句；如果其中包含低置信度的 token，就用这句话（遮掉低置信度部分，或据此生成问题）作为查询去检索，然后重新生成这一句。
3. **自我评估与纠正**：
   - Self-RAG：训练模型输出特殊的反思 token（reflection tokens），用来判断“是否需要检索”“检索到的段落是否相关”“生成内容是否得到支持”“回答是否有用”。
   - CRAG：用一个轻量检索评估器给检索结果打出置信度，并据此触发三种动作：结果可靠（Correct）时，对文档做“分解再重组”的精炼；结果不可靠（Incorrect）时，丢弃检索结果，改用网页搜索；介于两者之间（Ambiguous）时，两种来源结合使用。
4. **完全的 Agent 循环**：检索类工具（`search_kb`、`run_sql`、`web_search`、`read_doc`）放进工具调用循环（→ `agent.loop`、`agent.react`），由模型规划、调用、观察、再决策。
5. **多智能体**：由规划者、检索者、核验者分工协作（Agentic RAG 综述中的多智能体和分层架构）。

```mermaid
flowchart LR
  Q["问题"] --> RT{"路由：需要检索吗？查哪里？"}
  RT -->|"简单"| D["直接回答 / 单次 RAG"]
  RT -->|"复杂"| AG["Agent（LLM）"]
  AG -->|"工具调用"| T["search_kb / run_sql / web_search"]
  T -->|"带 id 的精简结果"| EV{"证据够了吗？"}
  EV -->|"不够：改写查询或换数据源"| AG
  EV -->|"够了"| G["生成答案 + 引用"] --> V["引用核验（可选）"]
  AG -.->|"步数 / 预算 / 超时"| FB["基于已有证据作答，并说明不确定之处"]
```

```python
TOOLS = [search_kb, run_sql, web_search]          # 每个工具都有清晰的描述和参数 schema

def agentic_rag(question, user, max_steps=6):
    if router(question) == "simple":              # 简单问题走单次 RAG 快速通道
        return basic_rag(question, user)
    messages, evidence, seen = [system(RULES), user_msg(question)], {}, set()
    for _ in range(max_steps):
        resp = llm(messages, tools=TOOLS)
        messages.append(resp)
        if not resp.tool_calls:
            return verify_citations(resp.text, evidence)       # 每个结论都要对应证据 id
        for call in resp.tool_calls:
            key = normalize(call)
            if key in seen:                                    # 重复查询检测，防止原地打转
                result = "重复查询：请换一个角度或换一个数据源"
            else:
                seen.add(key)
                hits = execute(call, acl=user.groups)          # 权限在工具层强制过滤
                evidence.update({h.id: h for h in hits})
                result = format_hits(hits, max_chars=4000)     # 截断，只保留 id、来源、摘要
            messages.append(tool_result(call.id, result))
    return answer_from_evidence(question, evidence, partial=True)
```

`RULES` 通常写明：资料不足时才检索；每次检索换一个角度；结论必须标注证据 id；找不到就如实说明。

## 关键细节与变体

- **训练式与提示式**：Self-RAG 需要训练模型生成反思 token，CRAG 需要训练检索评估器。工程上更常见的做法，是用提示词加原生工具调用实现类似的逻辑：决定是否检索、评估结果、决定是否重试。后者实现成本低，但更依赖模型能力，也更需要评测来验证。
- **检索工具的设计**：返回精简的结果（id、来源、标题、片段、分数），支持过滤参数（时间、文档类型）和分页，工具描述要写清适用范围。工具输出过长会迅速撑爆上下文（→ `prompt.context-engineering`）。
- **证据管理**：维护一个去重的证据池，必要时压缩或摘要，最终答案只引用池中的证据。
- **Workflow 还是 Agent**：固定执行“检索 → 评估 → 不合格就再检索一次”的流程，本质上是 workflow。只有当模型动态决定下一步做什么时，才是 agent。能用 workflow 解决的问题，优先用 workflow（见 `agent.overview`）。
- **相关形态**：GraphRAG 适合实体关系推理和全局汇总（→ `rag.graph-rag`）；Deep Research 类系统可以看作 Agentic RAG 的长程形态（→ `sysdesign.deep-research`）。

## 工程实践与权衡

| 维度 | 传统 RAG | Agentic RAG |
|---|---|---|
| 延迟与成本 | 低，可预估 | 高，随步数变化 |
| 多跳与多源问题 | 弱 | 强 |
| 可预测性与可调试性 | 高 | 低，需要轨迹级 trace |
| 失败模式 | 召回不到、答错 | 另外还有原地打转、过度检索、跑偏、提示注入 |
| 评测 | 主要看答案和检索指标 | 还要评估轨迹 |

- **用路由控制成本**：简单问题走单次 RAG 快速通道，只有复杂问题才进入 Agent 循环。
- **硬性上限**：步数、工具调用次数、token 或费用预算、超时。超出上限时，基于已有证据给出部分答案，并说明哪些地方不确定。
- **防止原地打转**：检测相同或高度相似的查询；连续几次检索都没有新证据时，强制收敛。
- **正确性保障**：做引用核验，检查每个结论是否都有证据支持；把时间表达（如“上季度”）解析成具体日期，作为过滤条件。
- **安全**：网页搜索结果和文档内容可能包含提示注入，检索工具只读，权限在工具层强制执行（→ `agent.safety`）。
- **评测**：除了最终答案的正确性，还要看轨迹指标：检索次数、无效检索比例、是否检索到必要的证据、成本和延迟分布（→ `eval.agent-eval`）。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：死跑满跳数 + 证据不去重 + 无重复查询熔断 + 缺证据依然自由生成（极易张冠李戴）
def multihop_bad(question, retriever, llm, max_hops=3):
    q, pool = question, []
    for _ in range(max_hops):                             # 隐患1：1 跳就够也硬跑满 3 跳，延迟成本白翻 3 倍
        pool.extend(retriever.search(q, top_k=3))         # 隐患2：重复文档挤爆上下文；无停滞检测原地打转
        q = llm(f"根据已有资料改写下一跳查询：{pool}\n问题：{question}")
    return llm(f"请尽量回答问题：{question}\n资料：{pool}") # 隐患3：断链缺桥接时照样编造近似实体数据

# Production Pattern：去重合并 + 零证据保护自评 + 1 跳早停 + 停滞/跳数熔断拒答 + 落地引用过滤
def multihop_prod(question, retriever, reasoner, max_hops=3, top_k=3, max_chunks=6):
    queries = decompose_query(reasoner, question, max_subqueries=3)
    pool, seen = [], set()
    for hop in range(1, max_hops + 1):
        seen.update(normalize_query(q) for q in queries)
        hits = [with_hop(c, hop) for q in queries for c in retriever.search(q, top_k=top_k)]
        pool = dedupe_and_merge(pool, hits, max_chunks=max_chunks)    # 按 doc_id 保最高分与首次跳数
        grade = assess_evidence(reasoner, question, pool)             # 零证据时强制 sufficient=False
        if grade.sufficient:                                          # 证据充分立刻早停
            ans = reasoner.synthesize(question, pool)
            return {"answer": ans, "abstained": False, "citations": extract_grounded_citations(ans, pool)}
        nxt = grade.rewritten_query
        if hop == max_hops or not nxt or normalize_query(nxt) in seen:
            return {"answer": f"证据不足（缺失：{grade.missing_info}），拒绝编造。", "abstained": True, "citations": []}
        queries = [nxt]
```

### 工程参考量级

以下为 Agentic 多跳检索的延迟累加、成本倍率与护栏阈值的典型生产量级与推导公式（非特定论文跑分）：

| 维度 | 典型工程量级 / 推导公式 | 工程解读 |
|---|---|---|
| **串行多跳总延迟** | $T_{\text{total}} \approx T_{\text{decomp}} + H \cdot (T_{\text{ret}} + T_{\text{grade}}) + T_{\text{syn}}$ | 轻量模型自评（`250–600 ms`）+ 检索（`30–120 ms`）+ 强模型合成（`1.0–2.5 s`）：`1` 跳早停约 `1.5–3.2 s`，`3` 跳约 `2.5–5.5 s`；若拆解与自评也用重模型，3 跳常飙至 `6–15 s` |
| **路由分流对均值成本的影响** | $\bar{C} = (1 - \alpha)\cdot 1 + \alpha \cdot M_{\text{agent}}$（$\alpha$ 为进入多跳循环的流量占比） | 未分流（$\alpha=1$）时全量成本常为单跳 RAG 的 **`2.5–6×`**；若前置路由将 `70%–85%` 简单题分流至单跳快通道（$\alpha=0.15\text{–}0.30$），全量均值成本倍率可压回 **`1.3–2.0×`** |
| **关键护栏默认阈值** | `max_hops = 3–4`；单跳 `max_subqueries = 2–3`（并发检索）；证据池 `max_chunks = 6–10` | 超过 4 跳后召回边际收益骤降而跑偏风险剧增；单跳复合子查询并发执行可避免多 1 跳串行耗时 |
| **停滞与预算熔断** | 规范化查询重复 `1` 次或连续 `2` 跳 `new_doc_ids == []` 立即熔断；单请求硬超时 `10–25 s` | 触发熔断走确定性拒答模板，**严禁再调自由生成模型凑字数** |
| **自评器误差的非对称代价** | 假阳性（缺证据误判充分）→ 静默幻觉；假阴性（充分误判不足）→ 多跑 `1–2` 跳延迟与费用 | 需在“充分 / 缺桥接 / 不可答”三分类集上单独校准自评器，高敏业务宁可多查一跳或拒答也不放行缺桥接合成 |

## 常见误区

- **Agentic RAG 一定比传统 RAG 好**：对简单的 FAQ 类问题，它只会更慢、更贵、更不稳定。
- **多检索一次就是 Agentic**：区别在于控制权是否交给了模型，而不在于检索次数。
- **没有终止条件**：只依赖模型自己判断“够了”，会导致成本失控。
- **只堆 Agent 逻辑，不改善底层检索**：检索工具本身质量差时，Agent 只会反复检索，仍然拿不到证据。
- **只评最终答案**：答对了，也可能经历了 10 轮无效检索，成本和延迟都不可接受。

## 面试视角

- 高频问法：
  - “什么是 Agentic RAG？和传统 RAG 的本质区别是什么？什么时候用？”（→ `q.rag.0018`）
  - “设计一个能回答多跳问题的 Agentic RAG，怎么控制成本和防止失控？”（→ `q.rag.0019`）
  - “从零实现一个确定性的 Agentic 多跳检索闭环，如何处理 1 跳早停、跨跳证据去重与停滞熔断拒答？”（→ `q.rag.0022`）
- 回答框架：**传统 RAG 的隐含假设及其失效场景 → 控制权谱系（路由 → 迭代检索 → 自我纠正 → 完全 Agent） → 代表方法的机制（Self-RAG、CRAG、IRCoT） → 工具与证据设计 → 上限、去重、路由等控制手段 → 轨迹级评测 → 什么时候不该用**。

## 动手

- **从零实现实验 `ex.rag.agentic-multihop`**（`exercises/rag/agentic-multihop/`，约 60 分钟，纯 Python 3.9+ 标准库，对应实战编码题 `q.rag.0022`）：在 18 篇企业内部工程文档上实现 `decompose_query`、`assess_evidence`、`dedupe_and_merge` 与 `run_agentic_rag`，亲手打通 6 类典型轨迹（1 跳早停、复合拆解、2 跳/3 跳桥接、断链不可答拒答、重复查询停滞熔断）与幻觉引用过滤。在作答目录运行验收与轨迹对比：`python3 -m unittest discover -s tests -t .`（22 条用例）与 `python3 demo.py`。
- **延伸参考**：参考 RAG_Techniques 中的 `Agentic_RAG`、`self_rag`、`crag` 等 notebook；也可以尝试在 `ex.rag.agentic-multihop` 的进阶任务中增加“连续 2 跳无新文档入池（`new_doc_ids == []`）”的语义停滞熔断与前置复杂度路由。

## 参考来源

- [Agentic Retrieval-Augmented Generation: A Survey on Agentic RAG](https://arxiv.org/abs/2501.09136) — `src.paper-agentic-rag-survey`（架构分类：单智能体、多智能体、分层、纠正式、自适应等）
- [Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection](https://arxiv.org/abs/2310.11511) — `src.paper-self-rag`
- [Corrective Retrieval Augmented Generation](https://arxiv.org/abs/2401.15884) — `src.paper-crag`
- [Interleaving Retrieval with Chain-of-Thought Reasoning (IRCoT)](https://arxiv.org/abs/2212.10509) — `src.paper-ircot`
- [Active Retrieval Augmented Generation (FLARE)](https://arxiv.org/abs/2305.06983) — `src.paper-flare`
- [Adaptive-RAG](https://arxiv.org/abs/2403.14403) — `src.paper-adaptive-rag`（按问题复杂度选择检索策略）
- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（workflow 与 agent 的区分）
- [RAG_Techniques · Agentic_RAG](https://github.com/NirDiamant/RAG_Techniques/blob/main/all_rag_techniques/Agentic_RAG.ipynb) — `src.rag-techniques`
