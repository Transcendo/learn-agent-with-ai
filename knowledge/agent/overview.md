---
id: agent.overview
title: 什么是 Agent（Workflow vs Agent）
level: L1
prerequisites: [prompt.basics]
tags: [agent, workflow, agentic-system, augmented-llm, autonomy, design-patterns]
interview_weight: high
sources:
  - id: src.anthropic-building-effective-agents
  - id: src.lilianweng-agent
  - id: src.anthropic-context-engineering
  - id: src.ms-ai-agents-for-beginners
    path: 01-intro-to-ai-agents
  - id: src.hello-agents
    path: docs/chapter1
related_questions: [q.agent.0002, q.agent.0003, q.agent.0004]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

基于 LLM 的 **Agent** 是**由模型自己决定下一步做什么**（调用哪个工具、是否继续、何时结束）的系统。**Workflow** 则是**由开发者用代码预先写好执行路径**，模型只负责其中某些步骤。两者都属于“智能体系统（agentic system）”，核心区别在于**控制流由谁掌握**。工程上的基本原则是：能用更简单的方案解决，就不要用 Agent。

## 为什么需要它

“Agent”这个词用得很泛：有人用它指能长时间自主运行的系统，也有人把只有几个固定步骤的 LLM 流水线叫作 Agent。概念不清会直接导致两类工程失误：

- **过度设计**：给步骤固定的任务套上自主 Agent，成本、延迟和不确定性都上升，也更难调试。
- **设计不足**：对开放式任务硬编码流程，遇到预期之外的情况就失败。

所以面试官问“什么是 Agent”，真正想听的是：你能否根据任务特性**选择合适的自主程度**。

## 核心原理

### 1. 自主程度是一条谱系

| 形态 | 下一步由谁决定 | 例子 |
|---|---|---|
| 单次 LLM 调用 | 没有“下一步” | 翻译、分类、摘要 |
| 增强型 LLM（augmented LLM） | 给模型接入检索、工具、记忆，是后面所有形态的基本构件 | 带检索的问答 |
| Workflow | 开发者写好的代码路径 | 抽取 → 校验 → 生成 |
| Agent | 模型在循环中根据环境反馈动态决定 | 根据 issue 描述修改多个文件并跑测试 |
| 多智能体 | 多个 Agent 分工协作 | 主 Agent 派发子任务（见 `agent.multi-agent`） |

Anthropic 后来把 Agent 进一步概括为“**LLM 在循环中自主地使用工具**”。循环的具体机制见 `agent.loop`。

### 2. 一个常用的组成框架

Lilian Weng 的综述把 LLM Agent 拆成四部分，这也是本领域后续主题的主线：

- **LLM**：负责理解和决策的“大脑”
- **规划（Planning）**：拆解任务、调整计划（`agent.planning`、`agent.react`、`agent.reflection`）
- **记忆（Memory）**：上下文内的短期记忆与外部的长期记忆（`agent.memory`）
- **工具使用（Tool use）**：调用外部 API、执行代码、检索信息（`agent.tool-use`）

### 3. 区别在控制流，而不在“用没用工具”

```mermaid
flowchart LR
  subgraph W["Workflow：路径写在代码里"]
    A1["工单"] --> B1["LLM：分类"] --> C1{"代码分支"}
    C1 -->|"退款"| D1["查订单 → LLM 起草回复"]
    C1 -->|"咨询"| E1["检索知识库 → LLM 回答"]
  end
  subgraph AG["Agent：路径由模型决定"]
    A2["工单"] --> M["LLM 决策"]
    M -->|"调用工具"| T["工具 / 环境"]
    T -->|"观察结果"| M
    M -->|"判断已完成"| Z["回复"]
  end
```

```python
# Workflow：步骤和顺序由代码决定，LLM 只负责其中几步
def handle_ticket(t):
    kind = llm_classify(t.text)
    if kind == "refund":
        return llm_draft_refund(t, lookup_order(t.order_id))
    return llm_answer(t, search_kb(t.text))

# Agent：只给目标和工具，调用什么、调几次、何时结束由模型决定
def handle_ticket_agent(t):
    return agent_loop(goal=t.text, tools=[lookup_order, search_kb, issue_refund])
```

判断方法：看**下一步调用什么由谁决定**，以及**步骤数量是否事先确定**。一个系统有 LLM、有工具，甚至有固定轮数的循环（例如“生成 → 评审 → 改写，最多 3 轮”），也仍然可能是 workflow。

### 4. 常见的 Workflow 模式

