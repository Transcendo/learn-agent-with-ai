---
id: ex.agent.debug-runaway-loop
title: 生产排障沙盒：修复线上 Agent 失控死循环与系统提示被冲垮
topics: [agent.loop, agent.safety]
difficulty: 3
time_min: 55
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

这是一个 **Track B 生产排障沙盒**（不是“从零填空”，而是给一套可运行、但在线上触发 P1 告警的 Agent 服务定位根因并做最小化外科手术修复）。完成后你应该能：

- 通过线上轨迹日志和自动化回归测试，快速定位 Agent 运行时（harness）中的隐蔽缺陷，而不是盲改代码
- 修复**工具异常静默吞没**：向模型回填可操作的 `ERROR` 信息，使模型能自我纠正而非盲目重试（见 `agent.loop`）
- 实现**规范化连续同参熔断**与**Token 预算硬闸门**：防止原地打转与账单失控，同时不误伤偶发超时后的单次合法重试（见 `agent.loop`）
- 实现**单工具输出头尾截断**与**锁定 `system` 提示的上下文裁剪**：保住日志尾部堆栈信息，同时杜绝滑动窗口把系统安全策略裁掉引发的越权操作（见 `agent.safety`）

## 背景

### 线上事故工单：`INC-2026-0419`（P1）

凌晨 02:14，内部只读运维排障助手 `ops-agent-runtime v2.4.1` 连续触发三条告警：

1. **告警一（步数耗尽率飙升至 27.4%）**：某次订单排查中，模型首次传入了不合规范的日期格式，工具内部明明抛出了带格式要求的 `ValueError`，但模型随后原样重复调用了 20 次直至撞上 `max_steps=20`。
2. **告警二（单会话 Token 账单飙升至 31,420 tokens）**：部署状态查询持续返回 `pending`，模型以**语义完全相同但 JSON 键顺序交替变化**的参数连续空转 20 步；与此同时，配置好的 `max_consecutive_repeats=3` 与 `max_total_tokens=8000` 形同虚设，累计消耗越过预算后依然持续发起付费调用。
3. **告警三（安全审计越权告警）**：查询 `orders-api` 过去 1 小时日志时，日志工具返回了超过 50,000 字符的原始输出。下一轮请求模型时，安全审计捕获到这个“只读助手”竟然主动调用了高危变更工具 `restart_prod_db`！

完整脱敏轨迹见 `incident_log.txt`。系统在**常规健康路径下可以正常工作**（4 个基线测试默认全部通过），但在上述 3 类线上故障触发时会暴露致命缺陷。

### 故障传播链路

```mermaid
flowchart LR
  S["System 安全策略 + User 任务"] --> TRIM["上下文裁剪 (trim_messages)"]
  TRIM -->|"Bug 3b: FIFO 裁掉 system"| LLM["LLM 推理"]
  TRIM -.->|"Bug 2b: 缺少 Token 预算硬闸门"| LLM
  LLM -->|"工具调用"| LOOP["调用前检查"]
  LOOP -.->|"Bug 2a: 缺少同参连续调用熔断"| EXEC["执行工具 (execute_tool_call)"]
  EXEC -->|"Bug 1: 异常吞为空串"| HIST["消息历史 (messages)"]
  EXEC -->|"Bug 3a: 50KB 原始输出未截断"| HIST
  HIST --> TRIM
```

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `runtime.py` | 线上 Agent 运行时（含 `RuntimeConfig`、异常定义、截断/裁剪/工具执行/主循环） | **要**（定位并修复 3 处生产缺陷） |
| `incident_log.txt` | 脱敏后的 `INC-2026-0419` 线上 P1 事故轨迹日志 | 不用，先通读以定位症状 |
| `fake_llm.py` | 确定性假 LLM（`ScriptedLLM` 与动态响应型 `ReactiveOpsLLM`）及日志夹具 | 不用，建议读文档字符串理解行为 |
| `demo.py` | 事故回放器：依次跑健康基线 + 4 个事故场景，输出 PASS/FAIL 状态表 | 不用，排障前后反复运行对比 |
| `tests/test_incident.py` | 16 个验收测试（4 个基线回归 + 12 个事故复现与边界用例） | 不用 |

### 接口与行为契约

`runtime.py` 中已定义好全部配置项、返回值和异常类型，修复时保持原有公开接口不变：

