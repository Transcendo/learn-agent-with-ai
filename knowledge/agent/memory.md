---
id: agent.memory
title: 记忆
level: L2
prerequisites: [agent.loop]
tags: [memory, short-term-memory, long-term-memory, compaction, episodic, semantic, procedural]
interview_weight: high
sources:
  - id: src.lilianweng-agent
    anchor: "Component Two: Memory"
  - id: src.anthropic-context-engineering
  - id: src.paper-coala
  - id: src.paper-generative-agents
  - id: src.paper-memgpt
  - id: src.ms-ai-agents-for-beginners
    path: 13-agent-memory
  - id: src.hello-agents
    path: docs/chapter8
related_questions: [q.agent.0016, q.agent.0017, q.agent.0018]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

Agent 的**记忆（Memory）** 指让它在单次上下文窗口之外保留并重新利用信息的机制。**短期记忆**就是当前上下文（对话历史、工具结果、任务进度），受窗口大小和注意力的限制；**长期记忆**保存在外部（向量库、数据库、文件），需要设计“写什么、怎么检索、何时更新和遗忘”。LLM 本身没有状态，所谓记忆，本质上是**决定每一轮把哪些信息放进上下文**。

## 为什么需要它

- **LLM 无状态**：每次调用只能看到这次传入的上下文，上一轮对话之所以“记得”，是因为应用把历史一起传了进去。
- **上下文有限，而且会“腐烂”**：即使窗口很大，token 越多，模型准确利用其中信息的能力也越弱（context rot）。所以不能把所有东西都塞进去，上下文应该被当作有限的注意力预算。
- **实际需求**：长任务中要记住进度和关键决策；跨会话要记住用户偏好；还要能从过去的经验和失败中学习（见 `agent.reflection`）。

## 核心原理

### 1. 两种分类视角

**按时间跨度**：短期记忆（in-context）对应上下文窗口；长期记忆对应外部存储 + 检索。Lilian Weng 用人类记忆做了类比：感觉记忆大致对应输入的嵌入表示，短期记忆对应上下文学习，长期记忆对应可以快速检索的外部向量存储。

**按内容**（CoALA 框架，借鉴认知科学）：

| 类型 | 存什么 | 例子 |
|---|---|---|
| 工作记忆（working） | 当前决策需要的信息 | 当前上下文、任务进度 |
| 情景记忆（episodic） | 过去发生的具体经历 | 上次部署失败的经过、Reflexion 的反思 |
| 语义记忆（semantic） | 关于世界或用户的事实 | “用户偏好 Python”、领域知识 |
| 程序性记忆（procedural） | 怎么做事 | 系统提示、技能与代码，乃至模型权重 |

### 2. 记忆的三类操作

写入（何时写、写什么）、检索（取回哪些、取多少）、管理（更新、合并、遗忘）。

```mermaid
flowchart LR
  subgraph CW["上下文窗口（短期 / 工作记忆）"]
    SP["系统提示"]
    H["近期对话与工具结果"]
    R["取回的记忆"]
  end
  H -->|"压缩：摘要 / 清理旧工具结果"| H
  CW -->|"写入：抽取要点 / 记笔记"| LTM[("长期记忆：向量库 / 数据库 / 文件")]
  LTM -->|"检索：相关性 + 时近性 + 重要性"| R
```

### 3. 短期记忆：管理上下文

- **截断 / 滑动窗口**：实现简单，但会丢掉早期的目标和关键约束。
- **压缩（compaction）**：接近上限时，把历史总结成高保真摘要，用摘要开启新的上下文。摘要要保留目标、关键决策、未解决的问题和约束，丢弃冗余的工具输出。
- **清理工具结果**：很早之前的原始工具输出通常不需要再看，可以删除或替换成简短的引用，需要时再重新读取。
- **结构化笔记（agentic memory）**：Agent 定期把进度和要点写到上下文之外（如进度文件、todo 列表），上下文重置后再读回来。
- **子代理**：把需要大量探索的子任务交给拥有独立上下文的子代理，主上下文只接收精炼后的结论。

### 4. 长期记忆：外部存储与检索

- **存储**：向量库（语义检索）、关系库或键值库（结构化事实，例如用户档案）、图（实体关系）、文件系统（笔记，用目录组织）。
- **写入方式**：每轮或会话结束时自动抽取；或者给模型一个记忆工具，由它显式写入。
- **检索打分**：Generative Agents 把三项归一化后加权求和：**相关性**（与当前查询的嵌入相似度）、**时近性**（距上次被访问的时间按指数衰减）和**重要性**（写入时由 LLM 打分）。它还会定期做“反思”，把多条观察归纳成更高层的结论，作为新的记忆存入。
- **分层管理**：MemGPT 借鉴操作系统的分层存储，把上下文分为主上下文（类似内存）和外部存储（类似磁盘）。模型通过函数调用自己在两层之间搬运信息；上下文接近上限时，系统先发出提醒，再把旧消息换出，并维护一份递归摘要。

