---
id: agent.planning
title: 规划与任务分解
level: L2
prerequisites: [agent.react]
tags: [planning, task-decomposition, plan-and-execute, replanning, dag, tree-of-thoughts]
interview_weight: high
sources:
  - id: src.lilianweng-agent
    anchor: "Component One: Planning"
  - id: src.anthropic-building-effective-agents
  - id: src.paper-plan-and-solve
  - id: src.paper-rewoo
  - id: src.paper-llmcompiler
  - id: src.paper-tree-of-thoughts
  - id: src.hello-agents
    path: docs/chapter4
    anchor: 4.3 Plan-and-Solve
  - id: src.ms-ai-agents-for-beginners
    path: 07-planning-design
related_questions: [q.agent.0011, q.agent.0012, q.agent.0013]
related_exercises: []
status: draft
updated: 2026-11-17
---

## TL;DR

**规划（Planning）** 指 Agent 把复杂目标拆成可执行的子任务、安排执行顺序，并在执行过程中根据反馈调整计划。常见做法有几种：边想边做（ReAct 式的隐式规划）；先规划后执行（Plan-and-Execute）；把计划表示成依赖图来并行执行；在多个候选方案之间搜索。所有显式规划方案都需要配套的**验证与重规划**机制。

## 为什么需要它

- **一步一看容易跑偏**：只决定下一步的 Agent 在长任务中容易偏离目标、遗漏步骤或重复劳动。
- **显式计划带来额外好处**：有全局视野；可以先给用户审核；能发现可以并行的步骤；可以把规划和执行交给不同的模型（例如强模型规划、便宜模型执行）。
- **但 LLM 的计划并不可靠**：可能漏步骤、排错顺序、基于错误的假设，或者用到不存在的工具。所以计划不是一次性产物，而是需要维护的状态。

## 核心原理

### 1. 任务分解的手段

- **提示式**：思维链“一步步想”；Plan-and-Solve 提示模型“先制定计划，再按计划执行”，目标是减少零样本 CoT 的漏步骤错误。
- **领域模板**：按已知的业务流程拆分，例如“检索 → 阅读 → 归纳 → 撰写”。
- **借助外部规划器**：如 LLM+P，先把问题翻译成规划领域语言（PDDL），交给经典规划器求解，再把结果翻译回自然语言。适合规则明确的领域。
- **人工提供**：由用户或开发者给出分解，Agent 只负责执行。

### 2. 规划与执行的组织方式

| 方式 | 机制 | 优点 | 代价 |
|---|---|---|---|
| 隐式规划（ReAct 式） | 每步根据最新观察决定下一步 | 灵活，对意外反应快 | 缺少全局视野，串行执行 |
| Plan-and-Execute | 先生成步骤列表，执行器逐步完成，结果不符合预期时重规划 | 全局一致，可以审核，规划和执行可以分离 | 计划可能基于错误假设，多一次规划调用 |
| 无观察规划（ReWOO） | 一次写出带占位变量（如 `#E1`）的完整计划，工具执行结果填入变量，最后统一求解 | 大模型调用次数少，节省 token | 无法根据中间结果改变计划结构 |
| 依赖图并行（LLMCompiler） | 把计划表示成任务依赖图（DAG），没有依赖关系的调用并行执行 | 降低延迟 | 依赖分析必须准确 |
| 搜索式（Tree of Thoughts） | 每步生成多个候选思路，由模型自己评估，用 BFS / DFS 搜索并可以回溯 | 适合需要探索和回溯的问题 | 调用次数成倍增加 |

### 3. 带重规划的 Plan-and-Execute

```mermaid
flowchart TD
  G["目标"] --> P["Planner：生成结构化计划"]
  P --> E["Executor：执行就绪的步骤（内部可以是小 ReAct 循环）"]
  E --> V{"验证结果"}
  V -->|"通过，还有步骤"| E
  V -->|"失败或假设被推翻"| R["Replanner：只修改剩余部分"]
  R --> E
  V -->|"全部完成"| S["汇总输出"]
```

```python
plan = planner(goal)   # [{id, desc, depends_on, done_when, status}]
results = {}
while plan.has_pending() and budget.ok():
    for step in plan.ready_steps():            # 依赖已满足的步骤，可以并行
        out = executor(step, context=results)
        if verify(step, out):                  # 按 done_when 检查，尽量用程序校验
            results[step.id] = out
            plan.mark_done(step)
        else:
            plan = replanner(goal, plan, results, failure=out)  # 保留已完成结果
            break
return synthesize(goal, results)
```

## 关键细节与变体

