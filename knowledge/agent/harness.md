---
id: agent.harness
title: Coding Agent 与 Harness 设计
level: L3
prerequisites: [agent.loop, prompt.context-engineering]
tags: [harness, coding-agent, context-management, compaction, permissions, sandbox, hooks, subagent]
interview_weight: medium
sources:
  - id: src.claude-code-docs
  - id: src.anthropic-long-running-harness
  - id: src.paper-swe-agent
  - id: src.anthropic-context-engineering
  - id: src.anthropic-claude-code-sandboxing
related_questions: [q.agent.0057, q.agent.0058]
related_exercises: []
status: draft
updated: 2026-11-18
---

## TL;DR

Harness 是包在模型外面、让模型成为 Agent 的那一层程序。它负责组装上下文、提供并执行工具、管理权限和沙箱、在上下文快满时做压缩、派生子 Agent、在关键节点触发 hooks，并记录 trace 和检查点。模型负责“想”，harness 负责“看到什么、能做什么、怎样安全地做”。对 coding agent 这类长时间运行、会产生真实副作用的系统来说，harness 的设计在很大程度上决定了它的可靠性和安全性。

## 为什么需要它

`agent.loop` 中已经提到“工具由 harness 执行”，而一个可用的 coding agent 要处理的问题远不止一个 while 循环：

- 代码库远大于上下文窗口，必须决定**看什么、什么时候看**；
- 任务可能持续几十到上百步，上下文会多次填满；
- 工具会改文件、跑 shell、推代码，产生**真实且可能不可逆的副作用**；
- “看起来改完了”不等于“真的能用”，需要**验证闭环**；
- 用户需要能中途插话纠偏、撤销修改、审计 Agent 做过什么。

SWE-agent 的研究提出了“Agent-计算机接口（Agent-Computer Interface，ACI）”的概念：语言模型 Agent 需要一套按它的能力专门设计的命令和反馈格式，而不是直接沿用给人类设计的软件界面。这样的接口能让它更好地编辑文件、浏览代码仓库、运行测试。harness 本质上就是在设计这层接口。

## 核心原理

```mermaid
flowchart LR
  U["用户 / CI"] --> A["上下文组装"]
  A --> M["模型推理"]
  M -->|"工具调用"| P{"权限策略 + hooks"}
  P -->|"拒绝"| A
  P -->|"询问"| U
  P -->|"允许"| X["沙箱内执行"]
  X --> O["输出处理：截断 / 摘要"]
  O --> A
  A -.->|"接近上限"| C["压缩 / 外部记忆"]
  M -.->|"子任务"| S["子 Agent（独立上下文）"]
  S -.->|"摘要"| A
```

| 组件 | 职责 | 典型做法 |
|---|---|---|
| 上下文组装 | 决定每一轮模型能看到什么 | 系统提示 + 工具定义 + 项目指令文件（如 `AGENTS.md`）+ 环境信息（工作目录、git 状态）+ skill 索引；代码不预先塞入，而是让 Agent 用搜索和读取工具**按需获取** |
| 工具层（ACI） | 提供适合模型使用的操作 | 按范围读文件并附行号；用精确字符串替换来编辑，而不是重写整个文件；提供 glob 和 grep 搜索、shell、网页获取；输出过长时截断或分页；错误信息要可操作 |
| 权限与沙箱 | 控制能做什么、在哪里做 | allow / ask / deny 规则；只读或计划模式、自动编辑模式等；操作系统级的文件系统和网络隔离；凭据放在沙箱之外 |
| 上下文管理 | 让长任务不被上下文上限卡住 | 清理旧的工具输出；压缩（compaction），即把历史摘要成要点；把持久规则写进项目指令文件；把进度写进外部文件 |
| 子 Agent | 隔离大量中间过程 | 检索、调研类子任务交给独立上下文完成，只回传摘要（见 `agent.multi-agent`） |
| Hooks | 在生命周期事件上执行确定性的代码 | 工具调用前拦截危险命令；编辑后自动格式化或运行 lint；会话开始时注入上下文；压缩前保存状态 |
| 状态与恢复 | 可以撤销、可以续跑 | 编辑前做文件快照（检查点）；会话持久化与恢复；git 提交作为天然的回滚点 |
| 可观测与控制 | 可以审计、可以干预 | trace 记录每一步；token 和费用预算；用户随时中断或插话纠偏；无头（headless）模式供 CI 使用 |

一个带有这些组件的循环骨架：

```python
def run(task):
    ctx = assemble(SYSTEM, project_instructions(), env_info(), skill_index(), task)
    while not finished(ctx) and within_budget():
        if tokens(ctx) > COMPACT_AT:
            hooks("pre_compact", ctx)
            ctx = compact(ctx)               # 保留目标、关键决策、未完成事项和最近的文件状态
        resp = llm(ctx, tools=visible_tools())
        for call in resp.tool_calls:
            decision = policy(call)          # 规则 + 当前模式 + PreToolUse 类 hook
            if decision == "ask":
                decision = ask_user(call)
            if decision == "deny":
                ctx.add(denied(call)); continue   # 把拒绝原因告诉模型，让它换一种做法
            snapshot_if_edit(call)
            out = sandbox.run(call)          # 文件系统和网络都受限
            hooks("post_tool", call, out)    # 如自动格式化、运行 lint
            ctx.add(clip(out))
        trace.log(resp, usage())
```