| 模式 | 机制 | 适合场景 |
|---|---|---|
| 提示链（Prompt chaining） | 固定顺序的多步调用，步骤之间可以加程序化检查（gate） | 能清晰拆成固定子任务的任务，用更多延迟换每步更准确 |
| 路由（Routing） | 先对输入分类，再分发给专门的提示、工具或模型 | 类别差异大且能准确分类，例如客服分流、难易问题分给不同模型 |
| 并行（Parallelization） | 分段（sectioning）：独立子任务并行；投票（voting）：同一任务多次运行后聚合 | 多维度检查、需要更高置信度的判断 |
| 编排者-工作者（Orchestrator-workers） | 中心 LLM 根据输入动态拆分子任务、分派并汇总 | 子任务无法预先确定，例如改动多个文件、多来源调研 |
| 评估-优化（Evaluator-optimizer） | 一个调用生成，另一个调用评审并给出反馈，循环改进 | 评价标准清晰、迭代确实能带来改进（见 `agent.reflection`） |

编排者-工作者和并行在结构上相似，区别在于**子任务是不是预先定义的**。它已经有相当高的自主性，处在 workflow 与 agent 的交界处。

## 关键细节与变体

- **Agentic 是程度，而不是二元判断**：一个系统可以整体是 workflow，其中某一步交给小 Agent（例如固定流程中的“调研”环节）；Agent 也可以把一段 workflow 封装成一个工具来调用。
- **与传统 AI 中的 Agent 概念**：经典定义强调“感知环境 → 决策 → 行动”。LLM Agent 的新意在于用自然语言模型作为通用决策器，不需要为每个任务单独训练策略。
- **与 RAG 的关系**：经典 RAG 是固定的“检索 → 生成”workflow；让模型自己决定是否检索、何时检索、怎么改写查询，就成了 Agentic RAG（见 `rag.agentic-rag`）。
- **人在回路**：Agent 可以在检查点或遇到阻塞时暂停，请求人工补充信息或确认。

## 工程实践与权衡

| 维度 | 倾向 Workflow | 倾向 Agent |
|---|---|---|
| 步骤 | 可以预先枚举，且比较稳定 | 数量和路径无法事先确定 |
| 可预测性 | 需要可审计、结果稳定 | 能容忍一定的试错 |
| 反馈信号 | 不依赖 | 每一步都能从环境拿到真实反馈（测试结果、查询结果） |
| 成本与延迟 | 敏感 | 可以接受多轮调用 |
| 出错代价 | 高且不可逆 | 可以回滚，或有人工确认 |

- **从简单开始**：很多场景下，优化单次调用（加检索、加示例）就已经足够。只有当简单方案确实不够、并且评测证明更复杂的方案更好时，才增加复杂度。
- **误差累积**：步骤越多，小错误越容易叠加。粗略估算，如果每步独立成功的概率是 p，n 步全部正确的概率约为 pⁿ，例如 0.95¹⁰ ≈ 0.6。Agent 可以通过观察结果自我纠正，所以实际情况不会这么悲观，但这说明了**步数越多越需要验证和纠错机制**。
- **适合 Agent 的典型场景**：编程（结果可以用测试验证）和客服（对话与操作结合，成功与否可以度量）。它们的共同点是成功标准清晰、能形成反馈回路，并且可以引入人工监督。
- **框架**：框架能帮助快速起步，但会把底层提示和响应藏起来，增加调试难度。建议先直接调用 API 理解循环本身，再决定是否引入框架（见 `agent.frameworks`）。
- **自主性越高，越需要配套措施**：沙箱测试、步数和预算上限、权限控制（见 `agent.safety`）以及可观测性。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：步骤可枚举且带资金副作用的工单，直接交给无约束 Agent
def handle_refund_bad(ticket):
    # 风险：模型可能跳过金额风控直接打款、重试导致重复退款，或在异常工单上空转烧预算
    return agent_loop(goal=ticket.text, tools=[lookup_order, search_policy, issue_refund])

# Production Pattern：Workflow 确定性主干 + 策略门禁 + 有界只读子 Agent
def handle_refund_prod(ticket, budget=Budget(max_steps=4, max_tokens=6000)):
    intent = llm_classify_strict(ticket.text, enum=["refund", "inquiry", "other"])
    if intent != "refund":
        return kb_qa_workflow(ticket.text)                # 固定路径不引入 Agent 循环
    order = lookup_order(ticket.order_id)                 # 确定性代码查单，不靠模型猜状态
    if order.status != "delivered" or order.amount > AUTO_REFUND_LIMIT:
        # 仅将开放式证据核查交给只读、有预算上限的子 Agent，写操作走人工审批
        brief = readonly_agent(ticket.text, tools=[search_policy, get_logistics], budget=budget)
        return escalate_to_human(ticket.id, order=order, evidence=brief)
    return issue_refund(order.id, idempotency_key=f"refund:{ticket.id}")