- **计划的表示方式**：自然语言列表适合展示给人看；结构化表示（ID、描述、依赖、完成标准、状态）便于程序跟踪进度、并行执行和校验。
- **计划放在哪里**：作为外部状态持久化（todo 列表、计划文件），每轮把当前状态注入上下文，而不是只留在对话历史里，否则长上下文中容易被“遗忘”，中断后也无法恢复。Coding Agent 常用 todo 列表来做这件事。
- **粒度**：太粗，执行器无从下手；太细，计划冗长又脆弱。经验法则是**每一步对应一个可以验证的产出**。
- **规划者与执行者分离**：可以强模型规划、便宜模型执行；也可以采用编排者-工作者模式，由编排者动态拆分子任务分派给 worker（见 `agent.overview`、`agent.multi-agent`）。
- **重规划的触发条件**：步骤失败；观察结果与计划中的假设矛盾；发现新的子任务；预算消耗超出预期；用户修改了需求。在计划中显式写下关键假设，矛盾会更容易被发现。
- **透明度**：把计划展示给用户，既便于提前发现误解，也是高风险操作前请求确认的自然时机。
- **推理模型的影响**：推理模型能在内部进行更长的思考，减少了对“先列计划”提示的依赖。但在长任务中，外部化的计划状态仍然有价值：可以持久保存、可以审核，也可以从中断处恢复。

## 工程实践与权衡

- **什么时候值得显式规划**：步骤多、有并行机会、需要用户审核、需要支持中断恢复，或者需要把规划和执行分配给不同的模型。
- **什么时候不需要**：短任务、交互性强、环境变化快。这时 ReAct 式边想边做通常就足够了，额外的规划调用只会增加延迟。
- **计划校验**：执行之前检查计划中引用的工具是否存在、参数是否可以获取、依赖关系是否成环。
- **防止计划抖动**：限制重规划次数；重规划只修改未完成的部分，并说明修改理由；连续失败时请求人工介入。
- **注意已完成步骤的副作用**：重规划不能假装之前的写操作没有发生。必要时先回滚，或者设计成可以重复执行的幂等步骤。
- **常见失败模式**：执行器偏离了计划却没有报告；为简单任务写出冗长的计划（过度规划）；计划中引用了不存在的工具或数据（计划幻觉）。

## 常见误区

- 认为生成了计划，执行就会顺利，不设计验证和重规划。
- 把规划等同于 CoT。CoT 是单次调用内部的推理，规划还包括计划状态的维护以及与执行的分离。
- 计划一旦生成就不再调整，或者反过来，每出一点问题就从头重新规划。
- 粒度不合适：步骤不可验证，或者拆得过细导致协调开销过大。
- 不分析依赖就全部并行，或者明明可以并行却全部串行。

## 面试视角

- 高频问法：“Agent 的规划有哪些方式？ReAct 和 Plan-and-Execute 怎么选？”（→ `q.agent.0011`）
- 场景题：“执行到一半发现计划的前提不对，你怎么设计重规划？”（→ `q.agent.0012`）
- 场景题：“一个调研写报告的任务，你会怎么分解？哪些步骤可以并行？”（→ `q.agent.0013`）
- 回答框架：**为什么需要规划 → 分解手段 → 组织方式对比（隐式 / 先规划后执行 / DAG / 搜索）→ 计划的表示与持久化 → 验证与重规划 → 根据任务特性做选择**

## 动手

暂无（建议练习：给 ReAct Agent 加一个结构化的 todo 列表工具，比较在 10 步以上的任务中有无计划状态时的完成率）

## 参考来源

- [LLM Powered Autonomous Agents · Planning](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent`（任务分解、Tree of Thoughts、LLM+P）
- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（编排者-工作者模式、展示规划步骤以提高透明度）
- [Plan-and-Solve Prompting](https://arxiv.org/abs/2305.04091) — `src.paper-plan-and-solve`（先规划再求解的提示方法）
- [ReWOO](https://arxiv.org/abs/2305.18323) — `src.paper-rewoo`（规划与观察解耦）
- [An LLM Compiler for Parallel Function Calling](https://arxiv.org/abs/2312.04511) — `src.paper-llmcompiler`（基于依赖图的并行函数调用）
- [Tree of Thoughts](https://arxiv.org/abs/2305.10601) — `src.paper-tree-of-thoughts`（在思路树上搜索与回溯）
- [Hello-Agents · 第四章 4.3 Plan-and-Solve](https://github.com/datawhalechina/hello-agents) — `src.hello-agents`（中文的规划器与执行器实现）
- [AI Agents for Beginners · 07 Planning Design](https://github.com/microsoft/ai-agents-for-beginners) — `src.ms-ai-agents-for-beginners`（任务分解、结构化输出与迭代规划）
