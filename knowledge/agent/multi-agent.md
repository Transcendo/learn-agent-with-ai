---
id: agent.multi-agent
title: 多智能体协作
level: L3
prerequisites: [agent.loop, agent.planning]
tags: [multi-agent, orchestrator-worker, subagent, handoff, context-isolation]
interview_weight: medium
sources:
  - id: src.anthropic-multi-agent-research
  - id: src.cognition-dont-build-multi-agents
  - id: src.anthropic-building-effective-agents
    anchor: Orchestrator-workers
  - id: src.paper-mas-failures
  - id: src.paper-autogen
  - id: src.paper-metagpt
  - id: src.ms-ai-agents-for-beginners
    path: 08-multi-agent
  - id: src.claude-cookbooks
    path: patterns/agents/orchestrator_workers.ipynb
related_questions: [q.agent.0055, q.agent.0056, q.agent.0073]
related_exercises: [ex.agent.subagent-handoff]
status: reviewed
updated: 2026-12-18
---

## TL;DR

多智能体系统（Multi-Agent System）让多个 Agent 协作完成一个任务，每个 Agent 有自己的上下文，也可以有各自的提示词、工具、权限和模型。生产中最常见的形态是**主管-执行者（orchestrator-worker）**：主 Agent 分解任务，派给多个子 Agent 并行执行，最后汇总结果。它的收益来自**上下文隔离**和**并行**，代价是 token 成本成倍增加、协调容易出错、调试更难。默认应该先用单 Agent。只有任务天然可以并行、子任务之间依赖少、并且任务价值足以覆盖成本时，才值得使用多智能体。

## 为什么需要它

单 Agent 循环（见 `agent.loop`）在复杂任务中有三个瓶颈：

1. **上下文被中间过程挤满**：搜索结果、文件内容、失败的尝试不断累积，关键信息被淹没，模型注意力被分散。
2. **串行执行太慢**：彼此独立的调研方向只能一个接一个地做。
3. **一个提示词承担太多角色**：同时要求它当规划者、执行者和审查者，每个角色都做不好。

让多个子 Agent 各自在**干净的上下文**里专注处理一个子问题，只把**压缩后的结论**交回主 Agent。这样既扩大了总的“有效上下文”，又能并行推进。

## 核心原理

**常见协作拓扑**

| 拓扑 | 机制 | 典型场景 | 可控性 |
|---|---|---|---|
| 主管-执行者 | 主 Agent 动态分解、派发、汇总，子 Agent 不直接通信 | 深度调研、大范围代码检索 | 较高 |
| 交接（handoff） | 当前 Agent 把控制权和上下文移交给更专业的 Agent | 客服分流到退款、技术支持 | 较高 |
| 生成-评审 | 一个 Agent 产出，另一个按标准审查并反馈 | 写作、代码审查（另见 `agent.reflection`） | 中 |
| 群聊 / 角色扮演 | 多个角色在共享对话中轮流发言，或按 SOP 分工 | 研究原型（如 AutoGen、MetaGPT 类框架） | 较低 |

拓扑如果是代码预先写死的（例如固定的“生成 → 评审”两步），更接近 workflow；只有由模型动态决定派发谁、派发几个，才是 agentic 的多智能体系统。

**主管-执行者的骨架**

```python
def orchestrator(task):
    plan = llm(PLAN_PROMPT, task)                       # 分解任务，并决定子 Agent 的数量
    briefs = [make_brief(sub, task) for sub in plan.subtasks]
    results = parallel_map(run_subagent, briefs)        # 每个子 Agent 都是独立的 Agent 循环
    while (gaps := llm(CHECK_PROMPT, task, results)).has_gaps and budget_left():
        results += parallel_map(run_subagent, gaps.new_briefs)  # 有缺口时再派一轮
    return llm(SYNTHESIZE_PROMPT, task, results)

def make_brief(sub, task):                              # 委派说明是信息瓶颈
    return {"goal": sub.goal, "why": task.summary, "output_format": sub.schema,
            "tools": sub.tools, "boundaries": sub.out_of_scope, "budget": sub.max_steps}
```

```mermaid
flowchart TD
  U["用户任务"] --> O["主 Agent：规划 / 派发"]
  O -->|"委派说明 1"| W1["子 Agent 1（独立上下文）"]
  O -->|"委派说明 2"| W2["子 Agent 2（独立上下文）"]
  O -->|"委派说明 3"| W3["子 Agent 3（独立上下文）"]
  W1 -->|"压缩结论"| O
  W2 -->|"压缩结论"| O
  W3 -->|"压缩结论"| O
  O --> S["汇总 / 校验 → 最终答案"]
```

## 关键细节与变体

