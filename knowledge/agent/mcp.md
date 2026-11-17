---
id: agent.mcp
title: Model Context Protocol
level: L2
prerequisites: [agent.tool-use]
tags: [mcp, protocol, tools, resources, prompts, json-rpc, interoperability]
interview_weight: high
sources:
  - id: src.mcp-spec
    anchor: Specification / Architecture / Transports / Security Best Practices
  - id: src.ms-ai-agents-for-beginners
    path: 11-agentic-protocols
  - id: src.claude-code-docs
related_questions: [q.agent.0050, q.agent.0051, q.agent.0052]
related_exercises: [ex.agent.mini-tool-server]
status: draft
updated: 2026-11-18
---

## TL;DR

模型上下文协议（Model Context Protocol，MCP）是一个开放的**应用层协议**，基于 JSON-RPC 2.0，规定“LLM 应用怎样连接外部工具和数据”。外部能力被封装成 **MCP server**，对外暴露三类原语：**tools**（由模型调用的函数）、**resources**（由应用附加的上下文数据）和 **prompts**（由用户选用的模板）。任何支持 MCP 的应用（host）都能直接接入。它要解决的是“M 个应用 × N 个工具”的重复集成问题，并不取代函数调用（function calling）。

## 为什么需要它

函数调用解决的是**模型怎样表达“我要调用什么”**。至于工具从哪里来、怎样被发现、怎样在不同应用之间复用，它并不负责。没有统一协议时，每个 IDE、聊天客户端、Agent 平台都要把 GitHub、数据库、内部系统各接一遍，工作量是 M×N。MCP 借鉴了语言服务器协议（LSP）的思路：在应用和能力提供方之间约定一份协议，于是集成量变成 M+N，双方也可以各自独立演进。

## 核心原理

**三个角色**

- **Host**：用户直接使用的 LLM 应用，比如 IDE、桌面聊天客户端或 Agent 运行时。它负责创建和管理多个 client，执行安全策略与用户授权，把各 server 提供的上下文汇总起来交给模型。
- **Client**：host 内部的连接器，与**一个** server 一一对应（1:1），负责收发协议消息，并维持 server 之间的隔离。
- **Server**：提供能力的程序，可以是本地进程，也可以是远程服务。它只做一件明确的事，比如“文件与 Git”或“工单系统”。

```mermaid
flowchart LR
  U["用户"] --> H
  subgraph H["Host（LLM 应用）"]
    M["模型 + Agent 循环"]
    C1["Client 1"]
    C2["Client 2"]
  end
  C1 <-->|"stdio"| S1["本地 Server：文件 / Git"]
  C2 <-->|"Streamable HTTP"| S2["远程 Server：工单 API"]
```

**Server 提供的三类原语，按“由谁控制”来区分**

| 原语 | 控制方 | 含义 | 例子 |
|---|---|---|---|
| Tools | 模型 | 可执行的函数，有名称、描述和输入的 JSON Schema | 查询数据库、创建工单 |
| Resources | 应用 | 用 URI 标识的只读上下文数据，由 host 决定何时附加 | 文件内容、表结构 |
| Prompts | 用户 | 预定义的提示模板或工作流，通常以斜杠命令等形式展示给用户 | “/review-pr” |

Client 一侧也可以向 server 提供能力。例如 **elicitation**：server 在处理请求时需要用户补充信息。早期版本中，这是由 server 主动向 client 发起请求（`elicitation/create`）实现的；2026-07-28 版改为**多轮往返请求（Multi Round-Trip Requests，MRTR）**模式：server 不再主动发请求，而是返回一个 `input_required` 结果，列出需要的信息，client 向用户索取后带上答复**重试原请求**。早期版本中的 sampling（server 借用 host 的模型）、roots（告知 server 可操作的目录边界）和 logging 在 2026-07-28 版中已被标记为废弃，迁移建议分别是直接调用模型厂商 API、通过工具参数或 server 配置传入目录、写 stderr 或使用 OpenTelemetry。

**一次 MCP 工具调用怎样嵌入 Agent 循环**（对照 `agent.loop`）：

