---
id: q.agent.0002
title: 什么是 Agent，它和 Workflow 有什么区别
topics: [agent.overview, agent.loop]
type: concept
difficulty: 2
roles: [role.agent-engineer, role.llm-app-engineer]
interview_weight: high
time_min: 5
sources:
  - id: src.anthropic-building-effective-agents
  - id: src.lilianweng-agent
status: draft
updated: 2026-11-17
---

## 题目

你怎么定义一个基于 LLM 的 Agent？它和用 LLM 搭起来的 workflow（比如固定几步的处理流水线）本质区别在哪里？请各举一个例子。

## 考察意图

考察候选人能否抓住“控制流由谁决定”这一核心区别，而不是停留在“用了大模型”“用了工具”这类表面特征；能否举出恰当的例子，并意识到两者在可控性和成本上的取舍。

## 参考答案要点

1. **定义**：Agent 是模型在循环中根据环境反馈，自主决定下一步（调用什么工具、是否继续、何时结束）的系统；workflow 是由开发者用代码预先编排好执行路径、LLM 只完成其中某些步骤的系统。两者都属于 agentic system。
2. **本质区别在控制流**：区别在于步骤数量和执行路径是否事先确定、由谁决定。用了工具、有多个步骤，甚至有固定轮数的循环，都不足以说明它是 Agent。
3. **组成**：常见的拆分方式是 LLM + 规划 + 记忆 + 工具使用；基本构件是“增强型 LLM”，即接入了检索、工具和记忆的模型。
4. **例子**：
   - workflow：工单先分类，再路由到不同的处理流程；文档先生成大纲，经过检查后再写正文。
   - Agent：根据 issue 描述自己查找代码、修改多个文件并运行测试，直到测试通过的 coding agent。
5. **取舍**：workflow 可预测、便宜、容易调试；Agent 更灵活，但成本和延迟更高，误差会逐步累积，需要护栏和步数上限。实践中应该从最简单的方案开始，必要时再升级，两者也可以混合使用。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 给出以“控制流 / 下一步由谁决定”为核心的定义 | 3 |
| 2 | 指出“用了工具、有多个步骤”等表面特征不足以区分两者 | 2 |
| 3 | workflow 和 Agent 各给出一个贴切的例子 | 2 |
| 4 | 说明两者在可预测性、成本、延迟、误差累积上的取舍 | 2 |
| 5 | 提到 Agent 的组成（规划、记忆、工具），或两者可以混合使用 | 1 |

## 追问链

1. 一个“生成 → 评审 → 改写，最多 3 轮”的系统，算 workflow 还是 Agent？为什么？
2. 编排者-工作者（orchestrator-workers）模式中，子任务由 LLM 动态拆分，它更接近哪一边？
3. 如果业务方坚持“要做一个 Agent”，而你认为不需要，你会怎么说服对方？
4. 为什么步骤越多，Agent 越需要验证和纠错机制？

## 常见错误 / 减分项

- 把“调用了 LLM API”或“用了某个 Agent 框架”当成 Agent 的定义
- 认为 Agent 一定优于 workflow，或者把 Agent 等同于“完全自主、无人干预”
- 只会背定义，举不出例子，或者把例子分错类