```

### 工程参考量级

以下为选型与容量估算的典型生产工程量级及可推导关系（非特定论文跑分）：

| 架构形态 | 典型 LLM 调用次数 | 端到端延迟量级 | 相对单次调用的成本倍率 | 可靠性与工程边界估算 |
|---|---|---|---|---|
| 单次 / 增强型 LLM（RAG） | `1` 次 | `0.8–3 s` | `1×` | 链路最短，作为一切任务的默认基线 |
| 固定 Workflow（链式 / 路由 / 并行） | `2–5` 次 | `2–8 s`（并行按最慢分支计） | `2–5×` | 独立串行 $n$ 步成功率近似 $p^n$（如 $0.95^5 \approx 0.77$），步骤间加代码校验门禁可局部重试 |
| 有界自主 Agent（客服排查 / 轻量编码） | `3–15` 步 | `10–60 s`（含工具 I/O） | 未命中缓存约 `5–30×` | 历史逐轮回传使累计输入近似 $N S_0 + \frac{N(N-1)}{2}\Delta$；命中前缀缓存后输入侧单价可显著下降 |

- **选型红线**：如果固定 Workflow 在离线评测集上已经达到业务准确率目标，强行升级成自主 Agent 通常会让 P99 尾延迟与排查成本上升 `3–10×`，应优先保持 Workflow，仅把路径不可预知的局部环节封装为有界子 Agent。

## 常见误区

- 把“调用了 LLM”“用了工具”“用了某个 Agent 框架”当成 Agent 的定义。
- 认为 Agent 一定比 workflow 先进。实际上，很多生产系统的最佳方案就是 workflow。
- 把 Agent 理解为“完全自主、无人干预”。生产环境中的 Agent 通常都有步数上限、人工检查点和权限边界。
- 能背出几种模式的名称，却说不出每种模式适合什么场景、代价是什么。
- 只讲概念，不讲取舍：说不清 Agent 在成本、延迟和可预测性上要付出什么代价。

## 面试视角

- 高频问法：“什么是 Agent？它和 workflow 有什么区别？”（→ `q.agent.0002`）
- 高频问法：“这个需求你会做成 Agent 还是 workflow？”（→ `q.agent.0003`）
- 高频问法：“常见的 workflow / agentic 设计模式有哪些？分别适合什么场景？”（→ `q.agent.0004`）
- 回答框架：**一句话定义（控制流归属）→ 组成（LLM + 规划 + 记忆 + 工具）→ 一组对比例子 → 选型标准（步骤可预测性、反馈信号、成本、出错代价）→ 落地原则（从简单开始，用评测决定是否增加复杂度）**
- Agent 循环本身的机制与生产问题见 `q.agent.0001`。

## 动手

**15 分钟最小验证（本机纯 Python）**：构造 10 条模拟电商工单（6 条常规退款/物流查询 + 4 条缺少订单号或涉及特殊赔付政策的异常工单），分别用「固定路由 Workflow（分类 → 查单/查政策 → 生成回复）」和「最多 6 步的受限 Agent 循环」跑完同一批样例（可用确定性脚本回复或本地小模型）。统计并对比两者的任务成功率、平均 LLM 调用次数、累计输入 token 与异常工单处理结果，直观确认“固定主干用 Workflow 控成本与稳定性、开放式异常再交有界 Agent”的选型边界。

## 参考来源

- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（workflow 与 agent 的区分、五种 workflow 模式、何时使用 agent）
- [LLM Powered Autonomous Agents](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent`（LLM + 规划 + 记忆 + 工具的组成框架）
- [Effective Context Engineering for AI Agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) — `src.anthropic-context-engineering`（“LLM 在循环中自主使用工具”的简化定义）
- [AI Agents for Beginners · 01 Intro to AI Agents](https://github.com/microsoft/ai-agents-for-beginners) — `src.ms-ai-agents-for-beginners`（Agent 的定义、类型与适用场景）
- [Hello-Agents · 第一章 初识智能体](https://github.com/datawhalechina/hello-agents) — `src.hello-agents`（传统视角与 LLM 驱动视角下的智能体）