```python
# host 侧伪代码
tools = []
for client in clients:                      # 每个 client 对应一个 server
    for t in client.list_tools():           # tools/list
        tools.append(namespaced(client, t)) # 加 server 前缀，避免重名

resp = llm(messages, tools=to_llm_schema(tools))   # 模型侧仍是普通的函数调用
for call in resp.tool_calls:
    client = route(call.name)               # 根据前缀找到对应的 server
    if needs_consent(call):                 # 由 host 负责用户同意与权限检查
        ask_user(call)
    result = client.call_tool(call.name, call.args)   # tools/call
    messages.append(tool_result(call.id, result.content, is_error=result.isError))
```

关键点：**模型并不知道 MCP 的存在**。它看到的仍然是普通的工具定义，输出的仍然是普通的工具调用。MCP 统一的是 host 与 server 之间的那一段。

## 关键细节与变体

- **传输层（transport）**：规范定义了两种标准传输。
  - **stdio**：host 把 server 作为子进程启动，双方通过 stdin/stdout 交换按行分隔的 JSON-RPC 消息，stderr 只用于日志。适合本地工具，部署简单，天然只对启动它的 client 开放。
  - **Streamable HTTP**：server 作为独立服务运行，提供单一的 HTTP 端点，可以按需用 SSE 流式返回消息。适合远程、多用户场景。它取代了早期的 HTTP+SSE 双端点传输。
  - 规范也允许自定义传输，只要保持 JSON-RPC 格式和协议语义不变。
- **版本与能力协商**：规范按日期发布版本（如 2024-11-05、2025-06-18、2025-11-25、2026-07-28）。早期版本中，双方先通过 `initialize` 握手协商版本与能力，然后维持有状态的连接。2026-07-28 版改为**无状态**：去掉了 `initialize` 握手和 Streamable HTTP 的协议级会话（`Mcp-Session-Id`），每个请求自带协议版本和 client 能力，server 通过 `server/discover` 声明自己的能力；需要跨调用保存状态时，由 server 返回显式的 handle，之后作为普通工具参数传回。面试时讲清“能力协商、按需启用特性”的思想即可，具体字段以实际所用的版本为准。
- **两类错误**：一类是协议错误，比如工具不存在、请求格式错误，走 JSON-RPC 的 error。另一类是工具执行错误，比如参数不合法、下游 API 失败，放在结果里并标记 `isError: true`。后者应该回填给模型，让它自我纠正，这与 `agent.loop` 中“错误也要回填”的原则一致。
- **授权**：授权是可选的。基于 HTTP 的传输使用 OAuth 2.1 的一个子集：MCP server 作为资源服务器，只接受**发给自己**的 token。stdio server 一般从环境变量读取凭据。
- **规模问题**：接入的 server 越多，工具定义越多。这些定义既占用上下文，又会让模型更难选对工具。常见做法有：host 只暴露当前任务需要的 server；按需加载工具定义（工具搜索）；给工具名加 server 前缀以避免重名。
- **扩展**：核心协议之外还有可选扩展（如长任务的异步执行、在对话中渲染交互式 UI），需要 client 和 server 双方都声明支持后才会启用。

## 工程实践与权衡

| 情况 | 建议 |
|---|---|
| 工具只在一个应用内部使用，且数量少 | 直接在应用里实现函数调用，没有必要加一层协议 |
| 同一批能力要给多个 Agent 产品、IDE 或团队复用 | 封装成 MCP server，一次实现，到处接入 |
| 想直接使用社区或厂商现成的集成 | 接入其 MCP server，但要先做安全评估（见下文） |
| 本地开发工具、需要访问本机文件 | 使用 stdio，让 server 以最小权限运行 |
| 多租户、需要集中鉴权和审计 | 使用 Streamable HTTP + OAuth，在 server 端做访问控制和限流 |

**编写 server 的要点**：工具按**任务**设计，不要把 REST API 一对一照搬过来；描述要写清楚“何时使用”和参数含义；返回结果要精简，可以分页或只返回摘要；错误信息要让模型能据此采取行动；工具列表保持确定的顺序，便于 host 缓存和命中提示缓存。

