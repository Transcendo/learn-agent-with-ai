---
id: q.agent.0072
title: 实战编码：实现 Coding Agent Harness（精确编辑、权限钩子与历史压缩）
topics: [agent.harness, prompt.context-engineering]
type: coding
difficulty: 3
roles: [role.agent-engineer]
exercise: ex.agent.mini-harness
interview_weight: high
time_min: 20
sources:
  - id: src.claude-code-docs
  - id: src.anthropic-long-running-harness
  - id: src.paper-swe-agent
status: reviewed
updated: 2026-12-18
---

## 题目

在实验沙盒 `ex.agent.mini-harness` 中（或白板手写核心函数），请用纯 Python 标准库为一个 Coding Agent 实现 Harness 的三个核心模块：

1. **安全文件编辑工具 `edit_file_exact(root, rel_path, old_str, new_str)`**：防路径穿越（`..` 与 symlink 逃逸），拒绝空匹配、0 匹配和**多处模糊匹配（>1 处）**，精确替换后返回紧凑统一 diff；
2. **权限策略评估器 `PermissionPolicy.evaluate(tool_name, args)`**：实现严格优先级 `deny > ask > allow`（默认拒绝未知工具），并在循环中把 `deny` 作为可操作错误回填给模型而非直接崩溃；
3. **不破坏工具调用配对的历史压缩 `compact_history(messages, max_tokens, keep_recent)`**：超阈值时保留 `system` 与原始 `user` 任务目标，压缩中间历史为结构化摘要，且**绝不把 `assistant(tool_calls)` 和它对应的 `tool` 结果拆散**。

完成代码并跑通 `tests/test_harness.py` 后，解释你处理路径边界、模糊编辑与消息配对的边界细节。

## 考察意图

考察候选人是否真正写过 Coding Agent 的外围 Harness 而非停留在概念口嗨：能否写对 ACI（Agent-Computer Interface）工具的防呆约束、确定性权限钩子优先级，以及长程压缩中最容易引发 API 400 报错的 `tool_call / tool_result` 配对完整性。

## 参考答案要点

1. **路径隔离与精确字符串编辑**：
   - 使用 `Path(root).resolve()` 与 `(root_resolved / rel_path).resolve()`，并用 `Path.is_relative_to`（兼容 3.9 可用 `os.path.commonpath` 或 `relative_to`）校验目标路径严格位于 `root` 内，防止 `../.env` 或同名兄弟前缀目录（如 `/tmp/ws` 与 `/tmp/ws-secret`）字符串前缀绕过；
   - `old_str == ""`、`count == 0`、`count > 1` 均拒绝并给出可操作错误（如“匹配到 3 处，请提供更多上下文行”），拒绝静默只替换第一处。
2. **权限策略优先级与无头模式兜底**：
   - 按 `deny` → `ask` → `allow` 严格顺序判定（与规则配置先后无关），未命中任何规则默认 `deny`；
   - `ask` 在有 `confirm_fn` 时弹窗/回调确认，在无头模式（`confirm_fn is None`）下 fail-closed 拒绝；所有拒绝转化为 `DENIED: ...` 工具结果回填给模型，允许模型改走合法方案。
3. **消息配对安全压缩**：
   - 识别头部的 `system` 消息与首条 `user` 任务目标固定锚定；
   - 切分保留尾部最近 `keep_recent` 条消息时，若切分点恰好落在 `role == "tool"` 上，必须向前（或向后）调整切分边界，保证任何被保留的 `tool` 消息前面都有对应的 `assistant(tool_calls)`，且 `assistant(tool_calls)` 后面对应的所有 `tool` 消息完整保留；
   - 压缩摘要结构化包含：任务目标、已完成修改/证据、未完成事项，避免多轮压缩后目标漂移。
