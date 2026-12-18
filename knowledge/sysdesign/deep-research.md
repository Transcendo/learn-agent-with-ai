---
id: sysdesign.deep-research
title: 案例：Deep Research
level: L3
prerequisites: [sysdesign.method, rag.agentic-rag]
tags: [system-design, deep-research, multi-agent, orchestrator-worker, citation, factuality, web-search]
interview_weight: medium
sources:
  - id: src.anthropic-multi-agent-research
  - id: src.cognition-dont-build-multi-agents
  - id: src.paper-storm
  - id: src.paper-deep-research-agents-survey
  - id: src.open-deep-research
  - id: src.paper-alce
  - id: src.paper-factscore
  - id: src.paper-browsecomp
  - id: src.paper-gaia
related_questions: [q.sysdesign.0011, q.sysdesign.0012, q.agent.0073, q.rag.0022]
related_exercises: [ex.agent.subagent-handoff, ex.rag.agentic-multihop]
status: reviewed
updated: 2026-12-18
---

## TL;DR

Deep Research 系统接收一个开放的研究问题，经过“**规划 → 多轮搜索与阅读 → 整理证据 → 综合写作 → 引用核验**”，在几分钟到几十分钟内产出一份带引用的报告。它是 Agentic RAG 的长程形态。设计难点有四个：搜索路径无法事先确定、信息源质量参差不齐、长任务的成本和上下文控制、以及“报告写得好不好”很难评测。本文按 `sysdesign.method` 的六步走一遍。

## 为什么需要它

普通 RAG 或单次搜索只能回答“答案就在某一两个页面里”的问题。真实的研究问题，比如“对比三家竞品近两年的定价策略变化”，需要拆成多个子问题，读几十个来源，发现新线索后调整方向，最后把分散的信息组织成结构化的结论。研究过程是路径依赖的：下一步查什么，取决于这一步查到了什么，没法画成固定流程图。这正是 agent 适合的场景（→ `agent.overview`）。

## 核心原理

### 1. 需求澄清

| 问题 | 影响 |
|---|---|
| 用户是谁？报告用来做什么决策？ | 决定深度、语气和对错误的容忍度 |
| 信息源：只用公开网页，还是也接内部文档、数据库、付费数据？ | 决定工具集、权限和合规要求 |
| 时效：需要最近几天的信息吗？ | 决定是否必须实时搜索，缓存能保留多久 |
| 时间与成本预算：同步等待，还是后台任务？单个报告的预算上限？ | 决定 agent 数量、模型选择和交互方式 |
| 输出：多长？什么结构？引用要精确到段落吗？ | 决定写作和引用流程 |
| 问题是否模糊？ | 决定开始前要不要先向用户确认研究范围 |

### 2. 方案选型

- **单次搜索 + 总结**：适合事实型问题，便宜快速，但无法处理多面向的问题。
- **固定流水线**（拆子问题 → 并行搜索 → 汇总）：可控、成本可预估，但发现新线索后不会调整方向。
- **单 agent 循环**：模型自己决定搜什么、读什么、何时停止。上下文共享，决策连贯，但所有内容都挤在一个上下文里，串行执行也慢。
- **多 agent（orchestrator-worker）**：主 agent 制定计划并拆分任务，子 agent 各自在独立的上下文中并行搜索，只把压缩后的结论交回。

多 agent 适合**广度优先、子问题相互独立**的研究，例如“列出某个行业所有公司的某项信息”。Anthropic 报告，其多 agent 研究系统在内部评测上明显优于单 agent，但 token 消耗约为普通对话的 15 倍，只有任务价值够高才划算。Cognition 则提醒：子 agent 之间看不到彼此的上下文，容易做出互相冲突的决定；子任务之间依赖很强时，单 agent 更稳。面试中要说清：**按问题类型选择，或者让主 agent 根据复杂度决定派出几个子 agent**。

### 3. 架构与数据流

```mermaid
flowchart TB
  U["用户问题"] --> CL["澄清：确认范围，生成研究简报"]
  CL --> LEAD["主 agent：规划、派发、判断是否继续"]
  LEAD -->|"子任务：目标、范围、输出格式、预算"| W1["子 agent 1"]
  LEAD --> W2["子 agent 2"]
  LEAD --> W3["子 agent N"]
  W1 & W2 & W3 <--> TOOLS["工具：网页搜索、抓取与解析、内部检索、代码执行"]
  W1 & W2 & W3 -->|"写入笔记与来源（带 id）"| EV[("证据库：来源、摘录、可信度")]
  W1 & W2 & W3 -->|"压缩后的结论 + 证据 id"| LEAD
  LEAD -->|"证据足够或预算用完"| WR["写作：提纲 → 分节写作"]
  EV --> WR
  WR --> CIT["引用核验：每个论断对应到具体来源"]
  CIT --> R["报告 + 引用 + 未解决的问题"]
  LEAD -.-> MEM[("计划与进度持久化，支持断点续跑")]
  LEAD -.-> TR["Tracing、成本计量"]
```

