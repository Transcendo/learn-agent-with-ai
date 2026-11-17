---
id: q.agent.0050
title: MCP 的架构、原语及其与函数调用的关系
topics: [agent.mcp, agent.tool-use]
type: concept
difficulty: 2
roles: [role.agent-engineer]
interview_weight: high
time_min: 6
sources:
  - id: src.mcp-spec
status: draft
updated: 2026-11-18
---

## 题目

MCP（Model Context Protocol）最近很火。你能讲讲它是什么、由哪些角色组成、提供哪些能力吗？有人说“有了 MCP 就不需要 function calling 了”，你怎么看？

## 考察意图

考察候选人能否说清 MCP 的定位（它是应用层协议，不是模型能力）、三个角色和三类原语，尤其是能否理清 MCP 与函数调用分别处在哪一层，而不是只记得“MCP 是给 Agent 接工具用的”。

## 参考答案要点

1. **定位**：MCP 是一个开放的应用层协议，基于 JSON-RPC 2.0，规定 LLM 应用怎样以统一方式连接外部工具和数据。它把“M 个应用 × N 个集成”的重复工作变成“M + N”，思路借鉴了 LSP。
2. **三个角色**：
   - **Host** 是 LLM 应用，负责管理多个 client、取得用户同意、执行安全策略，并汇总上下文交给模型；
   - **Client** 是 host 内部的连接器，与一个 server 一一对应（1:1）；
   - **Server** 是提供能力的本地进程或远程服务。
3. **三类原语，按控制方区分**：tools 由模型决定是否调用；resources 是由应用决定何时附加的上下文数据；prompts 是由用户选择的模板或工作流。client 一侧也可以向 server 提供能力，例如 elicitation（向用户索取补充信息；2026-07-28 版中由 server 返回 `input_required` 结果、client 补齐信息后重试原请求来实现，sampling 和 roots 已被标记为废弃）。
4. **与函数调用的关系**：两者处在不同层次。
   - 模型侧仍然使用函数调用：host 把 server 的工具定义转换成模型的工具 schema，模型输出结构化调用。
   - MCP 规定的是 host 与 server 之间的部分：怎样发现工具（`tools/list`）、怎样调用（`tools/call`）、走什么传输、怎样协商能力。
   - 模型本身并不知道 MCP 的存在。所以“MCP 取代函数调用”的说法不成立。
5. **传输与边界**：标准传输有 stdio（本地子进程）和 Streamable HTTP（远程服务）。只在单个应用内部使用的少量工具，直接写函数调用更简单，不一定需要 MCP。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 说清定位：开放的应用层协议，解决多应用 × 多集成的重复接入问题 | 2 |
| 2 | 准确描述 host / client / server 三个角色及其职责（client 与 server 是 1:1） | 2 |
| 3 | 说出 tools / resources / prompts 三类原语，并指出控制方不同 | 2 |
| 4 | 讲清与函数调用的层次关系：模型侧仍用函数调用，MCP 规定 host 与 server 之间的发现和调用 | 3 |
| 5 | 提到传输方式（stdio / HTTP），或说明什么时候不需要 MCP | 1 |

## 追问链

1. resources 和 tools 都能“读数据”，什么时候适合用 resource，什么时候适合用 tool？
2. host 接入了 10 个 server 以后，模型经常选错工具，上下文也暴涨，你怎么处理？
3. stdio 和 Streamable HTTP 各适合什么场景？
4. 工具执行失败时，server 应该返回 JSON-RPC 协议错误，还是带 `isError` 标记的结果？为什么？

## 常见错误 / 减分项

- 认为 MCP 取代了函数调用，或认为模型直接连接 MCP server
- 只知道 tools，不知道 resources 和 prompts，也说不出控制方的区别
- 混淆 host 和 client，或认为一个 client 可以连接多个 server
- 认为 server 能看到完整的对话历史
- 认为“支持 MCP”就意味着安全，忽略工具描述和工具结果都不可信
