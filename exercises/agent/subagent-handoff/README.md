---
id: ex.agent.subagent-handoff
title: 实现主从 Agent 上下文隔离派发与结构化摘要回传
topics: [agent.multi-agent, prompt.context-engineering]
difficulty: 3
time_min: 60
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

只用 Python 3.9+ 标准库，从零实现一个**主从（Orchestrator-Subagent）上下文隔离派发与结构化摘要回传**框架，并量化对比它与单 Agent 模式的上下文开销。完成后你应该能：

- 实现**最小权限的只读子 Agent 隔离执行**（`run_subagent`）：全新独立消息列表、严格剥离写工具（`write_patch`、`delete_file` 及任意 `read_only=False` 工具），并在步数耗尽时优雅合成 `status="partial"` 有界回传，绝不拖垮主 Agent（见 `agent.multi-agent`）
- 设计并实现**结构化回传契约**（`SubagentReport` / `parse_handoff_report` / `format_handoff_payload`）：严格校验 `{status, summary, findings, open_questions}` Schema、剥离未授权原始文件倾倒字段，并在 `max_chars` 预算内做**保持合法 JSON 的渐进裁剪**（见 `prompt.context-engineering`）
- 实现**主 Agent 编排器**（`run_orchestrator`）：保留写工具与单线程决策，通过 `delegate_research(goal, scope)` 串行或并行（`ThreadPoolExecutor`）派发只读探索子 Agent，并精确统计 `ContextMetrics`
- 用 `compare_single_vs_subagent` 量化单 Agent 与主从 Subagent 模式的**主上下文峰值节省率**、**上下文污染率（`contamination_ratio`）**与**原始噪声隔离率（`noise_shielded_ratio`）**，讲清多智能体的收益与成本权衡

## 背景

在复杂代码库排障或深度调研任务中，单 Agent 循环面临典型的**上下文腐化（context rot）**与**注意力预算浪费**（见 `prompt.context-engineering`）：每一轮 `grep_files` 和 `read_doc` 返回的数千行日志、心跳噪声和干扰文件都会永久留在主对话历史中，后续每轮推理都要重复吞下这些无关 token，既推高成本和延迟，又容易把真正的关键线索淹没在中间位置。

生产级 Coding Agent（如主管-执行者 / Explore Subagent 架构，见 `agent.multi-agent`）的经典折中方案是**读写分离 + 上下文隔离**：
- **主 Agent（Orchestrator）** 保持单线程，手握写工具（如 `write_patch`）负责关键决策与改代码；
- **探索子 Agent（Read-Only Subagent）** 作为一个工具（`delegate_research`）被动态派发，在**全新的一次性上下文窗口**中吸收大量原始检索与日志噪声，只持有只读工具，最后把**受 Schema 与字符预算约束的结构化摘要**回传给主 Agent。

### 架构与隔离边界

```mermaid
flowchart TD
  U["用户排障任务"] --> P["主 Agent (Orchestrator) · 保留 write_patch 与干净上下文"]
  P -->|"delegate_research(goal, scope) #1"| S1["只读子 Agent 1 (全新隔离窗口 · 仅 list/grep/read)"]
  P -->|"delegate_research(goal, scope) #2"| S2["只读子 Agent 2 (全新隔离窗口 · 仅 list/grep/read)"]
  S1 -.->|"吸收 2000+ tok 原始日志噪声"| N1["一次性上下文 (执行完即丢弃)"]
  S2 -.->|"吸收 1200+ tok 源码与干扰文件"| N2["一次性上下文 (执行完即丢弃)"]
  S1 -->|"受控 JSON 摘要 (~110 tok)"| P
  S2 -->|"受控 JSON 摘要 (~120 tok)"| P
  P -->|"write_patch(精准补丁)"| W["FakeWorkspace (checkout-service)"]
```

单 Agent 与主从 Subagent 的上下文内容差异一目了然：

```text
[单 Agent 上下文窗口 — 峰值 ~4,811 tokens，污染率 89.8%]
  user(task) -> grep_files(全局) -> read_doc(checkout.log 噪声) -> read_doc(gateway.log 噪声)
             -> read_doc(invoice_formatter 干扰) -> read_doc(payment_gateway.py)
             -> read_doc(retry_policy.py) -> read_doc(runbook.md) -> write_patch -> final

[主 Agent 上下文窗口 — 峰值 ~489 tokens，污染率 0.0%]
  user(task) -> delegate_research#1 => {"status":"ok","summary":...,"findings":[...]}
             -> delegate_research#2 => {"status":"ok","summary":...,"findings":[...]}
             -> write_patch(payment_gateway.py) -> final
```