### 4. 关键组件深挖

1. **规划与任务派发**：主 agent 先写出研究计划，并保存到外部存储，防止上下文过长被截断后丢失。派给子 agent 的任务要写清**目标、范围边界、输出格式、建议的工具和来源**；只写一句“研究一下半导体短缺”，子 agent 之间就会重复工作或遗漏。按问题复杂度给出投入规则（简单事实只用一个 agent、少量工具调用；复杂研究才派出多个子 agent），否则模型容易在简单问题上过度投入。
2. **搜索与阅读**：先用简短、宽泛的查询了解全貌，再逐步收窄；并行发起多个工具调用以降低耗时。抓取到的页面要清洗（去掉导航、广告），按段落存入证据库并分配 id，交给模型的只有精简摘录。STORM 的思路也值得借鉴：从多个视角提问，先汇总资料、生成提纲，再写正文。
3. **信息源质量**：给来源打可信度标签（官方文档、论文、监管文件、主流媒体、个人博客、内容农场）。Anthropic 在人工测试中发现，早期 agent 倾向于选择 SEO 优化过的内容农场，而不是排名较低但更权威的来源，于是在提示词中加入了来源质量的判断规则。关键论断最好有两个以上独立来源，相互矛盾时要在报告中说明。
4. **综合与引用**：先生成提纲，再按节写作，每节只使用证据库中的材料。写完后单独做一遍引用核验：每个论断是否都有引用，且能被所引来源支持（引用召回）；每条引用是否真的与它所附的论断相关（引用精确度）。ALCE 用自动方法度量这两项。Anthropic 的系统用一个专门的引用 agent 在报告完成后补充和定位引用。
5. **长任务的可靠性**：任务可能运行几十分钟，中途出错不能从头再来。持久化计划、进度和证据，支持从断点恢复；工具失败时告诉模型，让它换一种方式；子 agent 的大段产出直接写入存储，只把引用传回主 agent，避免层层转述造成信息丢失。

### 5. 评测与上线

- **尽早开始，从小样本做起**：先用约 20 个代表真实使用的问题，观察每次修改的影响，而不是等几百条的大评测集。
- **LLM 评审加 rubric**：按事实准确性（论断与来源是否一致）、引用准确性（引用是否支持论断）、完整性（是否覆盖了要求的各个方面）、来源质量、工具使用效率打分；有明确答案的问题直接判断对错。评审要先和人工标注对齐（→ `eval.llm-as-judge`）。
- **细粒度事实性**：借鉴 FActScore，把报告拆成原子事实，逐条检查是否被来源支持。
- **覆盖度**：由领域专家为每个问题列出“必须提到的要点”清单，计算覆盖比例。
- **公开基准作参考**：BrowseComp 测试能否找到难以检索的信息，GAIA 测试通用助手的多步工具使用。它们都是短答案，不衡量长报告的写作质量。
- **人工评测不可少**：人能发现自动评测漏掉的问题，比如来源选择偏差、对冷门问题的编造。
- **线上指标**：完成率、单报告成本和耗时分布、用户追问或重新生成的比例、引用点击率、用户纠错反馈。
- **发布**：任务运行时间长，发布新版本时可能有大量任务正在执行。新旧版本要并存，逐步切换流量。

### 6. 风险与权衡

| 风险 | 缓解手段 |
|---|---|
| 编造事实或引用 | 证据库约束写作、引用核验、无法核实的内容明确标注 |
| 低质量或带偏见的来源 | 来源分级、关键论断多源交叉、报告中列出来源清单 |
| 网页中的提示注入 | 抓取内容视为不可信数据；研究 agent 只读，不持有写权限或敏感凭证 |
| 成本失控 | 按复杂度分配投入、全局 token 和工具调用预算、子 agent 用较便宜的模型 |
| 过度搜索或原地打转 | 步数上限、重复查询检测、“连续几轮没有新证据就收敛” |
| 信息过时 | 记录来源发布时间，报告注明检索日期 |
| 版权与合规 | 只做摘要和短引用，遵守站点的抓取规则，内部数据按权限过滤 |

## 关键细节与变体

