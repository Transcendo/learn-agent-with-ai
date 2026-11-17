---
id: agent.tool-use
title: 工具调用 / Function Calling
level: L1
prerequisites: [agent.loop]
tags: [tool-use, function-calling, json-schema, aci, tool-design]
interview_weight: high
sources:
  - id: src.anthropic-building-effective-agents
    anchor: "Appendix 2: Prompt engineering your tools"
  - id: src.anthropic-writing-tools
  - id: src.paper-toolformer
  - id: src.lilianweng-agent
    anchor: Tool Use
  - id: src.hf-agents-course
    path: units/en/unit1/tools.mdx
  - id: src.ms-ai-agents-for-beginners
    path: 04-tool-use
related_questions: [q.agent.0005, q.agent.0006, q.agent.0007]
related_exercises: [ex.agent.mini-loop]
status: draft
updated: 2026-11-17
---

## TL;DR

**工具调用（Tool Use / Function Calling）** 让模型以结构化形式（工具名 + JSON 参数）表达“我想调用某个外部函数”，由应用程序执行后把结果回传给模型。它是 Agent 与外部世界交互的接口。实际效果往往不取决于模型，而取决于**工具本身的设计**：名称、描述、参数和返回内容。

## 为什么需要它

LLM 有几个先天限制：知识有截止时间，拿不到私有或实时数据，不擅长精确计算，也不能对外部系统产生作用（下单、发消息、写文件）。工具调用正好弥补这些不足。

早期做法是让模型输出约定格式的文本，再用正则表达式解析（见 `agent.react`），这种方式很脆弱。原生 Function Calling 中，模型经过专门训练，会输出可解析的结构化调用，API 再把它作为独立字段返回，可靠性大幅提高。

## 核心原理

```mermaid
sequenceDiagram
  participant App as 应用 / Harness
  participant LLM as 模型
  participant Tool as 工具 / 外部系统
  App->>LLM: 消息 + 工具定义（名称 / 描述 / 参数 Schema）
  LLM-->>App: 工具调用 {id, name, arguments}
  App->>App: 解析并校验参数、检查权限
  App->>Tool: 实际执行
  Tool-->>App: 结果或错误
  App->>LLM: 工具结果 {call_id, content}
  LLM-->>App: 最终回答（或继续调用）
```

1. **声明工具**：请求中带上每个工具的名称、描述和参数的 JSON Schema。不同厂商的字段名不同，但结构相近：

```json
{
  "name": "get_order_status",
  "description": "按订单号查询订单状态和物流进度。只读，不会修改订单。用户询问发货、物流、到货时间时使用；申请退款请使用 create_refund。",
  "input_schema": {
    "type": "object",
    "properties": {
      "order_id": {"type": "string", "description": "订单号，格式如 ORD-20260101-0001"},
      "include_tracking": {"type": "boolean", "description": "是否返回物流轨迹，默认 false"}
    },
    "required": ["order_id"]
  }
}
```

2. **模型决策**：直接回答，或输出一个或多个工具调用。
3. **应用执行**：模型只表达调用意图，由 harness 校验参数、检查权限并实际执行（与 `agent.loop` 一致）。
4. **回传结果**：以工具结果消息的形式回填，并通过**调用 ID** 与对应的请求关联。错误信息也要回填。
5. **继续推理**：模型根据结果决定是继续调用还是给出最终回答。

**模型是怎么“学会”调用工具的？** 厂商通常会把工具定义按模型训练时使用的格式注入提示（一般放在系统提示里），模型经过专门的微调和对齐训练，学会在合适的时机输出特定格式的调用，API 再把它解析成结构化字段。由此可以推出两点：**工具描述本身就是提示词**；**工具定义会占用上下文 token**。Toolformer（2023）从研究角度说明了这种能力可以通过训练获得：先让模型在文本中标注候选 API 调用并实际执行，只保留那些能降低后续 token 预测损失的调用作为训练数据，再进行微调。这样，模型就学会了“何时调用、调用什么、传什么参数”。

## 关键细节与变体

- **调用控制（tool choice）**：多数 API 支持几种模式：自动决定、必须调用（指定工具或任意工具）、禁止调用。强制调用常用于把工具当作结构化抽取的手段。
- **并行工具调用**：模型一次返回多个调用，harness 可以并发执行，再按调用 ID 分别回填。有依赖关系或有副作用的调用要谨慎并行。
- **严格模式 / 约束解码**：截至 2026 年，多家主流 API 提供基于约束解码（constrained decoding）的严格 Schema 模式，可以保证参数在**语法上**符合 JSON Schema，但不保证**语义上**正确（订单号是否存在、日期是否合理）。业务校验仍然要做。
- **与结构化输出的关系**：两者底层机制相近，语义不同。工具调用表示“需要外部执行”，结构化输出表示“最终答案的格式”（见 `prompt.structured-output`）。
- **工具的类型**：只读的（查询、检索）和有副作用的（写库、发消息、付款）；本地函数和远程服务；通过 MCP 等协议接入的第三方工具（见 `agent.mcp`）；以及让模型写代码、在沙箱中运行的代码执行工具。

