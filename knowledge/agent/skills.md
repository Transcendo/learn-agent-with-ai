---
id: agent.skills
title: Agent Skills 与能力封装
level: L2
prerequisites: [agent.tool-use, prompt.context-engineering]
tags: [skills, progressive-disclosure, capability-packaging, context-engineering]
interview_weight: medium
sources:
  - id: src.anthropic-agent-skills
  - id: src.agentskills-spec
    anchor: Specification
  - id: src.claude-cookbooks
    path: skills
  - id: src.claude-code-docs
related_questions: [q.agent.0053, q.agent.0054]
related_exercises: []
status: draft
updated: 2026-11-18
---

## TL;DR

Agent Skill 把一项能力打包成**一个文件夹**：一份 `SKILL.md`（YAML 头部写 `name` 和 `description`，正文是 Markdown 指令），再加上可选的脚本、参考文档和模板。Agent 启动时只看到每个 skill 的名称和描述。当它判断某个 skill 与当前任务相关时，才读入完整指令；需要时再去读附带文件或执行脚本。这种逐层加载叫**渐进式披露（progressive disclosure）**。它要解决的问题是：怎样把大量“怎么做”的程序性知识交给 Agent，同时又不撑满上下文。

## 为什么需要它

通用模型缺少组织内部的流程知识，比如发布流程、报表格式、品牌规范、某个内部库的正确用法。把这些知识交给 Agent，传统做法各有短板：

- **全部写进系统提示**：每轮都要加载。内容一多，上下文膨胀，成本上升，不同规则之间还会互相干扰。
- **做成工具**：工具适合执行原子动作，但很难承载“按什么顺序做、遇到什么情况怎样判断”这类流程知识。
- **微调模型**：成本高、迭代慢，知识更新困难，也难以审计。

Skill 的思路是给 Agent 一份**按需翻阅的操作手册**，再配一个工具箱。平时只占几行目录，用到时才翻开对应的章节。

## 核心原理

**目录结构**（遵循开放规范 agentskills.io 的约定）：

```text
release-checklist/            # 目录名与 name 一致
├── SKILL.md                  # 必需：头部元数据 + 指令正文
├── references/rollback.md    # 可选：详细参考，按需读取
├── scripts/check_version.py  # 可选：可执行脚本
└── assets/changelog.tpl      # 可选：模板、数据等静态资源
```

```markdown
---
name: release-checklist
description: 按公司流程发布服务新版本，包括版本号检查、变更日志和灰度步骤。当用户提到发布、上线、打 tag、回滚时使用。
---
1. 运行 scripts/check_version.py，确认版本号符合规范……
2. 如果需要回滚，阅读 references/rollback.md……
```

**三层加载**

| 层级 | 何时进入上下文 | 内容 | 体量 |
|---|---|---|---|
| 1. 元数据 | 会话开始时，所有 skill 都加载 | `name` + `description` | 很小（规范估计每个约 100 token），相当于目录 |
| 2. 指令 | 模型判断相关、激活该 skill 时 | `SKILL.md` 正文 | 规范建议少于 5000 token、500 行以内 |
| 3. 资源 | 执行过程中按需 | 参考文档、模板；脚本**只有输出**进入上下文 | 理论上不受上下文限制 |

```mermaid
flowchart LR
  S["会话开始：加载所有 skill 的元数据"] --> T{"任务与某个 description 匹配？"}
  T -->|"否"| N["正常执行"]
  T -->|"是"| L["读入 SKILL.md 正文"]
  L --> R["按需读取 references / 执行 scripts"]
  R --> D["完成任务"]
```

两个前提：

1. **触发靠描述**：是否激活一个 skill，主要由模型根据 `description` 判断，部分产品也支持用户显式调用。因此 description 的作用相当于工具描述，起路由作用。
2. **需要执行环境**：读取文件、运行脚本都要求 Agent 有文件系统和代码执行能力，通常还要配合沙箱。

## 关键细节与变体

**和其他扩展方式的区别**（面试高频）：

| 方式 | 本质 | 进入上下文的方式 | 适合 |
|---|---|---|---|
| 系统提示 / 项目指令文件 | 常驻的文本 | 每次都完整加载 | 少量、始终适用的规则和约定 |
| Tool | 由 harness 执行的原子动作 | 工具定义通常常驻 | “做一件事”：查询、写文件、调 API |
| MCP | 连接外部系统的协议（见 `agent.mcp`） | server 提供的工具定义 | 把外部工具和数据标准化地接入、跨应用复用 |
| Skill | 程序性知识 + 可选脚本和资源 | 元数据常驻，正文和资源按需加载 | “这类任务怎么做”：流程、规范、领域技巧 |
| Subagent | 在独立上下文中运行的另一个循环（见 `agent.multi-agent`） | 只把结论回传给主上下文 | 隔离大量中间过程、并行探索 |

