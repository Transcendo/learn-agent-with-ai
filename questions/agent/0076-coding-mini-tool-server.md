---
id: q.agent.0076
title: 实战编码：实现 MCP 风格 JSON-RPC 2.0 工具服务器（发现、校验与两层错误）
topics: [agent.mcp, agent.tool-use]
type: coding
difficulty: 3
roles: [role.agent-engineer, role.llm-app-engineer]
exercise: ex.agent.mini-tool-server
interview_weight: medium
time_min: 20
sources:
  - id: src.mcp-spec
  - id: src.anthropic-writing-tools
status: reviewed
updated: 2026-12-18
---

## 题目

在动手实验 `ex.agent.mini-tool-server` 中，请用纯 Python 标准库实现一个 MCP 风格的极简 JSON-RPC 2.0 工具服务器（支持 `tools/list`、`tools/call` 以及无 `id` 的通知消息），重点解决：

1. **工具注册与发现**：向客户端返回带完整 JSON Schema（`inputSchema`）的工具列表；
2. **参数校验**：在执行具体工具前校验必填字段与基础类型（注意区分 Python 中 `bool` 是 `int` 子类的经典坑）；
3. **协议级错误 vs 工具级错误分离**：准确区分 JSON-RPC 协议错误（如未知方法 `-32601`、非法请求 `-32600`、参数格式错误 `-32602`）与**工具执行级业务错误**（返回正常 JSON-RPC `result` 包裹 `isError: true` 和可读错误文本，让 Host 喂回给模型自纠）。

完成代码后运行 `tests/` 全部测试，并说明为什么 MCP 要刻意区分这两层错误。

## 考察意图

考察候选人是否真正理解 MCP 底层 JSON-RPC 2.0 通信契约与错误语义，而不是停留在“MCP 就是 AI 的 USB 接口”这类表层类比。

## 参考答案要点

1. **JSON-RPC 2.0 消息分发**：
   - 校验 `jsonrpc == "2.0"` 与合法 `method`；
   - **通知（Notification，不含 `id`）**处理完不返回响应（返回 `None`），不能错发带 `id: null` 的响应；
   - `tools/list` 返回按名称稳定排序的工具描述与 `inputSchema`；`tools/call` 执行校验与分发。
2. **严格参数校验**：
   - `tools/call` 校验 `name` 存在、`arguments` 为 dict、所有 `required` 字段存在且类型符合 Schema（显式排除 `isinstance(val, bool)` 混充 `integer/number`）；
   - 缺失必需协议字段或未知工具名按协议规范返回错误（或按实验接口约定区分）。
3. **两层错误的本质区别（核心考察点）**：
   - **协议级错误（JSON-RPC `error: {code, message}`）**：代表客户端/Host 与 Server 的**通信协议层故障**（如 JSON 解析失败 `-32700`、未知方法 `-32601`、畸形协议包 `-32600`），应由 Host/Client 基础设施层处理或告警；
   - **工具级业务错误（JSON-RPC `result: {content: [...], isError: true}`）**：代表协议通信成功，但**工具本身因业务原因失败**（如文件不存在、订单号无效、查询无结果、外部 API 暂时超时）；Host 会将其作为 `tool_result` 回填给 LLM，让模型读取错误信息后自行修正参数或换工具重试。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 正确实现 JSON-RPC 2.0 请求解析、分发（`tools/list` / `tools/call`）与通知不回复语义 | 3 |
| 2 | 实现工具 Schema 参数校验，覆盖必填字段检查、类型检查及 `bool` vs `int` 边界 | 2 |
| 3 | 准确区分协议级错误（`error` 对象与标准错误码）与工具级执行错误（`result.isError=True`），不让工具异常打崩 Server | 3 |
| 4 | 清晰解释两层错误在 Host ↔ LLM 回路中的不同消费路径（基础设施处理 vs 回填模型自纠） | 2 |

## 追问链

1. **追问**：为什么 MCP 规范要把“工具内部执行报错”包装在 JSON-RPC 的成功 `result` 字段里再加一个 `isError: true`，而不是统一扔 JSON-RPC `-32000` 协议错误？
   - **深水区踩分点**：因为两者面向的**错误消费者不同**！JSON-RPC `error` 面向的是传输与协议客户端（说明 RPC 调用本身没走通，客户端可能会断开重连、降级该 Server 或上报系统故障）；而工具执行报错（如“目录 `/foo` 不存在”“日期必须晚于今天”）是面向 **LLM 推理回路的正常观测反馈**，放进 `result` + `isError: true` 让 Host 明确知道连接健康、可直接把错误文本喂回模型上下文，触发模型自我修正。
   - **伪回答警示**：回答“没什么本质区别，只是规范作者习惯写成 `isError: true`”，讲不出客户端基础设施与 LLM 推理回路两类消费者的职责分离。
2. **追问**：如果通过 `stdio` 传输运行你的本地 MCP Server，你在工具函数里随手写了一句 `print("debug: querying db...")` 调试日志，会发生什么灾难？怎么修？
   - **深水区踩分点**：在 MCP `stdio` 传输模式下，**`stdout` 被严格独占用于发送换行分隔的 JSON-RPC 协议帧**！任何非 JSON 的 `print()` 写到 `stdout` 都会瞬间污染协议流，导致 Host 端 JSON 解析失败、连接直接中断崩溃！所有诊断与业务日志必须统一输出到 **`stderr`**（或独立日志文件），严禁向 `stdout` 写入任何非协议字节。
   - **伪回答警示**：不知道 `stdio` 模式下 `stdout` 承载 JSON-RPC 帧，回答“把调试信息用 `#` 注释掉输出到标准输出就行”。
3. **追问**：为什么 `tools/list` 返回的工具列表顺序最好按名称固定排序（deterministic ordering），而不是依赖无序集合或运行时动态插入顺序？
   - **深水区踩分点**：Host 会把 `tools/list` 收集到的工具 Schema 拼进 LLM 请求的头部前缀。如果每次重连或跨进程重启工具顺序飘忽不定，就会**逐字节破坏模型服务端的 Prompt Prefix Cache**，导致多轮会话的输入缓存命中率暴跌、成本与 TTFT 显著恶化；固定字典序同时也能让单元测试和 Manifest Hash 校验保持确定性。
   - **伪回答警示**：只说“排序了方便人类阅读查看”，没想到对下游 LLM Prompt Cache 命中率与 Manifest 哈希一致性的工程影响。

## 常见错误 / 减分项

- 把工具函数抛出的业务异常直接变成 JSON-RPC 协议错误，或者未捕获异常导致 Server 进程退出
- 收到没有 `id` 的 JSON-RPC 通知时依然返回响应体
- Python 类型校验直接用 `isinstance(x, int)` 放行了布尔值 `True/False`
- 在 `stdio` MCP Server 中向 `stdout` 打印普通日志破坏协议流