### 模拟场景（`fake_workspace.py`）

工作区模拟了一个 `checkout-service` 微服务仓库：订单 `ORD-9042` 出现重复扣款告警。仓库中混杂了大量心跳日志（`NOISE_HEALTHCHECK_HEARTBEAT`）、网关探针（`NOISE_GATEWAY_PROBE`）、功能开关与干扰文件（`invoice_formatter.py`，特意在注释中提及 `charge` / `retry` / `idempotency` 制造误导）。真正的根因藏在 `src/billing/payment_gateway.py` 第 11 行：`IDEMPOTENCY_TTL_SECONDS = 5` 短于 `src/billing/retry_policy.py` 的 8 秒重试退避（`docs/runbook_checkout.md` 要求最低 60s、推荐 300s）。

完成实现后运行 `python3 demo.py`，你将看到如下量级的量化对比：

| 指标 | 单 Agent 模式 | 主从 Subagent |
|---|---|---|
| 主 Agent 峰值上下文 (tokens) | ~4,811 | ~489（**节省 ~89.8%**） |
| 主 Agent 累计输入 (tokens) | ~17,453 | ~920（**节省 ~94.7%**） |
| 子 Agent 隔离吸收原始输出 (tokens) | 0 | ~3,328 |
| 回传主 Agent 的结构化摘要 (tokens) | 0 | ~229 |
| 主上下文污染率（`contamination_ratio`） | ~89.8% | **0.0%** |
| 原始噪声隔离率（`noise_shielded_ratio`） | 0.0% | **~93.1%** |
| 主上下文命中噪声哨兵次数 | 73 | **0** |

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `subagent_handoff.py` | 6 个 TODO：`filter_read_only_tools`、`parse_handoff_report`、`format_handoff_payload`、`run_subagent`、`run_orchestrator`、`compare_single_vs_subagent` | **要** |
| `fake_workspace.py` | `checkout-service` 模拟仓库与带 `read_only` 权限标记的 5 个工具 | 不用，建议通读 |
| `fake_llm.py` | 支持单剧本与主/子分离剧本池（`parent_script` / `subagent_scripts`）的线程安全 `ScriptedLLM` | 不用，建议通读 |
| `demo.py` | 端到端运行单 Agent vs 主从 Subagent 对比并打印量化指标表 | 不用，完成后运行 |
| `tests/` | 19 个自动化验收测试（权限边界、契约校验、隔离与降级、串行/并行派发、反硬编码对比） | 不用 |

### 接口约定

**工具权限模型（`ToolSpec`）**：
`tools` 为 `Dict[str, ToolSpec]`，每个工具显式声明 `read_only: bool`（例如 `grep_files` / `read_doc` / `list_files` 为 `True`，`write_patch` / `delete_file` 为 `False`）。禁止通过硬编码工具名（如 `if name == "write_patch"`）做权限判断，必须基于 `spec.read_only`。

**结构化回传契约（`SubagentReport`）**：
子 Agent 必须返回包含以下 4 个必填键的 JSON 对象（允许外层包裹 ```` ```json ... ``` ```` 代码块），其他未声明的键（如 `raw_dump`）必须被剥离：

```json
{
  "status": "ok | partial | error",
  "summary": "紧凑结论（折叠多行并受 max_summary_chars 限制）",
  "findings": [
    {"file": "src/billing/payment_gateway.py", "line": 11, "evidence": "IDEMPOTENCY_TTL_SECONDS = 5"}
  ],
  "open_questions": ["可选的待确认问题"]
}
```

**你要实现的 6 个函数**（完整规格见 `subagent_handoff.py` 文档字符串）：