```python
def retrieval_score(mem, query_vec, now, w=(1.0, 1.0, 1.0)):
    relevance  = cosine(query_vec, mem.vec)
    recency    = DECAY ** hours_between(mem.last_accessed, now)  # 0 < DECAY < 1
    importance = mem.importance                                 # 写入时由 LLM 打分
    # 实际实现中，三项要先在候选集合内归一化到 [0, 1]
    return w[0] * relevance + w[1] * recency + w[2] * importance
```

## 关键细节与变体

- **记忆与 RAG 的区别**：RAG 通常检索相对静态、由他人编写的知识库；记忆是 Agent 在交互中自己产生、并且不断变化的数据，因此有写入、冲突和遗忘的问题。两者的技术栈可以复用（例如都用向量检索）。
- **预加载与按需检索**：每轮自动检索并注入，还是给 Agent 工具让它自己决定何时查？常见的是混合方式：少量关键信息（如项目说明文件、用户核心档案）一开始就放进上下文，其余通过轻量引用（文件路径、查询）按需加载。
- **冲突与更新**：新信息与旧记忆矛盾时（例如“用户搬家了”），应该更新旧记忆或标记失效，而不是简单追加一条新的。为每条记忆保留时间戳和来源。
- **作用域**：用户级、会话级、任务级和全局共享的记忆要分开管理，多租户之间必须严格隔离。
- **长上下文不能代替记忆**：更大的窗口仍然有 context rot、成本和延迟的问题，跨会话的信息也仍然需要持久化。

## 工程实践与权衡

| 问题 | 做法 |
|---|---|
| 写什么 | 只写稳定、可复用、以后用得上的信息；区分事实、偏好和事件；过滤一次性闲聊 |
| 重复与冲突 | 写入前先检索相似记忆，再决定新增、更新、合并还是删除 |
| 检索不准 | 混合检索（关键词 + 向量）、按用户 / 时间 / 类型做元数据过滤、重排；查询中带上当前任务的上下文 |
| 记忆过时 | TTL 或衰减；定期整理（合并、归纳）；淘汰低价值记忆 |
| 摘要丢信息 | 调压缩提示时先保证召回，再追求精简；关键决策和约束单独结构化保存 |
| 隐私合规 | 用户可以查看、修改、删除自己的记忆；敏感信息不入库或加密；严格按用户隔离 |
| 记忆投毒 | 网页、文档中的注入内容一旦写入长期记忆，会持续影响后续会话：写入前检查来源，读回时当作数据而不是指令（见 `prompt.injection`） |
| 评测 | 构造跨会话测试：能不能记住、能不能正确更新、会不会误召回无关记忆、会不会泄露给其他用户 |

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：无租户隔离 + 盲目追加制造冲突 + 外部内容直接落库引发持久化投毒
def save_memory_bad(vectordb, text):
    vectordb.insert({"text": text, "vec": embed(text)})    # 坑1：跨用户串库；坑2：新旧事实并存；坑3：可投毒

def recall_bad(vectordb, query):
    return "\n".join(h["text"] for h in vectordb.search(embed(query), top_k=20))  # 坑4：无隔离且噪声塞爆上下文

# Production Pattern：来源信任校验 + 写前查重消冲突 + 租户硬过滤 + 数据围栏召回
def save_memory_prod(store, tenant_id, user_id, cand, source_trust):
    if source_trust == "untrusted_external": return "SKIP_UNTRUSTED"   # 阻断外部网页/邮件持久注入
    scope = {"tenant_id": tenant_id, "user_id": user_id, "active": True}
    near = store.search(embed(cand.text), filters=scope, top_k=3)
    op, old_id = decide_memory_op(cand, near)                          # ADD / UPDATE / NOOP
    if op == "UPDATE" and old_id:
        store.mark_superseded(old_id, replaced_by=cand.id)             # 软失效旧事实，保留审计轨迹
    if op in ("ADD", "UPDATE"):
        store.upsert({**scope, "id": cand.id, "text": cand.text, "ts": now_iso(), "ttl_days": 90})
    return op

def recall_prod(store, tenant_id, user_id, query, top_k=5):
    hits = store.search(embed(query), filters={"tenant_id": tenant_id, "user_id": user_id, "active": True}, top_k=top_k)
    return "<user_memory_data>\n" + "\n".join(f"- [{h['ts']}] {h['text']}" for h in hits) + "\n</user_memory_data>"