这几种方式**可以组合**，并不互斥。skill 可以写明“用某个 MCP 工具查数据，再用脚本生成报表”；subagent 也可以加载 skill。

**规范要点**（以 agentskills.io 为准）：`name` 最长 64 个字符，只能由小写字母、数字和连字符组成（不能以连字符开头或结尾，也不能有连续的连字符），并与目录名一致；`description` 要同时说明“做什么”和“什么时候用”；可选字段包括 license、compatibility、metadata，以及实验性的 `allowed-tools`（预先授权该 skill 可以使用的工具）。规范建议 `SKILL.md` 保持精简，把细节拆到 references 中，引用层级只保留一层。

**脚本的价值**：排序、解析文件、校验格式这类确定性操作，用代码完成比让模型逐 token 生成更可靠，也更省钱。脚本源码不必进入上下文，只有它的输出会进入，因此脚本本身既是工具，也是文档。

## 工程实践与权衡

- **description 是成败关键**：写得太宽会误触发，太窄则不触发。描述中要包含用户实际会说的关键词和触发场景。
- **评估触发和执行**：分别准备“应该触发”和“不应该触发”的测试提示，统计触发准确率；再检查触发之后的执行结果是否符合流程。
- **粒度**：一个 skill 只做一类任务。大段参考资料拆成多个文件，让 Agent 只读需要的部分。
- **工程化管理**：skill 就是普通文件，可以放进 git，走 code review、做版本管理、在团队之间共享。
- **安全**：skill 同时包含指令和代码。来源不明的 skill 可能夹带恶意指令、窃取数据，或在执行时访问外网。只安装可信来源的 skill，审计其中的脚本、依赖和联网行为，并在沙箱中运行。`allowed-tools` 这类预授权要谨慎使用（见 `agent.safety`）。
- **局限**：skill 是否被用上取决于模型的判断，属于“软约束”。必须严格按步骤执行的流程，应该用代码编排（workflow）或 hooks 来保证，不要只依赖 skill。

## 常见误区

- **“skill 就是提示词模板”**：skill 还包括渐进加载机制、脚本和资源文件。
- **“有了 skill 就不需要 MCP 了”**：两者互补。MCP 负责连接外部系统，skill 负责教 Agent 怎样把这些能力用好。
- **把所有内容都写进 SKILL.md**：违背渐进式披露，激活一次就占掉大量上下文。
- **description 写得很空泛**：比如“帮助处理文档”，模型无法判断什么时候该用它。
- **认为 skill 能保证流程一定被执行**：它只是说明书，关键约束仍然要靠 harness 的权限、hooks 或 workflow 来强制落实。

## 面试视角

- 高频问法：“Agent Skills 是什么？和 tool、MCP、subagent 有什么区别？”（→ `q.agent.0053`）
- 场景题：“一份很长的内部流程文档加几个脚本，怎样交给 Agent 使用？”（→ `q.agent.0054`）
- 回答框架：**要解决的问题（程序性知识 vs 上下文预算）→ 文件夹结构 → 三层渐进加载 → 依靠 description 触发 → 与 tool / MCP / subagent / 系统提示的对比 → 安全与评估 → 什么时候应该改用 workflow 来强制执行**

## 动手

暂无（建议：为自己常做的一项任务写一个 skill，包含一个脚本和一个 reference 文件；再写 5 条应触发和 5 条不应触发的提示，测试触发是否准确）

## 参考来源

- [Equipping Agents for the Real World with Agent Skills](https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills) — `src.anthropic-agent-skills`（skill 的动机、三层渐进式披露、脚本的作用、安全提示）
- [Agent Skills Specification](https://agentskills.io/specification) — `src.agentskills-spec`（目录结构、frontmatter 字段约束、体量建议）
- [Claude Cookbooks：skills](https://github.com/anthropics/claude-cookbooks/tree/main/skills) — `src.claude-cookbooks`（skill 示例与 notebook）
- [How Claude Code Works](https://code.claude.com/docs/en/how-claude-code-works) — `src.claude-code-docs`（skill 在 harness 中按需加载、与 subagent 一起管理上下文的方式）
