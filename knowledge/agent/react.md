---
id: agent.react
title: ReAct
level: L2
prerequisites: [agent.loop, prompt.cot]
tags: [react, reasoning, acting, thought-action-observation, agent-pattern]
interview_weight: high
sources:
  - id: src.paper-react
  - id: src.paper-rewoo
  - id: src.hello-agents
    path: docs/chapter4
    anchor: 4.2 ReAct
  - id: src.hf-agents-course
    path: units/en/unit1
    anchor: Thought-Action-Observation
  - id: src.lilianweng-agent
related_questions: [q.agent.0008, q.agent.0009, q.agent.0010]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

**ReAct（Reasoning + Acting，Yao 等，2022）** 让模型以 **思考（Thought）→ 行动（Action）→ 观察（Observation）** 交替进行的方式解决任务：推理帮助模型制定、跟踪和调整行动计划，行动从外部获取信息来支撑推理。它是现代工具调用 Agent 循环的思想原型，原生工具调用 API 可以看作它的工程化形态。

## 为什么需要它

ReAct 出现之前，“推理”和“行动”基本是分开研究的：

- **只推理（如思维链 CoT）**：完全依赖模型内部知识，容易出现事实幻觉，前面的错误还会沿着推理链传播。
- **只行动（Act-only）**：模型直接输出动作序列，不写推理过程，难以拆解目标、记住进度、根据意外结果调整做法。

ReAct 把两者交替起来：推理决定下一步做什么，行动获得的观察结果再修正推理。

## 核心原理

一条 ReAct 轨迹（示例中的数据是虚构的）：

```text
问题：订单 A123 的包裹现在到了哪个城市？那里明天会下雨吗？
Thought 1: 先查订单的物流位置，再查该城市明天的天气。
Action 1: get_tracking[A123]
Observation 1: {"status": "运输中", "current_city": "杭州"}
Thought 2: 包裹在杭州，接下来查杭州明天的天气预报。
Action 2: get_forecast[杭州, 明天]
Observation 2: {"condition": "小雨", "precip_prob": 0.7}
Thought 3: 信息已经齐全，可以回答了。
Action 3: finish[包裹目前在杭州，明天预报有小雨，降水概率约 70%。]
```

原论文的做法：

- **用少量示例提示（few-shot）实现**：提示中放入人工编写的完整轨迹，模型照着格式生成。
- **动作空间按任务定义**：问答和事实核验任务只提供一个简单的维基百科 API（搜索实体、在页面中查找字符串、提交答案）。
- **Observation 由环境产生**：模型生成 Thought 和 Action 后停下，由程序执行动作，把结果作为 Observation 追加到上下文，再让模型继续生成。
- **思考的密度可以不同**：知识密集型任务每步都写思考；长步骤的决策任务（文字游戏环境 ALFWorld、网购环境 WebShop）则由模型自己决定什么时候需要思考。

基于文本补全的最小实现：

```python
prompt = INSTRUCTIONS + FEW_SHOT_TRAJECTORIES + f"Question: {question}\n"
for step in range(1, MAX_STEPS + 1):
    out = llm(prompt, stop=["\nObservation"])  # 只生成到 Action，不让模型编造观察结果
    prompt += out
    try:
        action, arg = parse_action(out)        # 例如 search[...]
    except ParseError as e:
        prompt += f"\nObservation {step}: 格式错误：{e}，请按 Action: tool[arg] 输出\n"
        continue
    if action == "finish":
        return arg
    obs = TOOLS[action](arg) if action in TOOLS else f"未知动作 {action}"
    prompt += f"\nObservation {step}: {truncate(obs)}\n"
raise StepLimitExceeded()
```

**论文的主要发现（定性）**：

- 在多跳问答和事实核验上，ReAct 通过查询外部知识，缓解了 CoT 的事实幻觉问题，轨迹也更容易被人理解和诊断。
- ReAct 有它自己的失败模式：搜索结果没有用时，推理容易被带偏；有时会重复生成相同的思考和动作，陷入循环。
- 把 ReAct 与 CoT 自洽性（self-consistency）按条件切换结合使用，效果优于单独使用任何一种，说明内部知识和外部知识可以互补。
- 在两个交互式决策基准上，只用一两个示例的 ReAct 就超过了模仿学习和强化学习基线。