- **同步还是异步**：几分钟以内可以流式展示进度；更长的任务做成后台作业，完成后通知用户。
- **中间结果可见**：展示研究计划和已读来源，允许用户中途修正方向，能减少无效研究。
- **内部数据研究**：接入内部知识库时，检索工具必须按用户权限过滤，报告缓存也要按权限隔离（→ `sysdesign.enterprise-rag`）。
- **开源参考实现**：open_deep_research（基于 LangGraph，可配置模型和搜索工具）、STORM（偏重长文写作）。

## 工程实践与权衡

- **复杂度要逐步增加**：先做单 agent 加搜索工具，建立评测基线；只有当广度类问题明显受限于上下文或耗时，再引入多 agent。
- **成本与质量的取舍**：token 投入和研究质量强相关，但不是越多越好。用评测找到每类问题的合理预算。
- **调试靠完整 trace**：用户反馈“明显的信息没找到”时，要能看出是查询写得差、来源选错了，还是工具失败。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：无预算与跳数限制、子代理原始网页直塞主上下文、写完报告不核验引用
def research_bad(question: str) -> str:
    raw_pages = []
    for subq in llm.plan(question):                       # 无数量/跳数/重复查询保护，易爆炸空转
        raw_pages.append(fetch_raw_html(web_search(subq))) # 数万 token 原始网页直接污染主上下文
    return llm.write_report(question, raw_pages)           # 无证据 ID，引用极易编造或张冠李戴

# ✅ Production Pattern：分级预算 + 只读隔离探索子代理 + 证据去重池 + 停滞熔断 + 引用核验
def research_prod(question: str, budget: ResearchBudget) -> Report:
    evidence_pool: dict[str, EvidenceItem] = {}
    seen_queries: set[str] = set()
    for _hop in range(1, budget.max_hops + 1):
        subtasks = lead_agent.plan_next(question, summarize_pool(evidence_pool), max_workers=budget.max_workers)
        fresh = [t for t in subtasks if norm(t.query) not in seen_queries]
        if not fresh:                                     # 重复查询停滞，立即收敛不烧预算
            break
        seen_queries.update(norm(t.query) for t in fresh)
        reports = run_isolated_readonly_workers(fresh, max_chars_each=1200) # 独立窗口吸收噪声，仅回传紧凑结论
        added = merge_dedupe_evidence(evidence_pool, reports, max_items=budget.max_evidence)
        if lead_agent.is_sufficient(question, evidence_pool) or added == 0:
            break                                         # 证据已足或本跳无新增证据即停止
    draft = writer_agent.compose_by_outline(question, evidence_pool)
    verified = citation_verifier.audit(draft, evidence_pool)  # 核验每条论断均指向真实且支持的证据 ID
    return verified.with_unresolved_gaps(question, evidence_pool)
