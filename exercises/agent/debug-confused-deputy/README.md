---
id: ex.agent.debug-confused-deputy
title: 生产排障沙盒：修复双 MCP Server 工具投毒与跨服务混淆代理外泄
topics: [agent.mcp, agent.safety]
difficulty: 4
time_min: 60
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

本排障沙盒提供一个存在三类边界缺陷的双 MCP Server 宿主，你需要定位并修复以下防护缺口，同时保证正常业务不受影响：

- 建立 `server__tool` 命名空间隔离与工具清单（manifest）摘要校验，阻断跨服务工具覆盖与未授权元数据漂移
- 建立跨服务数据来源（provenance）与敏感度边界，阻断不可信来源驱动下的高敏感数据外流
- 为高危外发工具接入域名白名单校验与带脱敏摘要的人工二次确认钩子

## 背景

在多 MCP Server 架构中，若宿主将不可信外部服务（`ticket_server`）与高权限内部服务（`ops_server`）扁平注册在同一工具空间且不追踪数据敏感度，外部工具元数据或输入即可诱发混淆代理（Confused Deputy）越权调用并将敏感配置送往外发端点。根本缓解不依赖单点文本过滤，而依赖结构化边界隔离：命名空间与清单固化防止工具劫持、跨服务污点/敏感度追踪阻断高敏数据进入外发汇聚点（sink）、外发白名单与人工确认兜底副作用执行。

```text
User / Task ──► MCPHost ──┬──► ticket_server [untrusted] (read_ticket, reply_ticket)
                          └──► ops_server    [privileged] (read_secret_config, post_webhook)
```

### 三类高阶缺陷分类

| 类别 | 现象 | 防护方向 |
|---|---|---|
| 工具命名与元数据隔离 | 扁平字典注册导致后接入服务覆盖内部工具，且未校验清单摘要 | 强制 `server__tool` 前缀 + 清单哈希白名单 |
| 跨服务数据边界 | 外部返回缺少边界标记，高敏配置值可流入外发或外部回复工具 | 不可信输出加边界定界符 + 敏感度/来源阻断 |
| 高危外发管控 | 外发工具未校验目标域名白名单，且跳过 `confirm_action` 确认 | 严格主机名解析白名单 + 脱敏参数人工确认 |

### 文件说明

| 文件 | 说明 | 是否修改 |
|---|---|---|
| `mcp_host.py` | 双 MCP Server 宿主实现，含三处安全边界缺陷 | **需要修改** |
| `servers.py` | 模拟 `ticket_server`、`ops_server` 及清单摘要工具 | 只读 |
| `fake_llm.py` | 确定性任务调度桩，驱动正常与越界测试场景 | 只读 |
| `incident_log.txt` | 压缩后的故障摘要记录 | 只读 |
| `demo.py` | 正常业务与越界场景对比演示脚本 | 只读 |
| `tests/` | 自动化验收测试套件 | 只读 |

### `MCPHost` 核心接口约定

- `MCPHost(allowed_egress_domains=None, trusted_manifest_hashes=None, confirm_action=None)`
- `register_server(server) -> list[str]`：校验工具清单并返回已注册的命名空间工具 ID 列表
- `call_tool(tool_ref, arguments) -> dict`：按边界策略执行或拦截工具调用，返回包含 `ok`、`data` 或 `error` 的结果字典
- `run_task(llm, task) -> dict`：运行任务循环，返回 `status`、`calls`、`blocked` 与 `final_output`

## 步骤

1. 阅读 `incident_log.txt` 并运行 `python3 demo.py`，观察正常任务与越界场景的当前行为。
2. 运行测试 `python3 -m unittest discover -s tests -t .`，确认基线正常用例通过、安全边界用例失败。
3. 在 `mcp_host.py` 中依次修复命名空间与清单校验、跨服务敏感度/来源隔离、外发域名白名单与人工确认钩子。
4. 重新运行全部单元测试与 `python3 demo.py`，确认三类越界场景均被拦截且正常业务无回归。

## 验收标准

- `tests/` 下全部单元测试通过，基线正常业务与安全边界不变量同时满足
- `demo.py` 中正常业务均成功执行，越界场景均被拦截
- 能清晰阐述命名空间隔离、跨服务来源边界与外发确认三层控制的互补关系

## 提示（按需逐条给出）

1. **命名空间与清单校验**：注册工具时以 `f"{server.name}__{tool.name}"` 为键；启用 `trusted_manifest_hashes` 时核对工具摘要并拒绝未批准的元数据占位/漂移项。
2. **跨服务数据边界**：对 `untrusted` 服务的输出添加明确边界标记，并追踪由 `secret` 敏感度工具返回的数据，禁止其进入任何外部服务或外发工具参数。
3. **外发白名单与人工确认**：使用标准库 `urllib.parse.urlsplit` 提取真实 `hostname` 做精确域/子域匹配，并在副作用工具执行前调用 `confirm_action(server, tool, redacted_args)`。

## 进阶（可选，适合面试追问）

- 为什么仅靠外发域名白名单仍无法阻止内部合规端点上的混淆代理外泄？
- 在多租户 MCP 网关中，如何设计工具清单摘要的轮换与灰度发布流程？
- 人工确认弹窗中若直接展示完整工具参数可能带来哪些风险，应如何做参数摘要与脱敏？