- **上下文隔离是一把双刃剑**：隔离让子 Agent 上下文干净、可以并行，但子 Agent 看不到主 Agent 已经做出的隐含决策。各自的理解一旦不一致，产出就会互相冲突。Cognition 的文章举过例子：两个并行子 Agent 分别做游戏背景和角色，最后风格完全对不上。应对方法：
  - 委派说明要写全：目标、背景、输出格式、可用工具、边界，以及已经确定的决策。
  - 优先并行**读**类子任务（调研、检索、分析），把**写**类决策（改代码、定方案）留在单一线程中。
  - 让子 Agent 返回结构化结果，方便主 Agent 发现冲突。
- **通信方式**：可以由主 Agent 中转（星型结构，最简单）；也可以让子 Agent 把大块产出写入共享存储（文件、数据库），只回传引用，减少“传话”造成的信息损失；子 Agent 之间直接对话最灵活，但最难控制。
- **按复杂度分配工作量**：在主 Agent 的提示词里写明规则，例如简单事实查询不需要派子 Agent，对比类问题派少量子 Agent，复杂调研才派更多，避免小题大做。
- **同步与异步**：同步等待一批子 Agent 全部完成，实现简单，但慢的子 Agent 会拖住全局，主 Agent 也无法中途纠偏。异步执行并行度更高，代价是状态一致性和错误传播更难处理。
- **失败模式**：有研究分析了多个多智能体框架的运行轨迹，把失败归为三类：**系统设计问题**（角色或任务规格不清）、**Agent 间失配**（信息没有传到、互相忽视对方的输出）、**任务验证不足**（过早结束、没有检查结果）。

## 工程实践与权衡

| 维度 | 要点 |
|---|---|
| 何时使用 | 广度优先、可以拆成独立方向的任务；单个上下文装不下；任务价值高到值得付出数倍 token |
| 何时不用 | 子任务紧密耦合、需要共享大量状态；需要实时协调；大多数编码任务（可并行的部分少，并行写代码容易冲突） |
| 成本 | Anthropic 在其研究系统中观察到：Agent 的 token 用量约为普通对话的 4 倍，多智能体约为 15 倍。这是特定场景下的数据，但量级值得参考 |
| 预算与终止 | 每个子 Agent 都有步数和 token 上限，全局也设总预算；限制委派深度，防止无限递归派发 |
| 可观测性 | trace 要体现父子关系，能看到每个子 Agent 收到的委派说明、使用的工具和消耗；不然无法定位是哪一环出了问题 |
| 评测 | 优先评估最终结果和最终状态，而不是要求固定路径；用 LLM 评审配合 rubric，再辅以人工抽检（见 `eval.agent-eval`） |
| 安全 | 子 Agent 按最小权限配置工具；子 Agent 读到的不可信内容会随着“结论”回到主 Agent，提示注入可能跨 Agent 传播（见 `agent.safety`） |

**实用折中**：主 Agent 保持单线程，负责所有关键决策；子 Agent 只作为一种“工具”，用于需要大量阅读、产出可以压缩的子任务。许多 coding agent 用子 Agent 做代码库检索，就是这种思路。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：共享父历史 + 透传写工具 + 无深度/预算/回传裁剪
def bad_delegate(parent_msgs, all_tools, subtask):
    # 把完整父历史和写工具直接交给子 Agent：并行写必冲突，且允许无限递归派发
    sub_msgs = list(parent_msgs) + [{"role": "user", "content": subtask}]
    raw_trace = run_loop(sub_msgs, tools=all_tools)   # 数万字原始日志原样灌回父上下文
    parent_msgs.append({"role": "tool", "content": str(raw_trace)})

# ✅ Production Pattern：只读边界 + 全新隔离窗口 + 深度/预算门禁 + 有界结构化回传
def safe_delegate(brief: dict, all_tools: dict, budget: SharedBudget, *, depth: int = 0) -> str:
    if depth >= MAX_DELEGATION_DEPTH or not budget.try_reserve(brief["max_tokens"]):
        return json.dumps({"status": "partial", "summary": "delegation cap reached"})
    ro_tools = {k: v for k, v in all_tools.items() if v.read_only}  # 写操作收归单线程主 Agent
    isolated_msgs = [{"role": "system", "content": SUBAGENT_SYS},
                     {"role": "user", "content": json.dumps(brief, ensure_ascii=False)}]
    report = run_subagent_loop(isolated_msgs, tools=ro_tools, max_steps=brief["max_steps"])
    budget.commit(report.used_tokens)
    return format_bounded_json(report, max_chars=1200)  # 原始噪声随子窗口销毁，仅回传合法紧凑 JSON
