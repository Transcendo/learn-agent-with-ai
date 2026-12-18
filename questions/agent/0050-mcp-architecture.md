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
status: reviewed
updated: 2026-12-18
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

1. **追问**：MCP 的 `resources` 和只读 `tools` 都能用来“给模型读数据”，那你在设计 MCP Server 时，怎么决定一份数据应该暴露为 `resource` 还是 `tool`？
   - **深水区踩分点**：核心判据是**控制权归属与访问模式**：① **选 `resource`（应用控制，URI 寻址的静态/半静态上下文）**：适合“数据边界明确、由 Host/用户决定何时预加载或 `@` 提及附加”的只读资料，如当前打开的代码文件、数据库表 Schema、系统配置、日志文件；支持 URI 模板与订阅更新通知，Host 可直接做权限展示与缓存，**不消耗模型额外一次工具调用往返**；② **选只读 `tool`（模型控制，带参数的计算/动态查询）**：适合需要模型在推理中途根据中间结果**自主决定何时查、传什么动态过滤或聚合参数**的场景，如全文检索、带复杂条件的 SQL/工单查询、需要上游动态计算的接口。
   - **伪回答警示**：回答“读数据全用 resource，写数据全用 tool”（完全错过了“谁控制加载时机”与“是否需要模型动态构造查询参数”的本质区别——例如全文搜索虽是只读操作，但因需模型自主决定检索词和时机，显然应设计为 tool 而非 resource）。
2. **追问**：一个 Host 同时接入了 10 个不同的 MCP Server，加起来暴露了上百个工具，结果不仅不同 Server 的工具重名冲突，上下文还暴涨、模型频繁选错。你在 Host 层怎么系统治理？
   - **深水区踩分点**：从**命名隔离、按需加载、缓存稳定与安全防投毒**四方面治理：① **命名空间隔离**：Host 汇总 `tools/list` 时强制加上 Server 前缀（如 `jira__search_issues`、`github__search_issues`），路由回对应 1:1 Client 时再剥离前缀，彻底消除重名冲突；② **作用域裁剪与延迟加载（Deferred Loading / Tool Search）**：按当前任务/项目只启用相关 Server，或只暴露核心工具 + 工具搜索元工具按需加载完整 Schema；③ **确定性排序保缓存**：固定 `tools/list` 拼接顺序，防止每次请求顺序漂移击穿 Prompt Cache；④ **防范跨 Server 工具投毒**：第三方 Server 的 tool description 和注解均不可信，需做长度限制、审计或人工确认，并约束高危写工具的跨 Server 串联。
   - **伪回答警示**：只答“让每个 Server 自己把工具描述写短一点”或“让用户每次手动一个个勾选工具”（前者治标不治本且无法控制第三方 Server；后者在多 Server 场景下极度破坏体验，也漏掉了命名空间冲突与前缀缓存稳定性）。
3. **追问**：MCP 规范里的两种标准传输层——`stdio` 和 `Streamable HTTP`——分别适合什么部署场景？工程实现时各自最容易踩什么隐蔽的坑？
   - **深水区踩分点**：① **`stdio`（本地子进程通信）**：适合单机 IDE/桌面端接入本地文件、Git 或本机命令行工具；依赖操作系统进程边界隔离、无网络暴露面、凭据走环境变量。**高频坑**：协议消息按行通过 `stdout` 传输，如果 Server 代码里不小心把普通 `print()` 或第三方库日志打到了 `stdout` 而非 `stderr`，会直接破坏 JSON-RPC 帧解析导致连接崩溃；② **`Streamable HTTP`（远程单端点 + 按需 SSE 流式）**：适合多租户远程服务、云端集中鉴权（OAuth 2.1）、审计与水平扩展（取代了早期运维不友好的双端点 HTTP+SSE）。**高频坑**：远程 Server **严禁 token 透传（Token Passthrough）**（只接受签发给自己的受众 token）；本地运行的 HTTP Server 必须只绑定 `127.0.0.1` 并严格校验 `Origin` 头，防范恶意网页通过 **DNS 重绑定（DNS Rebinding）**攻击本地 MCP 服务。
   - **伪回答警示**：只停留在“stdio 是本地的，HTTP 是远程的”字面复述，讲不出 `stdout` 日志污染协议帧、Streamable HTTP 取代双端点 SSE 的原因，以及本地 HTTP 的 `Origin`/DNS 重绑定与 OAuth 受众校验等真实安全坑。
4. **追问**：在 MCP Server 执行某个工具失败时（比如“查无此订单”或“日期参数超范围”），规范要求你返回 JSON-RPC 协议级的 `error` 对象，还是正常的 `result` 加上 `isError: true`？为什么必须严格区分这两者？
   - **深水区踩分点**：**业务/工具执行失败必须返回正常 JSON-RPC `result` 并标记 `isError: true`，而协议/系统级异常才走 JSON-RPC `error`**。底层原因在于**处理归属方不同**：① **JSON-RPC `error`**（如方法不存在、无效 JSON-RPC 请求、协议版本不兼容、鉴权失败）是给 **Host/Client 协议栈**处理的系统异常，Host 通常会中断调用、记录基础设施故障或触发重连，往往不会原样送回给模型；② **`result` + `isError: true`**（如参数语义非法、目标记录不存在、下游 API 限流）携带的是**面向 LLM 的可操作语义反馈**，Host 会把它封装成正常的 `tool_result` 回填进 Agent 循环上下文，让模型据此修正参数、换工具或向用户解释，形成自我纠错闭环。
   - **伪回答警示**：认为“反正都是报错，直接 throw 抛个 JSON-RPC error 统一处理更省代码”（导致模型看不到具体的业务失败原因，要么整个 Agent 任务崩溃退出，要么模型误以为调用没发出去而陷入死循环）。

## 常见错误 / 减分项

- 认为 MCP 取代了函数调用，或认为模型直接连接 MCP server
- 只知道 tools，不知道 resources 和 prompts，也说不出控制方的区别
- 混淆 host 和 client，或认为一个 client 可以连接多个 server
- 认为 server 能看到完整的对话历史
- 认为“支持 MCP”就意味着安全，忽略工具描述和工具结果都不可信
