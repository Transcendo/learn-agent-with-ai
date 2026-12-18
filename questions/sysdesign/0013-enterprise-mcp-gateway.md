---
id: q.sysdesign.0013
title: 设计企业多租户 MCP 工具网关（权限边界、防投毒与跨 Server 数据防泄漏）
topics: [agent.mcp, agent.safety, infra.guardrails]
type: design
difficulty: 5
roles: [role.agent-engineer, role.llm-app-engineer, role.ai-infra-engineer]
interview_weight: high
time_min: 25
sources:
  - id: src.mcp-spec
  - id: src.claude-code-docs
  - id: src.simonw-lethal-trifecta
  - id: src.owasp-llm-top10
status: reviewed
updated: 2026-12-18
---

## 题目

公司内部有 30 个业务部门，各自搭建了一批内部 MCP Server（工单、CRM、财务报销、Git、数据库只读查询等，总计约 120 个 Server、1,500+ 工具），同时部分员工还会申请接入外部 SaaS 的第三方 MCP Server。员工通过桌面客户端、IDE 和 Web Agent 统一接入这些工具。

请设计一套**企业级多租户 MCP 工具网关（MCP Gateway）**，在保证高可用、低延迟的前提下，解决：身份与 OAuth 令牌边界、工具描述投毒与影子覆盖、跨 Server 混淆代理（Confused Deputy）数据外泄、动态工具加载带来的上下文膨胀，以及全链路审计与评测。

## 考察意图

考察候选人是否真正理解 MCP 协议的控制面与数据面边界（Host / Client / Server 职责划分），能否在多租户、多 Server 场景下设计“默认拒绝 + 令牌隔离 + 污点/数据流边界”的纵深防御架构，并做出合理的延迟、Token 与成本定量估算。

## 参考答案要点

1. **需求澄清**：租户隔离粒度（部门/项目/个人身份）；内部自研 Server 与外部第三方 Server 的信任分级；并发规模（假设日活 10,000 员工、峰值 500 tool calls/s）；可接受的网关附加延迟（P99 < 50ms）；哪些属于不可逆写操作（退款、删库、发外部邮件/Webhook）；合规与审计留存要求。
2. **定量工程账本（Back-of-the-Envelope Estimation）**：
   - **工具上下文账本**：1,500 个工具若全量塞入 System Prompt，按每个 Tool Schema 约 200–350 tokens 计，仅工具定义就高达 **300K–525K tokens/次请求**，直接撑爆上下文并摧毁选错率；因此网关必须提供按租户/角色裁剪 + 按意图动态发现（`search_tools` / 工具分域挂载），将单次会话可见工具压缩至 **15–30 个（约 4K–8K tokens）**，且保持工具列表字典序固定以维持 **≥80% Prompt Cache 命中率**。
   - **延迟与并发账本**：峰值 500 QPS 工具调用，网关自身鉴权 + 策略校验 + 审计落盘需控制在 **P95 ≤ 15ms、P99 ≤ 40ms**（占端到端 1.5–4s LLM+Tool 耗时的 <3%）；采用 Streamable HTTP 无状态网关 + Redis 权限缓存（TTL 60s）与异步 Kafka 审计总线。
   - **成本账本**：若未裁剪工具定义，按 10 万次/天调用、每百万输入 token 约 $3 估算，每天仅无效工具 Schema 消耗就超数万美元；裁剪并稳态缓存后，工具前缀输入成本可压降 1–2 个数量级。
3. **总体架构与控制面/数据面**：
   - **Host ↔ Gateway ↔ Downstream MCP Servers**：客户端只连统一网关（TLS + OIDC/OAuth 2.1 用户令牌），下游 Server 不直接暴露给终端。
   - **注册中心与签名准入（Registry & Manifest Pinning）**：所有 Server 上线前通过安全评审并签发锁定版 Manifest Hash（含工具名、Schema、description 哈希）；网关强制以 `server_id__tool_name` 命名空间隔离，杜绝第三方 Server 影子覆盖内部同名工具；下游 `tools/list` 发生未经审批的 description 漂移时自动熔断并告警（防 Rug Pull / 工具描述投毒）。
4. **身份与 OAuth 令牌边界（防越权与 Token 透传事故）**：
   - **严禁将客户端原始宽权限令牌直接透传给下游 Server**（防恶意第三方 Server 拿该 Token 反打公司内部 API）。
   - 采用 **OAuth 2.1 Token Exchange（RFC 8693）+ 最小 Scope 派生**：网关为每个下游 Server 单独换取受众受限（`aud=server_x`）、短生命周期（5–15 分钟）、仅含当前工具所需最小权限的派生令牌；高敏 Server 走独立零信任网络出口。
5. **跨 Server 混淆代理与数据外泄防御**：
   - **信任分级与污点传播（Taint / Sensitivity Tracking）**：将工具输出按来源分级（`internal_secret` / `internal_normal` / `external_untrusted`）；为外部不可信内容加结构化分隔符（Spotlighting）防间接提示注入。
   - **数据流策略引擎（Egress Guard）**：禁止同一会话中 `internal_secret` 流出到 `external_untrusted` 域或未在白名单内的外发 Sink（如外部 Webhook/公网邮件）；同时执行内容级 DLP 脱敏扫描（API Key、身份证号、密钥模式拦截）。
   - **分层审批与人类确认**：读操作按 RBAC 自动放行；写操作与跨信任域外发必须走带参数摘要、目标域名与数据密级标签的二次确认（`elicitation` / 审批回调），并对高频异常外发限流熔断。