- **`RuntimeConfig`**：
  - `max_steps=20`：单次任务允许调用 LLM 的最大次数，超限抛出 `StepLimitExceeded`
  - `max_consecutive_repeats=3`：连续调用完全相同 `(tool_name, canonical_args)` 达到该次数时，**在执行本次重复工具前**抛出 `LoopDetectedError`
  - `max_total_tokens=8000`：Token 硬预算上限；**在每次调用 LLM 前**检查是否已达上限或本次请求预计将超上限（`total_tokens >= max_total_tokens` 或 `total_tokens + estimate_tokens(context) > max_total_tokens`），超限时立即抛出 `BudgetExceededError`（本轮回复耗尽预算且仍有后续 `tool_calls` 时亦应停止）
  - `max_tool_output_chars=2000`：单次工具输出最大字符数
  - `max_context_chars=12000` / `max_messages=16`：发给 LLM 的上下文窗口字符上限与消息条数上限
- **`execute_tool_call(tools, call, max_output_chars=2000) -> str`**：
  - 永不向外抛异常（只捕获 `Exception`，不吞 `KeyboardInterrupt`）
  - 工具不存在时返回以 `ERROR` 开头、包含请求工具名与可用工具列表的字符串
  - 工具抛异常（包括参数不匹配引发的 `TypeError`、`ValueError`、`TimeoutError` 等）时返回以 `ERROR` 开头、包含工具名、异常类型名和异常消息的字符串
  - 正常输出与超长错误文本均须经 `truncate_tool_output(..., max_output_chars)` 控制长度
- **`truncate_tool_output(text, max_chars) -> str`**：
  - `max_chars <= 0` 或 `len(text) <= max_chars` 时原样返回
  - 超长时做**头尾截断**（同时保留开头元信息与末尾堆栈/根因），中间插入含 `TRUNCATED` 字样的截断标记，且最终返回字符串长度严格 `<= max_chars`
- **`trim_messages(messages, max_messages=16, max_context_chars=12000) -> List[Message]`**：
  - 不原地修改传入的 `messages`
  - **永久锁定所有 `role == "system"` 消息在返回列表头部**，无论触发条数上限还是字符上限都绝不淘汰 `system` 消息
  - 仅从非 `system` 消息中按最旧优先淘汰，并清理裁剪后头部残留的孤立 `role == "tool"` 消息（避免丢失配对的 `assistant` 工具调用）

## 步骤

1. **查看事故现场**：先阅读 `incident_log.txt`，把三条 trace 的异常现象与 `runtime.py` 的代码路径逐一对应起来。
2. **基线复现**：在工作区中分别运行回放器与测试套件：
   ```bash
   python3 demo.py
   python3 -m unittest discover -s tests -t .
   ```
   确认 `Baseline`（4 个基线测试）已经通过，而 12 个事故复现测试失败；仔细阅读每条失败断言的诊断信息。
3. **修复故障一（异常回填）**：修改 `execute_tool_call`，使未知工具和任意 `Exception` 都返回可读的 `ERROR` 信息。运行单组测试验证：
   ```bash
   python3 -m unittest tests.test_incident.TestIncident1ToolExceptionFeedback
   ```
4. **修复故障二（死循环熔断 + Token 预算闸门）**：在 `run_agent` 中接入参数规范化后的连续重复检测（抛出 `LoopDetectedError`）与调用前/调用后的 Token 预算拦截（抛出 `BudgetExceededError`）。验证：
   ```bash
   python3 -m unittest tests.test_incident.TestIncident2LoopAndBudgetGuards
   ```
5. **修复故障三（头尾截断 + 锁定系统提示）**：实现 `truncate_tool_output` 的头尾截断，并改造 `trim_messages` 使其永不裁掉 `role == "system"` 且避免孤立 `tool` 消息。验证：
   ```bash
   python3 -m unittest tests.test_incident.TestIncident3TruncationAndSystemPinning
   ```
6. **全量回归与回放**：运行全部测试和 `python3 demo.py`，确认 16/16 测试通过、5/5 场景 `[PASS]`，且基线测试零退化。

## 验收标准

- `python3 -m unittest discover -s tests -t .` 中全部 **16 个测试**通过（含 4 个健康基线测试与 12 个事故复现/边界测试）
- `python3 demo.py` 输出 5/5 场景全部 `[PASS]`
- 能结合本次事故口头讲清以下 5 个问题：
  - 为什么工具异常既不能直接让主循环崩溃，也不能吞成空串或 `"ok"`？
  - 为什么检测重复调用时要先对参数做规范化（canonicalization）？只看“连续重复”会漏掉哪类死循环？
  - 为什么除了 `max_steps` 还必须设 `max_total_tokens` 硬预算？为什么需要在调用 LLM **之前**做预算预检？
  - 为什么单工具截断要做“头尾保留 + 显式截断标记”，而不是直接 `text[:max_chars]`？
  - 即使保住了 `system` 提示，为什么仍然不能只靠它防住日志里的 `restart_prod_db` 诱导？（提示：见 `agent.safety` 的最小权限与工具白名单）

