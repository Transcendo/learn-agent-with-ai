---
id: q.agent.0009
title: 只用文本补全接口实现 ReAct Agent
topics: [agent.react, agent.loop]
type: scenario
difficulty: 3
roles: [role.agent-engineer]
interview_weight: medium
time_min: 8
sources:
  - id: src.paper-react
  - id: src.hello-agents
    path: docs/chapter4
    anchor: 4.2 ReAct
status: reviewed
updated: 2026-11-17
---

## 题目

假设你只能使用一个不支持原生工具调用的模型（只有文本补全接口），你会怎么实现一个 ReAct Agent？有哪些容易踩的坑？

## 考察意图

考察候选人对 ReAct 落地机制的掌握：提示格式、截断生成、动作解析、错误处理和终止条件；同时看候选人是否理解原生工具调用到底替开发者解决了哪些问题。

## 参考答案要点

1. **提示设计**：说明可用的动作及参数格式（如 `search[query]`、`finish[answer]`），给出 1–2 条完整的示例轨迹，要求模型严格按 Thought / Action / Observation 的格式输出。
2. **截断生成**：设置停止序列（如 `Observation`），让模型写完 Action 就停下。否则模型会自己编造 Observation，相当于幻想出工具的返回结果。
3. **解析与执行**：用正则表达式或简单的语法解析 Action；动作名不存在或格式错误时，把错误说明作为 Observation 回填，让模型重试。动作由程序执行，结果截断或摘要后作为 Observation 追加到提示中。
4. **循环控制**：`finish` 动作是正常的终止方式；最大步数、重复动作检测、超时和 token 预算是硬上限。达到上限时，返回降级答案或明确报告失败。
5. **上下文管理**：轨迹会越来越长，需要截断旧的 Observation 或做摘要；示例轨迹本身占用的 token 也要算进去。
6. **对比原生工具调用**：原生 API 中，经过训练的模型直接输出结构化调用，参数有 Schema 约束，解析更稳定，也不需要手写停止序列。ReAct 的思想没有变，只是格式被工程化了。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 在提示中定义动作格式，并给出示例轨迹 | 2 |
| 2 | 用停止序列截断生成，避免模型编造 Observation | 2 |
| 3 | 动作解析有容错：格式错误或未知动作时回填提示并重试 | 2 |
| 4 | 有终止条件：`finish` 动作 + 步数上限、重复检测、预算等硬上限 | 2 |
| 5 | 提到观察结果截断与上下文增长问题，或对比原生工具调用的优势 | 2 |

## 追问链

1. 模型在一次输出里写了两个 Action，你怎么处理？
2. 工具返回了一整个网页的内容，你怎么把它放进 Observation？
3. 如果换成原生工具调用 API，代码里哪些部分可以去掉？哪些仍然需要保留？
4. 你会怎么测试解析逻辑是否足够健壮？

## 常见错误 / 减分项

- 不设置停止序列，让模型把 Observation 一起生成出来
- 解析失败时直接抛异常结束整个任务
- 只依赖 `finish` 动作结束循环，没有步数上限
