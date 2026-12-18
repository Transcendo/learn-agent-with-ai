---
id: ex.agent.mini-loop
title: 从零实现最小 Agent 循环
topics: [agent.loop, agent.tool-use]
difficulty: 2
time_min: 45
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-11-17
---

## 目标

用不到 100 行 Python（只用标准库）实现一个最小 Agent 循环，并让它通过全部测试。完成后你应该能：

- 说清 Agent 循环的四步：**模型推理 → harness 执行工具 → 结果回填 → 判断是否继续**（见 `agent.loop`）
- 理解工具调用的消息结构：模型发出的调用带 `id`，工具结果要用 `tool_call_id` 对应回去（见 `agent.tool-use`）
- 写出两种必备的防护：**工具错误回填给模型**（而不是让程序崩溃）和**步数上限**

## 背景

真实的 LLM 输出不确定，没法直接写自动化测试。所以本实验提供一个**脚本化的假 LLM**（`fake_llm.py` 中的 `ScriptedLLM`）：它按预设的剧本依次返回回复，并记录每次收到的消息。你只需要实现循环本身，不需要接入任何真实模型。

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `agent_loop.py` | `execute_tool_call` 和 `run_agent` 两个 TODO | **要** |
| `fake_llm.py` | 假 LLM 和构造回复的辅助函数 | 不用 |
| `demo.py` | 用 `get_weather` 和 `add` 两个工具演示一次完整运行 | 不用，完成后可以运行看效果 |
| `tests/` | 验收测试 | 不用 |

### 接口约定

**LLM 调用**：`response = llm(messages, tool_names)`

- `messages`：完整消息列表（格式见下）
- `tool_names`：可用工具名列表。真实 API 在这里传每个工具的 JSON Schema（名称、描述、参数），假 LLM 只记录不使用
- `response`：`{"content": str 或 None, "tool_calls": [ToolCall, ...]}`。`tool_calls` 为空表示这是最终回复

**ToolCall**：`{"id": "call_1", "name": "add", "arguments": {"a": 1, "b": 2}}`，其中 `arguments` 已经是 dict。

**消息格式**（刻意简化的中性格式）：

```python
{"role": "user", "content": "用户任务"}
{"role": "assistant", "content": "文本或 None", "tool_calls": [ToolCall, ...]}  # 最终回复时 tool_calls 为 []
{"role": "tool", "tool_call_id": "call_1", "content": "工具结果字符串"}
```

**你要实现的函数**：

- `execute_tool_call(tools, call) -> str`：执行一个调用。成功时返回 `str(结果)`；工具不存在，或工具抛出异常（包括参数不对引起的 `TypeError`）时，返回以 `ERROR` 开头、包含工具名或异常信息的字符串。**这个函数永远不抛异常。**
- `run_agent(llm, tools, task, max_steps=8) -> AgentResult`：
  - `tools` 是 `{工具名: Python 函数}`
  - 返回 `AgentResult(final_text, messages, steps)`：最终回复文本、完整消息历史（从 user 消息到最后一条 assistant 消息）、调用 LLM 的次数
  - `max_steps` 是**最多调用 LLM 的次数**。用完仍没有最终回复时，抛出 `StepLimitExceeded(max_steps, messages)`

`AgentResult` 和 `StepLimitExceeded` 已经在 `agent_loop.py` 中写好。

### 和真实 API 的对应关系

| 本实验 | OpenAI Chat Completions | Anthropic Messages |
|---|---|---|
| `response["tool_calls"]` | `message.tool_calls` | `content` 中的 `tool_use` 块 |
| `arguments`（dict） | `function.arguments`（**JSON 字符串**，需要 `json.loads`） | `input`（dict） |
| `{"role": "tool", "tool_call_id": ...}` | `role: "tool"` + `tool_call_id` | `role: "user"` 消息中的 `tool_result` 块 + `tool_use_id` |
| 没有 `tool_calls` 即结束 | `finish_reason == "stop"` | `stop_reason == "end_turn"` |

## 步骤

1. 阅读 `fake_llm.py` 的文档字符串，弄清回复和 ToolCall 的结构。
2. 实现 `execute_tool_call`：先处理“工具不存在”，再用 `try/except Exception` 包住调用，把结果或错误都转成字符串。先运行测试，`TestExecuteToolCall` 的 4 个用例应该通过。
3. 实现 `run_agent`：
   1. 初始化 `messages = [{"role": "user", "content": task}]`
   2. 循环最多 `max_steps` 次：调用 `llm(messages, tool_names)`，把回复作为 assistant 消息追加进去
   3. 没有 `tool_calls`：返回 `AgentResult`
   4. 有 `tool_calls`：按顺序逐个执行，每个结果追加一条 tool 消息，`tool_call_id` 填对应调用的 `id`
   5. 循环结束仍未返回：抛出 `StepLimitExceeded`
4. 在作答目录下运行测试：`python3 -m unittest discover -s tests -t .`
5. 全部通过后运行 `python3 demo.py`，对照打印出的消息历史，用自己的话复述每一步发生了什么。

## 验收标准

- `tests/` 中的 14 个测试全部通过
- `agent_loop.py` 中你写的代码（不含文档字符串和注释）不超过约 40 行，整个文件不超过 100 行
- 能口头解释：
  - 为什么 assistant 的工具调用消息本身也要放进历史？
  - 为什么工具结果要带 `tool_call_id`？（提示：一次回复可以包含多个调用）
  - 为什么工具出错要回填给模型，而不是直接抛异常？
  - `max_steps` 用完时应该怎么处理？只设步数上限够吗？

## 提示（按需逐条给出）

1. `tool_names` 直接用 `list(tools)` 就可以，dict 迭代得到的就是键。
2. 判断最终回复看的是 `tool_calls` 是否为空，**不是** `content` 是否为空：模型可以一边说“我先查一下”，一边请求调用工具。
3. 不论是否调用工具，都先把 assistant 消息追加到 `messages`，再决定是返回还是执行工具。否则下一轮模型看不到自己发出过哪些调用，对应的 tool 消息也就没有了来源。
4. 执行工具：`tools[name](**call["arguments"])`。参数名写错会抛出 `TypeError`，它和工具内部抛出的异常一样，都应该被捕获并回填。
5. 错误字符串可以写成 `f"ERROR: {type(e).__name__}: {e}"`。只捕获 `Exception`，不要用裸 `except:`，否则 Ctrl+C（`KeyboardInterrupt`）也会被吞掉。
6. 步数计数容易出现差一错误：`for step in range(1, max_steps + 1)` 循环体内调用一次模型，循环正常结束后再 `raise`。测试 `test_finishing_exactly_at_step_limit_is_ok` 专门检查这一点。
7. 测试报 `ScriptExhausted`，说明你在模型给出最终回复后还在继续调用它，或者没有步数上限。

## 进阶（可选，适合面试追问）

- 工具返回很长时会撑爆上下文：给 `execute_tool_call` 加上输出截断（如只保留前 2000 字符并注明“已截断”）。
- 同一回复中的多个调用互不依赖时，可以用 `concurrent.futures.ThreadPoolExecutor` 并发执行，但回填顺序仍要和调用顺序一致。
- 除步数外再加 token / 费用预算、总超时、“连续 N 次相同调用”检测。
- 对“写文件、发消息”这类高风险工具，执行前暂停，等待人工确认。
- 把每一步的输入、输出、耗时记录成 trace，方便回放和评测。