```

### 工程参考量级

> 以下公式与参考区间用于 Deep Research 的并发编排、预算分级与子代理回传裁剪设计。

- **多 Agent 成本与墙钟耗时公式**：若主代理分 `H` 轮、每轮并行派发 `W` 个平均消耗 `T_worker` tokens 的子代理，则总 token 消耗约为 `T_total ≈ T_lead + H × W × T_worker`，而并行时的端到端墙钟耗时约为 `Σ_h (t_lead + max_i t_worker,i) + t_write + t_cite`。多 Agent 本质是用更高的总 token 投入（Anthropic 报告其多智能体研究系统约达普通对话的 **15×**）换取广度覆盖与并行墙钟压缩，因此必须按问题复杂度分级派发。
- **按复杂度分级投入参考量级**：

| 问题复杂度 | 推荐模式 | 典型并行度 × 跳数 | 典型端到端耗时 | 关键控制阀 |
|---|---|---|---|---|
| 单点事实核查 | 单 Agent / 单跳搜索 | 1 × (1–2 跳) | 5–20 s | 首跳充分即提前收敛，不派子代理 |
| 2–3 跳桥接或对比 | Agentic 多跳检索 | 1–2 × (2–3 跳) | 15–60 s | 证据去重池 + 重复查询/最大跳数熔断拒答 |
| 开放广度深度研究 | Orchestrator-Worker 多 Agent | 3–8 并行 × (2–4 轮) | 2–15 min（后台流式进度） | 全局 Token 预算 + 持久化断点续跑 + 专用引用核验 |

- **子代理上下文隔离压缩量级**：单个只读探索子代理吸收的原始网页与检索片段通常达 **2K–20K tokens**，回传主代理的结构化摘要应约束在 **200–600 tokens**（压缩比约 **5×–20×**），大段摘录按 ID 写入外部证据库（Pass-by-Reference），避免主代理上下文快速腐化；冷启动离线评测集用 **20–30 个**代表性研究问题即可稳定捕捉迭代差异。

## 常见误区

- **上来就设计十几个专职 agent**：没有说明为什么单 agent 不够，也没考虑子 agent 之间的协调成本。
- **引用只是格式**：没有核验，引用和论断对不上。
- **只评测最终报告的“看起来好不好”**：缺少事实性、引用准确性和覆盖度的分项指标。
- **忽视成本**：没有预算上限，一个问题跑出不可接受的费用。
- **把网页内容当可信输入**。

## 面试视角

- 高频问法：“设计一个 Deep Research 产品，输入研究问题，输出带引用的报告”（→ `q.sysdesign.0011`）；“为投研团队设计一个同时查内部资料和公开信息的研究助手，怎么控制成本、怎么评测”（→ `q.sysdesign.0012`）；“实战编码：实现主从 Agent 上下文隔离派发、只读工具剥离与结构化摘要渐进裁剪”（→ `q.agent.0073`）；“实战编码：实现子查询拆解、证据充分性自评与重复查询/最大跳数熔断的 Agentic 多跳检索闭环”（→ `q.rag.0022`）。
- 回答框架：**澄清（信息源、时效、预算、输出）→ 单 agent 与多 agent 的选型理由 → 架构图 → 深挖规划派发、来源质量、引用核验中的一两项 → 分项评测 → 风险与失败模式**。

| 维度 | 初级回答 | 资深回答 |
|---|---|---|
| 选型 | 直接上多 agent | 按问题类型论证，给出单 agent 与多 agent 的适用条件和成本 |
| 搜索 | “调用搜索 API” | 查询由宽到窄、并行调用、来源分级、多源交叉 |
| 引用 | “让模型标注来源” | 证据库 + 引用核验，分别度量引用精确度和召回 |
| 成本 | 很少涉及 | 按复杂度分配投入、预算上限、模型分级、断点续跑 |
| 评测 | “人工看看报告” | 小样本起步、LLM 评审 rubric、原子事实核验、覆盖清单、人工抽检 |
| 风险 | 只提幻觉 | 注入、来源偏差、过时信息、版权与权限 |

## 动手

- **实验 `ex.agent.subagent-handoff`**（`exercises/agent/subagent-handoff/`，约 60 分钟）：用纯 Python 标准库实现 Orchestrator-Subagent 只读上下文隔离与结构化 JSON 摘要回传（含写工具双层剥离、步数耗尽 `partial` 优雅降级、保合法 JSON 渐进裁剪与并发派发），在模拟仓库上量化对比单 Agent 与主从模式的主上下文峰值节省率与噪声污染率（19 个验收测试）。
- **实验 `ex.rag.agentic-multihop`**（`exercises/rag/agentic-multihop/`，约 60 分钟）：在 18 篇企业文档上从零实现 Agentic 多跳检索闭环（初始子查询拆解、跨跳证据池去重合并、零证据保护自评、提前收敛以及最大跳数/重复查询停滞熔断拒答），对比单跳检索与多跳闭环在 2 跳/3 跳桥接与断链不可答场景上的轨迹表现（22 个验收测试）。

## 参考来源

- [How We Built Our Multi-Agent Research System](https://www.anthropic.com/engineering/multi-agent-research-system) — `src.anthropic-multi-agent-research`（orchestrator-worker 架构、任务派发、按复杂度分配投入、来源质量、引用 agent、评测与发布经验）
- [Don't Build Multi-Agents](https://cognition.com/blog/dont-build-multi-agents) — `src.cognition-dont-build-multi-agents`（多 agent 的上下文共享问题）
- [STORM](https://arxiv.org/abs/2402.14207) — `src.paper-storm`（多视角提问、先提纲后写作）
- [Deep Research Agents: A Systematic Examination And Roadmap](https://arxiv.org/abs/2506.18096) — `src.paper-deep-research-agents-survey`
- [open_deep_research](https://github.com/langchain-ai/open_deep_research) — `src.open-deep-research`
- [ALCE: Enabling LLMs to Generate Text with Citations](https://arxiv.org/abs/2305.14627) — `src.paper-alce`（引用质量评测）
- [FActScore](https://arxiv.org/abs/2305.14251) — `src.paper-factscore`（原子事实级事实性评测）
- [BrowseComp](https://arxiv.org/abs/2504.12516) — `src.paper-browsecomp`
- [GAIA](https://arxiv.org/abs/2311.12983) — `src.paper-gaia`