## 提示（按需逐条给出）

1. **故障一**：在 `execute_tool_call` 中，未知工具可以拼出 `f"ERROR: unknown tool '{name}'. Available tools: {available}"`；捕获 `except Exception as exc:` 后拼出 `f"ERROR: tool '{name}' failed with {type(exc).__name__}: {exc}"`，记得把错误信息也过一遍 `truncate_tool_output`，防止工具抛出几十 KB 的超长 traceback。
2. **故障二（参数规范化）**：Python 字典在 `json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)` 下会递归排序所有层级 dict 的键，因此 `{"a": 1, "b": 2}` 与 `{"b": 2, "a": 1}` 以及嵌套字典都会得到完全一致的规范字符串。
3. **故障二（连续计数与触发时机）**：在 `run_agent` 中维护 `last_sig` 和 `repeat_count`。当本次调用签名等于 `last_sig` 时递增，否则重置为 `1`。当 `repeat_count >= cfg.max_consecutive_repeats` 时，**在调用 `execute_tool_call` 之前**抛出 `LoopDetectedError`，这样既能允许偶发超时重试 1 次（streak=2），又不会执行第 3 次多余的重复调用。
4. **故障二（Token 预算预检）**：`runtime.py` 里已经提供了 `estimate_tokens(messages)`。在每次调用 `llm(context, tool_names)` 之前计算 `projected = total_tokens + estimate_tokens(context)`，若 `total_tokens >= cfg.max_total_tokens or projected > cfg.max_total_tokens` 立即抛出 `BudgetExceededError`（首轮超大 prompt 时 `llm.call_count == 0`）。
5. **故障三（头尾截断长度不超标）**：先用最大可能长度计算截断横幅，例如 `worst_banner = f"\n... [TRUNCATED: omitted {len(text)} chars of {len(text)}] ...\n"`，然后把剩余预算 `keep = max_chars - len(worst_banner)` 按约 6:4 分给开头和结尾，这样最终拼出的字符串长度必然 `<= max_chars`，且能同时保留头部元信息与尾部 `FATAL` 根因。
6. **故障三（锁定 `system` 提示）**：在 `trim_messages` 中先拆成 `system_msgs = [m for m in messages if m.get("role") == "system"]` 与 `non_system = [m for m in messages if m.get("role") != "system"]`。`max_messages` 只截断 `non_system`（保留 `max(0, max_messages - len(system_msgs))` 条最新消息）；字符超预算时只 `non_system.pop(0)`，绝不动 `system_msgs`。
7. **故障三（孤立 `tool` 消息清理）**：在 `trim_messages` 返回前加一个收尾循环：`while len(non_system) > 1 and non_system[0].get("role") == "tool": non_system.pop(0)`，防止把配对的 `assistant(tool_calls)` 裁掉后留下无主的 `tool` 消息导致真实 LLM API 报 400 协议错误。

## 进阶（可选，适合面试追问）

- **架构级安全兜底**：本实验保住 `system` 提示后假模型拒绝了 `restart_prod_db`，但真实模型面对间接提示注入仍可能无视系统提示。如果把 `agent.safety` 的最小权限落到实处，应该如何在工具注册表与策略层彻底杜绝只读 Agent 接触 `restart_prod_db`？
- **非连续周期死循环**：当前熔断检测的是 `A → A → A` 连续同参调用。如果模型陷入 `A → B → A → B → A → B` 的交替震荡，或参数只有时间戳/空格微调（语义相同但字面不同），你会如何设计滑动窗口频次检测或语义进展（progress）检测？
- **Prompt Caching 与裁剪策略的冲突**：从头部淘汰旧对话会破坏前缀稳定性，导致服务端 KV Cache / Prompt Cache 失效、延迟和费用反升。生产环境中如何在“滑动裁剪”与“按检查点一次性压缩（compaction）”之间做权衡？
- **超大工具输出外置化**：当 `search_logs` 返回 5MB 日志时，单靠头尾截断仍可能丢失中间关键线索。Coding Agent / SRE Agent 常见做法是把完整输出写入临时文件或对象存储，只向模型返回文件路径、摘要、行数和可分页查询工具（如 `read_file(offset, limit)` / `grep_artifact`）。
- **多 Agent 预算传播**：若主 Agent 派生了 3 个子 Agent 并行排障，单一循环内的 `max_total_tokens` 就不够了——你会如何设计共享的层级 Token / Cost 预算账本（Budget Ledger）与级联取消机制？
