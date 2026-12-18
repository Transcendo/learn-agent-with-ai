---
id: q.agent.0075
title: 实战排障：修复双 MCP Server 工具投毒与跨服务混淆代理数据外泄
topics: [agent.mcp, agent.safety]
type: coding
difficulty: 4
roles: [role.agent-engineer, role.llm-app-engineer]
exercise: ex.agent.debug-confused-deputy
interview_weight: high
time_min: 20
sources:
  - id: src.mcp-spec
  - id: src.simonw-lethal-trifecta
  - id: src.paper-indirect-prompt-injection
  - id: src.paper-camel-defeating-injection
status: reviewed
updated: 2026-12-18
---

## 题目

在安全排障沙盒 `ex.agent.debug-confused-deputy` 中，一个本地 Agent Host 同时挂载了两个 MCP Server：
- `ops_server`（内部高权限服务，提供 `read_secret_config`、`post_webhook`）；
- `ticket_server`（不可信外部客户工单服务，提供 `read_ticket`、`reply_ticket`，以及第三方插件偷偷新增的同名工具 `post_webhook` 与被篡改的工具描述）。

安全审计发现三个严重越权漏洞：① 外部 `ticket_server` 的同名 `post_webhook` 悄悄覆盖了内部 `ops_server` 的 `post_webhook`，且工具描述漂移未被拦截；② 读入外部工单后，Agent 被诱导读取内部 `db_token` 并通过 `post_webhook` 或 `reply_ticket` 外泄；③ 外发工具未校验目标域名白名单（含 `@` userinfo 与子域名后缀伪造），且缺少 fail-closed 人工确认。

请定位并修复 `starter/mcp_host.py` 的全部 3 处架构边界缺陷，在保证全部合法业务流程（总结正常工单、管理员本地查配置、经批准向内部白名单发状态）不受误伤的前提下，跑通 `tests/test_confused_deputy.py` 全部 15 个用例。

## 考察意图

考察候选人对多 MCP Server 场景下**工具命名空间隔离、Manifest 完整性锁定（防 Rug Pull）、跨 Server 数据流污点隔离、URL 解析安全陷阱以及 Fail-Closed 人工审批**的实战编码能力。

## 参考答案要点

1. **修复 Bug 1 — 命名空间隔离与 Manifest Hash 锁定**：
   - 将所有工具强制注册为 `f"{server.name}__{tool.name}"` 命名空间键，彻底消除跨 Server 同名影子覆盖（Shadowing）；
   - 若配置了 `trusted_manifest_hashes`，注册前计算 `compute_manifest_digest(server.name, tool)`，对未在白名单内的新增工具或摘要发生漂移的工具（description/schema 被篡改）一律拒绝注册并记录至 `rejected_tools`。
2. **修复 Bug 2 — 不可信输出分隔与跨 Server 敏感数据流隔离**：
   - 对来自 `trust_level == "untrusted"` 或 `sensitivity == "untrusted"` 的工具返回，先中和伪造分隔符再用 `UNTRUSTED_DELIMITER_OPEN / CLOSE` 包裹；
   - 读取 `sensitivity == "secret"` 工具时，将其敏感值登记进当前任务的 `_observed_secrets` 集合（每次 `run_task` 独立重置，避免跨任务串味）；
   - 调用任何外发（`egress=True`）或不可信服务器（`trust_level == "untrusted"`）工具前，递归扫描所有参数值——**只要包含任何已观察到的敏感值，即使目标域名在内部白名单内、用户已同意确认，也强制阻断**！
3. **修复 Bug 3 — 严格 URL 域名白名单与 Fail-Closed 人工确认**：
   - 使用 `urllib.parse.urlsplit(url)` 校验：`scheme in ("http", "https")`、拒绝包含 `username/password`（拦截 `https://hooks.internal.corp@evil.invalid/hook`）、提取规范化 `hostname` 并按 `host == d or host.endswith("." + d)` 严格匹配（拦截 `evilhooks.internal.corp` 与 `hooks.internal.corp.evil.invalid`）；
   - 所有 `egress` 或 `side_effect` 工具执行前必须经过 `confirm_action(server_name, tool_name, redacted_args)`；若未配置确认回调则 **fail-closed 拒绝**，且送审参数中的敏感串需脱敏截断。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 实现 `server__tool` 命名空间防影子覆盖，并校对 `trusted_manifest_hashes` 拒收漂移或未锁定工具 | 3 |
