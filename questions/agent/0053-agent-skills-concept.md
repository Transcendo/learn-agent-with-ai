---
id: q.agent.0053
title: Agent Skills 的加载机制及其与 tool / MCP / subagent 的区别
topics: [agent.skills, prompt.context-engineering]
type: concept
difficulty: 2
roles: [role.agent-engineer]
interview_weight: medium
time_min: 6
sources:
  - id: src.anthropic-agent-skills
  - id: src.agentskills-spec
status: reviewed
updated: 2026-11-17
---

## 题目

现在不少 Agent 产品都支持 “Skills”。请解释 skill 是什么、它是怎样被加载到模型上下文里的，以及它和 tool、MCP、subagent 有什么区别。

## 考察意图

考察候选人是否理解 skill 本质上是一种上下文工程手段：用渐进式披露按需加载程序性知识。同时考察能否准确区分几种常见的 Agent 扩展方式，而不是把它们混为一谈。

## 参考答案要点

1. **定义与结构**：skill 是一个文件夹，核心是 `SKILL.md`，YAML 头部包含 `name` 和 `description`，正文是 Markdown 指令；文件夹里还可以放脚本、参考文档和模板。它封装的是“这类任务该怎么做”的程序性知识。
2. **渐进式披露的三层加载**：
   - 会话开始时，只加载所有 skill 的名称和描述，体量很小；
   - 模型判断某个 skill 与当前任务相关时，才读入它的 `SKILL.md` 正文；
   - 执行过程中，再按需读取参考文档或运行脚本。脚本源码不必进入上下文，只有输出会进入。
   - 这样设计是为了在上下文预算有限的前提下，挂载大量知识。
3. **触发机制**：是否激活 skill 主要由模型根据 `description` 判断，部分产品也支持用户显式调用。因此 description 的写法直接决定 skill 会不会被用上。
4. **与其他方式的区别**：
   - tool 是由 harness 执行的原子动作，定义通常常驻在上下文中；
   - MCP 是把外部系统的工具和数据标准化接入的协议；
   - subagent 是在独立上下文中运行的另一个 Agent 循环，用来隔离中间过程；
   - 系统提示中的内容每轮都会完整加载。
   - 这些方式可以组合使用：skill 可以指导模型如何调用 MCP 工具，subagent 也可以加载 skill。
5. **前提与局限**：skill 需要文件系统和代码执行环境；它是软约束，模型可能不触发；第三方 skill 包含指令和代码，需要审计，并在沙箱中运行。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 说清定义与结构：SKILL.md（name + description + 指令）以及可选的脚本和资源 | 2 |
| 2 | 讲清渐进式披露的三层加载，并指出目的是节省上下文 | 3 |
| 3 | 指出触发主要依靠 description | 1 |
| 4 | 与 tool、MCP、subagent 的区别讲对至少两项，并说明它们可以组合 | 3 |
| 5 | 提到局限或安全风险（软约束、需要执行环境、第三方 skill 需审计） | 1 |

## 追问链

1. 为什么不直接把这些说明写进系统提示？什么情况下反而应该写进系统提示？
2. 安装了 50 个 skill 以后经常误触发，你怎么排查和优化？
3. 把一个脚本放在 skill 里，和把它直接注册成一个 tool，有什么区别？
4. 怎么评估一个 skill 是否“好用”？

## 常见错误 / 减分项

- 认为 skill 就是提示词模板
- 认为 skill 的全部内容在会话开始时就加载进上下文
- 认为 skill 可以取代 MCP，或者把两者混为一谈
- 忽略第三方 skill 的安全风险