## 关键细节与变体

| 方式 | 推理 | 行动 | 主要问题 |
|---|---|---|---|
| CoT | 有 | 无 | 事实幻觉、错误传播 |
| Act-only | 无 | 有 | 难以分解目标、跟踪进度和处理异常 |
| ReAct | 有 | 有 | 缺少全局计划、串行慢、可能陷入循环 |

- **从文本格式到原生工具调用**：现代 API 把 Action 变成结构化的工具调用，把 Observation 变成工具结果消息。Thought 可能表现为调用前的可见文本，也可能是推理模型的内部思考（截至 2026 年，部分推理模型支持在两次工具调用之间继续思考）。思想没有变，只是解析和格式变得更可靠。
- **与规划结合**：ReAct 每次只决定下一步，长任务容易偏离目标。先生成计划、执行中重规划的方式见 `agent.planning`。
- **与反思结合**：Reflexion 以 ReAct 智能体作为执行者，失败后写下反思再重试（见 `agent.reflection`）。
- **效率改进**：ReWOO 指出，交替模式下每一步都要带着全部历史重新调用模型，存在大量重复 token。它让模型一次写出完整计划，再统一执行工具，从而减少 token 消耗；代价是不能根据中间结果改变计划。

## 工程实践与权衡

- **一定要在 Observation 之前截断**：文本实现中不设置停止序列，模型就会自己编造工具结果，这是最典型的坑。原生工具调用 API 已经替你处理了这一点。
- **解析失败时回填提示**：格式错误、未知动作都作为 Observation 告诉模型，让它重试，而不是直接抛异常。
- **防止循环**：最大步数；检测相同动作 + 相同参数的重复调用；设置 token 和时间预算。
- **控制观察结果长度**：网页或文件内容要截断或摘要后再放进上下文，否则上下文膨胀很快。
- **显式推理的取舍**：对非推理模型，要求先简要说明理由再调用工具，可能有助于选对工具，也便于调试；对推理模型，可以依赖其内部推理，避免冗余输出。无论哪种，推理文本都**不一定忠实反映模型真正的决策依据**，排查问题时要结合实际调用记录。
- **延迟**：ReAct 本质上是串行的。互不依赖的调用可以使用并行工具调用，或改用基于依赖图的规划（见 `agent.planning`）。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：无 stop 任由模型编造 Observation + 脆弱正则崩盘 + 无去重和截断
def react_bad(llm, tools, question):
    prompt = f"Question: {question}\n"
    while True:
        out = llm(prompt); prompt += out               # 坑1：未设 stop，模型会自己往下编 Observation
        tool, arg = re.search(r"Action:\s*(\w+)\[(.*)\]", out).groups()  # 坑2：格式稍偏直接崩
        if tool == "finish": return arg
        prompt += f"\nObservation: {tools[tool](arg)}\n"  # 坑3：无限循环、无截断、未知工具 KeyError

# Production Pattern：强 stop 截断 + 解析失败回填自纠 + 重复动作检测 + 观察头尾截断
def react_prod(llm, tools, question, max_steps=8, max_obs_chars=1500):
    prompt, seen = BASE_PROMPT + f"Question: {question}\n", set()
    for step in range(1, max_steps + 1):
        out = llm(prompt, stop=["\nObservation", "\nObservation:"])  # 强制停在动作输出后
        prompt += out.rstrip() + "\n"
        parsed = parse_action_safe(out)                # 安全解析，失败返回 None 而不抛异常
        if not parsed:
            prompt += f"Observation {step}: 格式错误，请按 Action: tool[arg] 输出。\n"; continue
        tool, arg = parsed
        if tool == "finish": return arg
        if (tool, arg) in seen:
            prompt += f"Observation {step}: 重复调用同一参数，请换策略或 finish。\n"; continue
        seen.add((tool, arg))
        prompt += f"Observation {step}: {truncate_head_tail(exec_tool_safe(tools, tool, arg), max_obs_chars)}\n"
    raise StepLimitExceeded(max_steps)