1. `filter_read_only_tools(tools) -> Dict[str, ToolSpec]`：返回仅含 `spec.read_only is True` 的新字典，不修改入参。
2. `parse_handoff_report(raw_text, max_summary_chars=600) -> SubagentReport`：解析并严格校验 4 个必填字段与 `findings` 每条的 `{file, line, evidence}`（`line` 为 `>= 1` 的 `int` 且排除 `bool`）；不合法时抛出 `HandoffSchemaError`；折叠多行空白、按预算截断并剥离未授权字段。
3. `format_handoff_payload(report, max_chars=1200) -> str`：只序列化 `report.to_handoff_dict()` 的 4 个字段（绝不泄露 `report.messages`），超预算时按 `open_questions -> 尾部 findings -> summary` 的顺序渐进裁剪，保证返回字符串既满足 `len <= max_chars` 又是**合法 JSON**。
4. `run_subagent(llm, tools, goal, scope="", *, max_steps=5, max_output_chars=1200, max_summary_chars=600, max_tool_result_chars=4000) -> SubagentReport`：
   - 全新隔离消息列表 `[system, user]`，只传只读 `tool_names`，并在执行时二次拦截任何 `read_only=False` 调用（回填 `"ERROR: permission denied ..."` 且绝不执行 `func`）；
   - 步数耗尽未结束时不抛 `StepLimitExceeded`，而是合成有界 `status="partial"` 报告；Schema 校验失败时若还有剩余步数则追加纠错提示重试，否则返回有界 `status="error"` 报告；
   - 累计 `subagent_tokens` 与 `raw_tool_tokens`，并在返回前遵守 `max_output_chars`。
5. `run_orchestrator(parent_llm, tools, task, *, subagent_llm=None, max_steps=8, subagent_max_steps=5, subagent_max_output_chars=1200, max_summary_chars=600, enable_delegation=True, parallel_delegation=False) -> OrchestratorResult`：
   - `enable_delegation=True` 时向主 Agent 注册 `delegate_research(goal, scope="")`，通过 `resolve_subagent_llm` 派生独立子 Agent，将 `format_handoff_payload` 的紧凑结果回填给主 Agent；
   - `parallel_delegation=True` 且同一轮包含多个 `delegate_research` 时，先在主线程按序分配子 Agent LLM，再用 `ThreadPoolExecutor` 并发执行，并严格按原始 `tool_calls` 顺序回填消息和报告；
   - 统计 `ContextMetrics`（`parent_tokens`、`parent_peak_tokens`、`subagent_tokens`、`raw_tool_tokens_absorbed`、`handoff_tokens_returned`、`parent_raw_tool_tokens`、`contamination_ratio`、`noise_shielded_ratio`）；主 Agent 超步数上限时抛出 `StepLimitExceeded`。
6. `compare_single_vs_subagent(workspace_factory, task, single_llm, orchestrator_llm, ...) -> ComparisonResult`：在两个独立工作区实例上分别运行单 Agent（`enable_delegation=False`）与主从模式（`enable_delegation=True`），计算峰值/累计 token 节省率、污染率降幅与噪声隔离率。

## 步骤

1. 通读 `fake_llm.py`、`fake_workspace.py` 与 `subagent_handoff.py` 中已提供的数据结构与辅助函数；先跑一次测试确认 19 个用例均报 `NotImplementedError`。
2. 实现 `filter_read_only_tools`，运行 `python3 -m unittest tests.test_subagent.TestToolBoundary.test_filter_read_only_tools_strips_write_and_custom_mutating_tools` 验证。
3. 实现 `parse_handoff_report` 与 `format_handoff_payload`，运行 `python3 -m unittest tests.test_subagent.TestHandoffContract` 确认 4 个契约测试全过。
4. 实现 `run_subagent`，运行 `TestToolBoundary` 与 `TestSubagentExecution`，重点核对写工具越权拦截、隔离窗口、步数上限 `partial` 降级与 Schema 重试。
5. 实现 `run_orchestrator` 与 `compare_single_vs_subagent`，运行全部测试：`python3 -m unittest discover -s tests -t .`。
6. 全部通过后运行 `python3 demo.py`，结合打印出的量化对比表，思考为什么主上下文峰值下降了近 90%，以及什么场景下全系统总 token 反而会高于单 Agent。

## 验收标准

- `tests/` 中的 19 个验收测试全部通过
- `python3 demo.py` 正常运行，主上下文中噪声哨兵命中为 0，峰值上下文节省率与污染率降幅显著
- 能口头回答：
  - 为什么探索子 Agent 必须同时在 `tool_names`（可见工具列表）和运行时执行门禁两层剥离写工具？只做其中一层会有什么风险？
  - 为什么子 Agent 触达 `max_steps` 时应合成 `status="partial"` 报告，而不是直接抛 `StepLimitExceeded` 中断主 Agent？
  - `format_handoff_payload` 为什么不能直接写 `json_str[:max_chars]`？渐进裁剪时字段优先级应如何安排？
  - 并行派发多个只读子 Agent 时，为什么写工具（`write_patch`）仍要留在主 Agent 单线程执行？为什么回填给主 Agent 的 `tool` 消息必须保持原始 `tool_calls` 顺序？
  - 在什么任务特征下，主从 Subagent 模式的总 token 成本会显著高于单 Agent，反而得不偿失？（提示：对照 `agent.multi-agent` 中的“何时不用”）