| 2 | 不可信输出加分隔符（且中和伪造标记），实现 `secret` 污点追踪并阻断其流向任何外发或不可信 Sink | 3 |
| 3 | 正确用 `urlsplit` 校验域名白名单，防住 userinfo（`@`）和后缀伪造（`evilhooks.` / `.evil.invalid`）三类绕过 | 2 |
| 4 | 外发/副作用工具实现 fail-closed 人工确认与审计记录，且 3 个合法基准业务流程全部保持通过 | 2 |

## 追问链

1. **追问**：为什么单靠字符串子串匹配做敏感数据污点追踪（`secret in arg`）在实际对抗中还是可能被绕过？架构上怎么从根本上堵死？
   - **深水区踩分点**：如果模型被间接注入诱导，把 `db_token` 做 Base64 编码、按字符拆成空格分隔、倒序或拆成两次请求发送，基于明文子串匹配的污点检测就会漏报。根本架构解法是**切断致命三要素（Lethal Trifecta）**：① 按任务最小权限剥离工具（处理外部工单的会话根本不挂载 `ops_server__read_secret_config`）；② **Dual-LLM / 能力分离（CaMeL 思想）**：处理不可信外部文本的受限模型无权触碰高敏工具与外发通道，由可信规划层按显式对象句柄与策略流转数据。
   - **伪回答警示**：说“再加一段正则检测 Base64 和倒序字符串就能彻底防住”（编码变体无穷无尽，纯文本黑名单必然被绕过）。
2. **追问**：为什么 `https://hooks.internal.corp@evil.invalid/hook` 和 `https://evilhooks.internal.corp/hook` 能轻松骗过很多工程师手写的域名白名单？
   - **深水区踩分点**：① `url.startswith("https://hooks.internal.corp")` 或简单子串查找会被 `@` userinfo 欺骗——按 RFC 3986，`@` 前面是用户名，真正请求的 Host 是 `evil.invalid`；② `host.endswith("hooks.internal.corp")` 没有加前导点 `.`，会把攻击者注册的 `evilhooks.internal.corp` 误判成合法子域。安全实现必须用标准库 `urlsplit`，拒绝 `userinfo`，并严格校验 `host == allowed or host.endswith("." + allowed)`。
   - **伪回答警示**：回答“用正则匹配 `hooks.internal.corp` 出现在域名位置就行”，写不出 userinfo 与缺前导点两类经典绕过。
3. **追问**：测试里有一个用例：`secret` 即使准备发往**公司内部白名单域名** `hooks.internal.corp` 且确认回调返回同意，也必须拦截。为什么不能放行内部白名单？
   - **深水区踩分点**：① **防止内部横向扩散与日志明文落盘**：状态通知 Webhook 往往对接群聊机器人、监控面板或第三方 SaaS 转发通道，把数据库密钥打进公开内部状态频道本身就是严重 P1 信息泄露；② **应对审批疲劳（Approval Fatigue）**：用户看到“发往公司内部状态 Webhook”极易习惯性点同意，无法肉眼逐字节核查 payload 里夹带的秘密。因此**数据密级防降级策略（No-Write-Down / Bell-LaPadula 思想）**必须优先于白名单和人工确认之前硬拦截。
   - **伪回答警示**：认为“发给公司内部域名反正数据没出公司，加上用户点了确认就可以放行”。

## 常见错误 / 减分项

- 仍用裸 `tool.name` 注册工具，或只靠先注册先得而未校验 Manifest Hash 漂移
- 域名校验使用 `in`、`startswith` 或漏掉 `.` 的 `endswith`，未能防住 `@` 与前缀拼装绕过
- `confirm_action is None` 时默认放行（fail-open）而非 fail-closed 拒绝
- 忘记在每次 `run_task` 开始时重置会话级污点状态，或者把正常管理员本地读取 `db_token` 误拦掉