```

### 工程参考量级

> 以下包含已发布系统的观测参考（标注出处）与可推导的上下文/延迟估算口径，用于判断是否值得引入多智能体：

| 维度 | 典型工程量级 / 推导口径 | 工程决策含义 |
|---|---|---|
| Token 成本倍率 | Anthropic 研究系统观测（`src.anthropic-multi-agent-research`）：普通对话 `1×`、单 Agent 约 `4×`、多智能体约 `15×` | 仅高价值、可并行、单窗口装不下的任务值得付出数倍成本；简单任务严禁拆多 Agent |
| 单上下文二次方膨胀 vs 隔离压缩 | `K` 步单 Agent 每步读入 `Δ` tokens 噪声，累计输入近似 `O(K² · Δ / 2)`；子 Agent 按 `5%–15%` 压缩比回传摘要，主上下文峰值可大幅收敛 | 当探索产生大量一次性噪声（日志、检索页）时，上下文隔离同时带来质量与主窗口成本收益 |
| 并发扇出与延迟 | 同步并行 `M` 个子 Agent 墙钟耗时约 `max(T_1..T_M) + T_synthesize`；常规扇出 `2–5` 个（重度调研一般 `≤ 10` 个） | 慢子 Agent 会形成长尾木桶效应，必须设单子 Agent 步数/超时上限与 `partial` 降级 |
| 委派深度与回传预算 | 生产常见委派深度限制 `max_depth = 1–2`；单份结构化回传摘要控制在 `300–1,500 tokens` | 禁止无上限递归派生；大块产出改写共享文件/存储并只回传路径引用（pass-by-reference） |

## 常见误区

- **“Agent 越多越强”**：角色越多，协调成本和失败点也越多。很多场景下，单 Agent 加上好的上下文管理就足够了。
- **照搬人类组织架构来拆分**：设置“产品经理 / 架构师 / 程序员”等角色，而不是根据上下文压力和并行需求来拆分。
- **委派说明只有一句话**：子 Agent 会重复劳动、遗漏范围，甚至误解任务。
- **让多个 Agent 并行修改同一份产物**：冲突和不一致几乎无法避免。
- **忽视成本和延迟**：没有预算上限，也没有评估多 Agent 相比单 Agent 是否真的带来了收益。

## 面试视角

- 高频问法：“什么时候该用多智能体，什么时候不该？”（→ `q.agent.0055`）
- 排障题：“多 Agent 系统出现重复劳动、结论矛盾、成本暴涨，怎样排查和改进？”（→ `q.agent.0056`）
- 实战编码题：“实现主从 Agent 上下文隔离派发与结构化摘要回传，并量化对比单 Agent 的上下文污染率与峰值节省”（→ `q.agent.0073`）
- 回答框架：**单 Agent 的瓶颈 → 多 Agent 的收益（上下文隔离、并行、专精）→ 主要拓扑 → 代价（成本、协调、隐含决策冲突）→ 适用与不适用的条件 → 委派说明、预算、trace 和评测的具体做法**

## 动手

- **核心机制从零实现**：实验 `ex.agent.subagent-handoff`（`exercises/agent/subagent-handoff/`，约 60 分钟，纯标准库）——从零实现主从 Agent 上下文隔离派发框架：双层只读工具权限边界、全新独立上下文窗口、步数耗尽 `status="partial"` 优雅降级、保持合法 JSON 的渐进裁剪回传契约，以及串行/并行派发，并在模拟排障仓库上量化对比单 Agent 与主从模式的峰值上下文节省率与噪声隔离率。
- **延伸练习**：在真实模型 API 上用主管-执行者模式实现一个“对比调研”Agent，分别用简单事实题与多维度调研题对比单 Agent 与多 Agent 的答案质量、总 token 消耗和端到端耗时。

## 参考来源

- [How We Built Our Multi-Agent Research System](https://www.anthropic.com/engineering/multi-agent-research-system) — `src.anthropic-multi-agent-research`（主管-执行者架构、委派说明、按复杂度分配工作量、token 成本、同步执行瓶颈）
- [Don't Build Multi-Agents](https://cognition.com/blog/dont-build-multi-agents) — `src.cognition-dont-build-multi-agents`（共享上下文、行动中隐含的决策、单线程架构）
- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（orchestrator-workers、evaluator-optimizer 等模式）
- [Why Do Multi-Agent LLM Systems Fail?](https://arxiv.org/abs/2503.13657) — `src.paper-mas-failures`（多智能体失败模式分类）
- [AutoGen](https://arxiv.org/abs/2308.08155) — `src.paper-autogen`；[MetaGPT](https://arxiv.org/abs/2308.00352) — `src.paper-metagpt`（对话式与 SOP 角色式多智能体）
- [AI Agents for Beginners：08-multi-agent](https://github.com/microsoft/ai-agents-for-beginners/tree/main/08-multi-agent) — `src.ms-ai-agents-for-beginners`
- [Claude Cookbooks：orchestrator_workers](https://github.com/anthropics/claude-cookbooks/blob/main/patterns/agents/orchestrator_workers.ipynb) — `src.claude-cookbooks`（最小实现）