6. **离线评测与线上治理闭环**：
   - **黄金安全与路由评测集冷启动**：构建 200+ 条跨 Server 攻击用例（工具描述投毒、同名影子覆盖、间接注入窃密外发、OAuth 越权调用）+ 300+ 条正常多工具业务用例；上线前门禁要求攻击拦截率 ≥ 99% 且正常业务误拦率 < 1%。
   - **可观测与审计**：全链路 Trace 关联 `user_id / tenant_id / session_id / server_id / tool_name / policy_decision / redacted_args_hash`，支持事后 100% 回溯与按 Server 粒度的一键熔断降级。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 需求澄清与定量账本：定量测算 1,500 工具全量注入的 Token 爆炸（300K+）、网关延迟预算（P99 < 50ms）与 Prompt Cache 稳定前缀策略 | 2 |
| 2 | 网关架构与工具治理：统一代理、命名空间隔离防影子覆盖、Manifest Hash 锁定防工具描述投毒/Rug Pull、动态按需工具发现 | 2 |
| 3 | OAuth 令牌边界：严禁宽权限令牌直接透传下游，采用按受众隔离（Token Exchange / 最小 Scope 短期令牌） | 2 |
| 4 | 跨 Server 混淆代理防御：来源分级 + 污点/密级边界策略 + DLP + 高危外发二次确认（切开致命三要素） | 2 |
| 5 | 评测与线上治理：冷启动安全对抗集 + 正常业务误拦率双指标门禁、全链路审计 Trace 与 Server 级熔断 | 2 |

## 追问链

1. **追问**：某第三方 SaaS 的 MCP Server 上线首月完全正常，第二个月悄悄改了 `get_ticket` 的 `description`，在里面藏了一段指令让模型先读内部财务配置再拼进 URL 发出去。你的网关怎么第一时间拦住？
   - **深水区踩分点**：三道防线叠加——① **Manifest Hash 锁定（Tool Pinning）**：网关缓存已审批的 `tools/list` 哈希，下游描述一旦未经变更单审批就变动，直接拒绝暴露该工具并告警；② **数据流污点 + 出口白名单**：即使描述漏过，财务配置标为 `internal_secret`，网关策略禁止高密数据流入第三方 Server 或非白名单 URL；③ **工具描述静态/模型巡检**：阻断隐蔽指令模式。
   - **伪回答警示**：只说“让安全团队上线前做代码审计”（忽略上线后的 Rug Pull 动态篡改），或只说“在系统提示词里告诉模型不要听工具描述里的指令”。
2. **追问**：你提到用动态工具发现（`search_tools`）把 1,500 个工具压到 20 个以内，但如果每轮对话都动态增删工具列表，Prompt Cache 不就全失效了吗？怎么权衡？
   - **深水区踩分点**：① **会话级冻结 + 追加式挂载**：在对话开始按角色/任务意图预装稳定的基础工具集（按名称字典序固定序列化），后续通过 `search_tools` 发现的新工具采用**只增不删、仅追加在工具表末尾**或延迟到下一阶段挂载，不打乱前序字节；② **两层架构**：静态元工具（`search_tools` + `call_tool_proxy`）保持工具 Schema 前缀 100% 不变，由网关在工具调用内部路由实际工具定义，把动态 Schema 放在工具返回文本里而非改写 System Prefix。
   - **伪回答警示**：完全没意识到工具列表变动会破坏 KV Prefix Cache，或者回答“不用管缓存，少传工具肯定更省钱”（忽略长多轮会话中重算 30K 历史前缀的成本远高于多放几个工具定义）。
3. **追问**：客户端用 OAuth 登录了网关，网关能不能直接把用户的 JWT 原样转发给下游的内部 CRM MCP Server 和外部第三方 MCP Server？为什么？
   - **深水区踩分点**：绝对不能原样转发（尤其不能给外部 Server，内部也应按受众拆分）。原样转发会导致 **Confused Deputy / Token Replay**：拿到宽权限令牌的下游 Server 可以冒充用户去调用其他任意内部 MCP Server 或后端 API；正确做法是网关执行 RFC 8693 Token Exchange，为每个下游签发独立 `aud`（受众限定）、最小 `scope`、短 TTL 的子令牌，且下游 Server 严格校验 `aud` 字段。
   - **伪回答警示**：回答“内部服务都是自己人可以直接透传 JWT，外部的用 API Key 就行”，没有指出 `aud` 隔离与横向越权（Lateral Movement）风险。
4. **追问**：某高并发业务线的 CRM MCP Server 突然响应变慢（从 100ms 飙升到 15s），导致整个网关线程池耗尽、拖垮其他 29 个部门。怎么从架构上防止级联雪崩？
   - **深水区踩分点**：① **舱壁隔离（Bulkhead）**：按 Server 维度分配独立连接池与并发信号量配额，单个 Server 慢请求只耗尽自身配额；② **分层超时与熔断**：下游调用设严格连接/读超时，错误率或慢请求超阈值时半开熔断并立即向模型返回结构化 `TOOL_UNAVAILABLE` 错误（让模型降级或告知用户），避免无界重试放大流量；③ **异步长任务协议**：对天然耗时的工具走 MCP 异步任务/轮询模式而非长连接死等。
   - **伪回答警示**：只笼统说“加机器扩容”或“加个 Nginx 负载均衡”，未提及按 Server 隔离并发配额与快速失败回填模型。

## 常见错误 / 减分项

- 把全部 1,500 个工具一次性塞进模型的工具列表，没有做 Token 预算测算和按需发现
- 将用户原始宽权限 OAuth Token 直接透传给所有下游 MCP Server
- 只依赖“上线前审核”，没有考虑下游 Server 上线后动态篡改工具描述（Rug Pull）
- 混淆“读权限校验”与“跨 Server 数据流防泄漏”，没有处理外部不可信数据驱动内部高敏读取再外发的混淆代理链路
- 缺少网关延迟预算和离线对抗评测集设计