**安全是 MCP 落地的头号问题**（详见 `agent.safety`）：

- 接入一个 server，等于**运行一段第三方代码**。本地 server 的启动命令必须完整展示给用户确认，最好在沙箱中以最小权限运行。
- 工具的描述和注解（annotations）都由 server 提供，**不可信**。恶意描述可能夹带指令，即所谓的“工具投毒”。
- 工具返回的内容同样可能携带提示注入。如果一个 server 的输出诱导模型调用另一个 server 把数据发出去，就会造成跨 server 的数据外泄。
- 不得做 **token 透传（token passthrough）**：server 收到的 token 必须是签发给它自己的，不能把 client 的 token 原样转发给下游 API。
- 本地 HTTP server 要校验 `Origin` 并只绑定 127.0.0.1，以防 DNS 重绑定攻击。
- 协议本身无法强制落实这些安全原则。用户同意、权限和审计都要由 host 来实现。

## 常见误区

- **“MCP 取代了 function calling”**：两者处在不同层次。模型仍然通过函数调用发出请求，MCP 规定的是 host 怎样发现并调用外部 server。
- **“MCP 是模型的能力”**：MCP 是应用层协议，与用哪个模型无关。
- **“MCP server 就是一组工具”**：除了 tools，还有 resources 和 prompts，它们的控制方不同，用途也不同。
- **“接上官方市场里的 server 就安全了”**：server 能执行任意代码，它的描述和输出都不可信。安全边界在 host。
- **“server 能看到整段对话”**：按照设计原则，server 只拿到完成请求所需的信息，完整的对话历史留在 host 中，各个 server 之间也相互隔离。
- **“所有集成都应该做成 MCP”**：只在单一应用内使用的少量工具，直接写函数调用更简单。

## 面试视角

- 高频问法：“MCP 是什么？和 function calling 有什么区别？”（→ `q.agent.0050`）
- 场景题：“内部 API 是直接写成工具，还是包装成 MCP server？传输方式怎么选？”（→ `q.agent.0051`）
- 安全题：“允许用户接入第三方 MCP server，有哪些风险？怎样防护？”（→ `q.agent.0052`）
- 回答框架：**解决什么问题（M×N）→ 三个角色 → 三类原语及其控制方 → 一次调用如何嵌入 Agent 循环（模型无感知）→ 传输方式 → 安全与规模问题 → 什么时候不需要 MCP**

## 动手

实验 `ex.agent.mini-tool-server`（`exercises/agent/mini-tool-server/`，约 60 分钟，只用标准库）：实现一个 MCP 风格的极简 JSON-RPC 工具服务器，包括工具发现、参数校验，以及工具级错误与协议级错误的区分。它是教学用的简化子集，不符合完整规范。

延伸练习（建议：用官方 SDK 写一个只读的 stdio server，暴露一个 tool 和一个 resource，然后用 MCP Inspector 查看 `tools/list` 和 `tools/call` 的实际消息）

## 参考来源

- [MCP 规范（latest）](https://modelcontextprotocol.io/specification/latest) — `src.mcp-spec`（角色、原语、能力协商、安全原则；版本变更见同站的 Key Changes 页面）
- [MCP 规范：Architecture](https://modelcontextprotocol.io/specification/2026-07-28/architecture) — `src.mcp-spec`（host、client、server 的职责与设计原则）
- [MCP Security Best Practices](https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices) — `src.mcp-spec`（混淆代理、token 透传、SSRF、本地 server 风险）
- [AI Agents for Beginners：11-agentic-protocols](https://github.com/microsoft/ai-agents-for-beginners/tree/main/11-agentic-protocols) — `src.ms-ai-agents-for-beginners`（MCP 等 Agent 协议入门）
- [How Claude Code Works](https://code.claude.com/docs/en/how-claude-code-works) — `src.claude-code-docs`（一个 host 的例子：MCP 工具定义按需加载）