```

### 工程参考量级

以下为短期上下文治理与长期记忆存储的典型生产量级及可推导估算（非特定论文跑分）：

| 维度 | 典型工程量级 / 推导公式 | 工程含义 |
|---|---|---|
| 短期上下文压缩触发水位 | 有效工作区达标称窗口 `50%–70%`（或绝对值 `30K–80K` tokens） | 宁可提前做一次结构化 compaction，也不要撑满窗口承受 context rot 与逐轮膨胀成本 |
| 长期记忆单次检索延迟与配额 | 检索延迟 `10–80 ms`；每轮注入 `3–8` 条（约 `300–1,000` tokens） | 检索耗时远小于推理，但注入条数过多会引入过时噪声，反而稀释当前任务指令权重 |
| 向量记忆存储容量推导 | 单条（文本 + 元数据 + `1536` 维 `float32` 向量）约 `7–8 KB` | 例：10 万用户 × 每人 200 条 = 2,000 万条，裸向量内存约 `120 GB`（可通过量化或磁盘索引降本） |
| 写入频率与生命周期（TTL） | 建议会话结束 / 显式触发异步抽取；任务笔记 TTL `1–7` 天，情景衰减半衰期 `14–30` 天 | 每轮同步调 LLM 抽取记忆会额外增加一倍调用量与延迟；用户语义档案需支持写前覆盖与合规一键删除 |

## 常见误区

- 把记忆等同于“接一个向量数据库”，不考虑写入策略、更新和遗忘。
- 把全部历史都塞进上下文，以为窗口足够大就没问题。
- 只追加、不更新也不删除，导致新旧记忆互相矛盾。
- 混淆记忆与通过微调把知识写进模型参数。
- 忽视隐私、用户控制权和跨用户隔离。

## 面试视角

- 高频问法：“Agent 的记忆怎么分类？短期和长期记忆分别怎么实现？”（→ `q.agent.0016`）
- 场景题：“长时间运行的 Agent 上下文快满了、效果变差，你怎么办？”（→ `q.agent.0017`）
- 设计类场景题：“给个人助理设计长期记忆：记什么、怎么检索、怎么更新和遗忘？”（→ `q.agent.0018`）
- 回答框架：**LLM 无状态 → 分类（短期 / 长期；情景 / 语义 / 程序性）→ 写入、检索、管理三类操作 → 短期记忆管理（压缩、笔记、子代理）→ 长期记忆设计（存储、检索打分、冲突与遗忘）→ 隐私、安全与评测**

## 动手

**15 分钟最小验证（本机纯 Python）**：仅用 Python 标准库（`sqlite3` + 简单关键词/词袋余弦打分）编写一个 60 行以内的带租户隔离长期记忆原型，并写 5 条自动化断言测试验证关键边界：① 跨会话召回稳定偏好（如“代码默认使用 Python 3.11”）；② 冲突更新（先存“常驻上海”，再存“已搬到北京”，断言旧记录被标记为 `superseded`，新查询只召回最新有效事实）；③ 多租户隔离（`user_a` 的记忆绝不会在 `user_b` 查询中返回）；④ 投毒拦截（来源为 `untrusted_external` 的外部文本拒绝自动写入）；⑤ 召回上限不超过 `top_k=3` 且包裹在 `<user_memory_data>` 数据围栏内。

## 参考来源

- [LLM Powered Autonomous Agents · Memory](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent`（记忆类型与人类记忆的类比、最大内积检索）
- [Effective Context Engineering for AI Agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) — `src.anthropic-context-engineering`（context rot、压缩、结构化笔记、子代理、按需检索）
- [Cognitive Architectures for Language Agents](https://arxiv.org/abs/2309.02427) — `src.paper-coala`（工作 / 情景 / 语义 / 程序性记忆的分类框架）
- [Generative Agents](https://arxiv.org/abs/2304.03442) — `src.paper-generative-agents`（记忆流、三因素检索打分、反思）
- [MemGPT: Towards LLMs as Operating Systems](https://arxiv.org/abs/2310.08560) — `src.paper-memgpt`（分层存储与由模型驱动的上下文管理）
- [AI Agents for Beginners · 13 Agent Memory](https://github.com/microsoft/ai-agents-for-beginners) — `src.ms-ai-agents-for-beginners`（记忆类型与实现方式）
- [Hello-Agents · 第八章 记忆与检索](https://github.com/datawhalechina/hello-agents) — `src.hello-agents`（中文的记忆系统与 RAG 实现）