```

### 工程参考量级

以下为 ReAct 串行推理-行动循环的典型生产量级与可推导开销（非特定论文跑分）：

| 维度 | 典型工程量级 / 推导公式 | 工程含义 |
|---|---|---|
| 串行端到端延迟 | $L_{\text{total}} \approx \sum_{k=1}^{N}(L_{\text{LLM},k} + L_{\text{tool},k})$ | 例：单步模型生成 `1–2.5 s` + 工具查询 `0.2–0.8 s`，串行 6 步即需 `7–20 s`；独立查询应改并行工具调用 |
| 显式 Thought 输出预算 | 非推理模型每步建议 `30–100` tokens | 输出端按单 token 延迟线性计费耗时：每多写 `200` tokens 约多花 `2–5 s`，过长推理得不偿失 |
| 文本正则 vs 原生调用开销 | 文本解析常需额外预留 `1–2` 步格式自纠余量 | 原生 Function Calling（配合严格 Schema）可将语法级解析失败压到接近零，但语义错参仍需回填纠偏 |
| 与批量规划（ReWOO）调用对比 | $k$ 个独立查证：ReAct 需 $k+1$ 次模型调用 vs 批量规划仅 `2` 次 | 当步骤间依赖弱且 $k \ge 3$ 时，原生并行工具调用或规划-批量执行可显著压低延迟与重复前缀成本 |

## 常见误区

- 把 ReAct 当成某个框架或某个厂商 API 的功能。它是一种提示与交互范式。
- 认为 Thought 越长越好。冗长的推理会增加成本，而且不一定提高正确率。
- 让模型生成 Observation，或者把模型的说法当成工具的真实执行结果。
- 认为有了原生工具调用，ReAct 就“过时”了。过时的是文本格式，交替推理与行动的思想仍然是主流 Agent 循环的基础。
- 混淆 ReAct、CoT 和 Reflexion 三者的关系。

## 面试视角

- 高频问法：“ReAct 是什么？和 CoT 相比好在哪？有什么局限？”（→ `q.agent.0008`）
- 高频问法：“不用原生工具调用，你怎么实现一个 ReAct Agent？”（→ `q.agent.0009`）
- 进阶问法：“有了原生工具调用和推理模型，ReAct 还有意义吗？”（→ `q.agent.0010`）
- 回答框架：**Thought / Action / Observation 循环 → 解决了什么（对比 CoT 和 Act-only）→ 实现要点（截断、解析、终止）→ 局限 → 与规划、反思、原生工具调用的关系**

## 动手

**15 分钟最小验证（本机纯 Python）**：用纯 Python 写一个 50 行以内的离线对比脚本，准备 `get_tracking` 和 `get_forecast` 两个内存字典工具，并构造一个脚本化 Mock 模型依次模拟三类典型异常：① 未截断时一口气自编 `Observation`；② 输出漏掉右括号导致格式解析失败；③ 重复查询同一订单号。分别跑「朴素正则循环」与上面「Production Pattern」两版代码，确认防护版能安全拦截全部三类故障并按步数收敛；随后再把 `Action: tool[arg]` 改成结构化 `tool_calls` 字典，直观对比解析复杂度。

## 参考来源

- [ReAct: Synergizing Reasoning and Acting in Language Models](https://arxiv.org/abs/2210.03629) — `src.paper-react`（原始论文：方法、实验与错误分析）
- [ReWOO: Decoupling Reasoning from Observations](https://arxiv.org/abs/2305.18323) — `src.paper-rewoo`（交替模式的 token 冗余问题与改进）
- [Hello-Agents · 第四章 4.2 ReAct](https://github.com/datawhalechina/hello-agents) — `src.hello-agents`（中文的 ReAct 从零实现与调试技巧）
- [Hugging Face Agents Course · Unit 1](https://github.com/huggingface/agents-course) — `src.hf-agents-course`（Thought / Action / Observation 循环）
- [LLM Powered Autonomous Agents](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent`（ReAct 在 Agent 框架中的位置）