## 工程实践与权衡

**像设计 UI 一样设计 Agent-计算机接口（ACI）：**

| 原则 | 做法 |
|---|---|
| 按任务设计，而不是按接口 | 不要把每个 REST 端点 1:1 封装成工具；把常被连续调用的操作合并，例如用一个“安排会议”工具代替“列用户 + 查日程 + 建日程”三个工具 |
| 名称和边界清晰 | 每个工具只有一个明确用途；相似工具用命名空间前缀区分（如 `jira_search` 和 `wiki_search`）；在描述中写清何时使用、何时不用 |
| 参数防呆（poka-yoke） | 参数命名无歧义（用 `user_id`，不用 `user`）；用 enum 限定取值；要求不容易出错的格式，例如绝对路径 |
| 返回高信号内容 | 返回模型下一步能直接用的字段（可读名称，而不是一串 UUID）；可以提供简洁 / 详细两种返回格式 |
| 控制返回大小 | 分页、过滤、截断，并设置合理的默认值；截断时告诉模型如何缩小范围 |
| 可操作的错误信息 | 说明哪里错了、应该怎么改，而不是返回错误码或堆栈 |
| 评测驱动迭代 | 用真实的多步任务构建评测集，统计成功率、调用次数、参数错误率和 token 消耗，阅读完整轨迹找问题 |

**安全：**

- 最小权限：只提供当前任务需要的工具，读写分离。
- 有副作用的操作：参数校验、幂等键、人工确认，并尽量可回滚。
- 工具返回的内容不可信：网页、邮件、文档中可能藏有提示注入（见 `prompt.injection`、`agent.safety`）。
- 凭证不经过模型：认证信息由 harness 注入，不要让模型在参数中传递密钥。

**工具数量**：工具越多，定义占用的上下文就越多，选择也越容易出错。常见对策包括：精简和合并工具、按场景动态加载工具子集（工具检索）、分层选择（先选领域再选工具），以及把某个领域交给子代理负责。

## 常见误区

- 以为模型自己执行了函数，或者能直接访问外部系统。
- 以为参数符合 Schema 就等于调用正确，省略业务校验。
- 工具描述一句话带过，把精力全部放在系统提示上。
- 把底层 API 原样暴露给模型，返回大量无关字段和难以理解的 ID。
- 工具出错时直接抛异常终止，或者回填一段难以理解的堆栈信息。
- 有副作用的工具没有确认、幂等和权限控制。

## 面试视角

- 高频问法：“Function Calling 的完整流程是什么？模型为什么能输出合法的调用？”（→ `q.agent.0005`）
- 高频问法：“Agent 总是选错工具、填错参数，你怎么排查？”（→ `q.agent.0006`）
- 高频问法：“要把几百个内部 API 接给 Agent，你会怎么设计工具层？”（→ `q.agent.0007`）
- 回答框架：**定义 → 决策 → 执行（在 harness）→ 按 ID 回填 → 模型能力从何而来 → 工具设计原则（ACI）→ 安全与权限 → 用评测迭代**

## 动手

实验 `ex.agent.mini-loop`（`exercises/agent/mini-loop/`，约 45 分钟）：实现工具调用的执行与结果回填，包括未知工具和工具异常的错误回填。

延伸练习：为同一个能力写一版“糟糕”和一版“规范”的工具定义，在 20 条测试指令上对比工具选择和参数的正确率）

## 参考来源

- [Building Effective Agents · Appendix 2: Prompt engineering your tools](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（ACI、工具格式选择、防呆设计）
- [Writing Effective Tools for AI Agents](https://www.anthropic.com/engineering/writing-tools-for-agents) — `src.anthropic-writing-tools`（工具合并、命名空间、返回内容与 token 效率、评测驱动）
- [Toolformer: Language Models Can Teach Themselves to Use Tools](https://arxiv.org/abs/2302.04761) — `src.paper-toolformer`（通过自监督学会调用 API）
- [LLM Powered Autonomous Agents · Tool Use](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent`（工具增强 LLM 的研究脉络）
- [Hugging Face Agents Course · Unit 1 Tools](https://github.com/huggingface/agents-course) — `src.hf-agents-course`（工具的定义与描述方式）
- [AI Agents for Beginners · 04 Tool Use](https://github.com/microsoft/ai-agents-for-beginners) — `src.ms-ai-agents-for-beginners`（工具使用设计模式与可信性考虑）