4. **验证闭环**：跑通 `ex.agent.mini-harness` 全部 20 个单元测试（路径逃逸、策略优先级、压缩边界、端到端循环与输出截断）。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | `edit_file_exact` 正确实现路径穿越/兄弟前缀防护，并拒绝空串、0 匹配和 >1 处模糊匹配 | 3 |
| 2 | `PermissionPolicy` 严格实现 `deny > ask > allow` 与默认拒绝，无头模式 fail-closed，且拒绝以工具结果回填模型不崩溃 | 2 |
| 3 | `compact_history` 锚定 system 与原始任务目标，并正确保持 `assistant(tool_calls)` 与 `tool` 结果成对不拆散 | 3 |
| 4 | 循环集成输出截断、步数上限与错误回填，逻辑完整无明显边界 Bug（沙盒模式通过测试） | 2 |

## 追问链

1. **追问**：为什么在 `edit_file_exact` 里检查路径穿越时，不能直接用 `str(target.resolve()).startswith(str(root.resolve()))`？怎么写才安全？
   - **深水区踩分点**：存在**兄弟目录前缀绕过漏洞**！如果 `root` 是 `/tmp/work`，攻击路径解析成 `/tmp/work_secrets/.env`，`startswith("/tmp/work")` 会错误返回 `True`。正确做法是加路径分隔符后比对，或者直接用 `target.resolve().relative_to(root.resolve())`（捕获 `ValueError`）/`os.path.commonpath([root_res, target_res]) == str(root_res)`；同时对新建文件路径需沿父目录解析防符号链接逃逸。
   - **伪回答警示**：回答“过滤掉路径里的 `..` 字符串就行了”（会被 URL 编码、symlink 或绝对路径轻松绕过），或者没看出 `startswith` 的兄弟前缀漏洞。
2. **追问**：为什么 `compact_history` 如果一刀切 `messages[-keep_recent:]`，调用 OpenAI 或 Anthropic API 时经常直接报 HTTP 400 错误？
   - **深水区踩分点**：主流 Tool Calling API 严格校验协议不变量——每一条 `role="tool"`（或 `tool_result`）必须紧跟在声明了对应 `tool_call_id` 的 `assistant(tool_calls)` 之后，且该 `assistant` 声明的所有 `tool_call_id` 都必须有对应结果。机械切片一旦把 `assistant` 裁掉只留了孤立的 `tool` 消息（或把并行 3 个工具调用裁剩 1 个），API 服务端立即拒收报 400！正确做法是把“一次 assistant 工具调用 + 其全部 tool 响应”视为**不可分割的原子事件块（Turn Group）**再按组裁剪。
   - **伪回答警示**：回答“报 400 是因为切完之后 Token 还是太长”或“只留最后几条 `user`/`assistant` 文本把 `tool` 消息全删掉”（直接抹掉了最近一轮的工具结果证据）。
3. **追问**：如果任务连续跑了 100 步，触发了 4 次自动摘要压缩（摘要再套摘要），你会遇到什么退化？怎么改？
   - **深水区踩分点**：连续“摘要套摘要”会出现**信息电话游戏失真**（细节、文件路径、关键报错堆栈逐轮丢失，甚至把早期未确认假设当成既定事实）。工程解法：① **滚动增量更新固定结构状态**而非对旧摘要再自由总结；② **状态外置化**：把任务清单、验证结果和改动记录落盘到外部结构化文件（如 `progress.json` / git diff），每次压缩后重新从真实文件系统读权威状态，而不是指望压缩摘要记住一切。
   - **伪回答警示**：只说“换上下文窗口更大的模型避免压缩”或“把 `keep_recent` 调大一点”，没有给出状态外置化的架构解法。

## 常见错误 / 减分项

- `edit_file_exact` 遇到多处匹配时默认用 `str.replace(old, new, 1)` 静默修改第一处，导致改错函数
- 用简单字符串 `startswith` 或 `".." in path` 做路径安全校验
- 权限规则按列表顺序先命中先返回，导致后面的 `deny` 被前面的 `allow` 覆盖
- 历史压缩按条数机械切片，产生孤立 `tool` 消息或把 `system` / 原始任务目标裁丢