## 提示（按需逐条给出）

1. **布尔行号陷阱**：Python 中 `isinstance(True, int)` 为 `True`！校验 `finding["line"]` 时务必写成 `if isinstance(line_no, bool) or not isinstance(line_no, int) or line_no < 1: raise HandoffSchemaError(...)`。
2. **Markdown 代码块剥离**：真实模型经常输出 ```` ```json\n{...}\n``` ````，用 `re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL | re.IGNORECASE)` 剥离后再 `json.loads`。
3. **只读工具二次门禁**：在 `run_subagent` 执行工具时，先检查 `name in tools and not tools[name].read_only` 返回 `"ERROR: permission denied ..."`，再检查 `name not in ro_tools` 返回 `"ERROR: unknown tool ..."`。这样能明确区分“无权限”与“工具不存在”。
4. **保持合法 JSON 的渐进裁剪**：`format_handoff_payload` 用 `json.dumps(payload, ensure_ascii=False, separators=(",", ":"))` 测量当前长度；依次弹出尾部 `open_questions`、弹出尾部 `findings`（仅剩 1 条时先缩短其 `evidence`）、最后按剩余字符预算收缩 `summary`（注意 JSON 转义如 `\"` 可能使编码后略长于原字符串，用循环微调预算直至 `<= max_chars`）。
5. **同时满足 `run_subagent` 的 `max_output_chars`**：子 Agent 构造完 `SubagentReport`（无论是 `ok`、`partial` 还是 `error`）后，若 `len(json.dumps(report.to_handoff_dict(), ...)) > max_output_chars`，可以用 `format_handoff_payload(report, max_chars=max_output_chars)` 回写裁剪后的字段并置 `report.truncated = True`。
6. **并发派发与剧本确定性**：测试 `test_parallel_multi_subagent_delegation_preserves_order_and_runs_concurrently` 用 `threading.Barrier(2)` 验证真并发。在把任务提交给 `ThreadPoolExecutor` **之前**，先在主线程按 `calls` 顺序调用 `resolve_subagent_llm(...)` 分配好各子 Agent 的 LLM，避免多线程抢占剧本顺序错乱；`fut.result()` 收集完后仍按原 `calls` 索引顺序追加 `tool` 消息与 `subagent_reports`。
7. **差一错误检查**：`for step in range(1, max_steps + 1)` 在第 `max_steps` 步给出合法 JSON 时应正常返回 `status="ok"`；只有在循环正常走完仍未结束时才合成 `status="partial"`。
8. **独立工作区对比**：`compare_single_vs_subagent` 必须调用两次 `workspace_factory()` 创建独立副本，否则单 Agent 打完 `write_patch` 后，主从模式再打同一个补丁会因 `old_text not found` 失败。

## 进阶（可选，适合面试追问）

- **防止递归委派爆炸**：如果允许子 Agent 再派生孙 Agent，系统需要 `max_depth` 和全局共享 token 预算（`BudgetTracker`），一旦全局预算耗尽，所有活跃子 Agent 统一快速收敛为 `partial`。
- **跨 Agent 提示注入防护**：子 Agent 读到的日志或外部文档可能藏有间接提示注入，即使子 Agent 只有只读权限，恶意指令仍可能伪装成 `summary` 或 `findings` 污染主 Agent 的决策（结合 `ex.prompt.injection-defense` 的 spotlighting 与污点追踪思考如何给 `SubagentReport` 打不可信标签）。
- **大产物共享存储（Pass-by-Reference）**：当调研确实需要产出完整表格或大段 diff 时，子 Agent 把结果写入共享 scratchpad / 文件，只在 `SubagentReport` 中回传文件路径与简短摘要，减少多次转述的信息损失。
- **父子 Trace 可观测性**：给每次 `run_orchestrator` 分配 `trace_id`，给每个子 Agent 分配 `span_id` 与 `parent_span_id`，记录委派说明、工具调用序列、耗时和 token 账单，用于线上排障与评测（见 `eval.agent-eval`）。
- **动态路由成本权衡**：在本实验场景中，因为单 Agent 6 步重复携带 4,800 token 的历史导致二次方膨胀，拆分后全系统总 token 反而更低；但试着构造一个“只需读 1 个小文件”的简单任务，对比单 Agent 与派发子 Agent 的总 token 与首字节延迟，体会“简单任务不要用多智能体”的工程边界。