## 关键细节与变体

- **按需检索与预建索引**：许多 coding agent 主要依靠 glob、grep、读文件这类工具让模型自己去找代码（即时、agentic 检索），并在开头加载少量常驻信息（如项目指令文件）。好处是始终读到最新代码、不必维护索引；代价是工具调用次数更多。大型代码库也可以与向量索引或符号索引结合使用。
- **验证闭环**：harness 要让“验证”变得便宜。把测试、类型检查、构建命令写进项目指令文件；Web 应用最好能做端到端验证，例如浏览器自动化。只跑单元测试或接口请求，容易漏掉端到端才会暴露的问题。
- **跨多个上下文窗口的长任务**：只靠压缩不够，每次压缩都会丢失细节。更稳的做法是把状态**外置**：一份结构化的任务清单（每项带“是否通过”的标记）、一份进度日志、清晰的 git 提交，以及一个启动环境的脚本。每个新会话都按“读进度 → 确认环境正常 → 只挑一项任务 → 实现并做端到端验证 → 提交并更新进度”的顺序推进。常见失败有四种：试图一次做完所有事，做到一半上下文就耗尽了；看到已有进度就过早宣布完成；结束时留下坏掉的环境；只跑单元测试或接口请求、没有做端到端验证，就把功能标记为完成。
- **交互模式与无头模式**：循环相同，区别在于无头模式下没有人可以回答“询问”。因此必须预先配置好更严格的权限和沙箱，并把运行结果写进可审计的日志或 PR。
- **提示缓存友好**：系统提示和工具定义构成稳定的前缀，工具列表保持确定的顺序，动态内容放在后面，这样能提高缓存命中率，降低成本和延迟（见 `infra.cost-latency`）。

## 工程实践与权衡

| 权衡 | 说明 |
|---|---|
| 自主性与安全 | 每步都要审批会造成审批疲劳，用户最后会不看就点同意。更好的做法是用沙箱圈定一个“安全区”，区内操作不再询问，人工确认只留给越界或不可逆的操作（见 `agent.safety`） |
| 提示词与代码 | 偏好和风格写进指令文件；**必须做到**的约束（禁止某些命令、提交前跑 lint）用权限规则或 hooks 来强制执行，因为提示词只是软约束 |
| 上下文与信息完整 | 压缩会丢细节。持久规则放进项目指令文件，状态写进外部文件；允许用户指定压缩时保留哪些重点 |
| 工具数量与准确性 | 工具越多，选错的概率和上下文开销越大。核心工具保持精简，MCP 工具和 skill 按需加载 |
| 自建与复用 | 自建 harness 可控性最高，但权限、沙箱、压缩、恢复都要自己实现；也可以基于现成的 Agent SDK 或 CLI 做二次开发（见 `agent.frameworks`） |

## 常见误区

- **“harness 就是一个调 API 的 while 循环”**：真正的难点在上下文、权限、恢复和验证。
- **把所有约束都写进提示词**：关键约束需要权限规则或 hooks 来保证。
- **一开始就把整个仓库塞进上下文**：成本高，噪声大，而且很快就会过期。
- **把压缩当成长任务的记忆**：跨窗口的状态应该外置到文件和 git 中。
- **只有“全部允许”或“每步询问”两种模式**：前者不安全，后者让人疲于审批，应该用沙箱划出中间地带。
- **没有验证就宣称完成**：harness 要为模型提供测试和验证手段，并要求它使用。

## 面试视角

- 高频问法：“一个 coding agent 的 harness 由哪些部分组成？各自解决什么问题？”（→ `q.agent.0057`）
- 设计 / 场景题：“让 Agent 连续工作几个小时完成一个大任务，上下文会多次溢出，你怎样设计 harness？”（→ `q.agent.0058`）
- 回答框架：**模型与 harness 的分工 → 组件清单（上下文、工具/ACI、权限与沙箱、上下文管理、子 Agent、hooks、恢复、可观测）→ 讲深两到三个组件的取舍 → 长任务的外部状态 → 怎样验证 → 怎样评测（见 `eval.agent-eval`、`sysdesign.coding-agent`）**

## 动手

暂无（建议：在最小 Agent 循环上依次加入“读文件带行号 + 字符串替换编辑”工具、deny 规则、超过阈值后自动摘要压缩，比较加入前后完成同一个小重构任务的步数和成功率）

## 参考来源

- [How Claude Code Works](https://code.claude.com/docs/en/how-claude-code-works) — `src.claude-code-docs`（一个 harness 的实际组成：工具分类、上下文与压缩、skill 和 subagent、检查点、权限模式；同站的 hooks、permissions、sandboxing 页面）
- [Effective Harnesses for Long-Running Agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents) — `src.anthropic-long-running-harness`（跨上下文窗口的外部状态、一次只做一项、端到端验证）
- [SWE-agent: Agent-Computer Interfaces](https://arxiv.org/abs/2405.15793) — `src.paper-swe-agent`（ACI 概念）
- [Effective Context Engineering for AI Agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) — `src.anthropic-context-engineering`（即时检索、压缩、结构化笔记、子 Agent）
- [Making Claude Code Safer with Sandboxing](https://www.anthropic.com/engineering/claude-code-sandboxing) — `src.anthropic-claude-code-sandboxing`（审批疲劳，文件系统与网络双重隔离）
