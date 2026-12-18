---
id: agent.loop
title: Agent 循环
level: L1
prerequisites: [prompt.basics]
tags: [agent-loop, tool-calling, harness, orchestration]
interview_weight: high
sources:
  - id: src.anthropic-building-effective-agents
  - id: src.lilianweng-agent
  - id: src.hf-agents-course
related_questions: [q.agent.0001, q.agent.0019, q.agent.0020, q.agent.0074]
related_exercises: [ex.agent.mini-loop, ex.agent.debug-runaway-loop]
status: reviewed
updated: 2026-12-18
---

## TL;DR

Agent 的本质是一个**循环**：模型根据当前上下文决定“直接回答”还是“调用某个工具”。如果调用工具，由**宿主程序（harness）**执行工具，并把结果写回上下文，再交给模型继续决策，直到满足终止条件。这个循环让 LLM 从“一问一答”变成能够多步完成任务的系统。

## 为什么需要它

单次调用 LLM 只能依靠模型参数中的知识和本次输入，无法获取实时信息、无法执行操作，也无法根据中间结果调整做法。现实任务（查资料、改代码、处理工单）通常需要“观察 → 行动 → 再观察”的多步过程，并且步骤数量事先无法确定。Agent 循环把“下一步做什么”交给模型动态决定，同时让程序负责执行和约束。

## 核心原理

一次循环迭代包含：

1. **组装上下文**：系统提示、可用工具的定义（名称、描述、参数 JSON Schema）、对话历史，以及之前所有的工具调用和结果。
2. **模型推理**：模型输出两种结果之一：
   - 面向用户的文本回复（通常意味着任务结束）
   - 一个或多个**结构化工具调用**（工具名 + 参数）
3. **执行工具**：**由 harness 执行，而不是模型**。模型只表达“想调用什么”。harness 负责校验参数、检查权限、实际执行，并捕获结果或错误。
4. **回填结果**：把工具结果（包括错误信息）作为新消息追加到上下文。
5. **判断是否继续**：模型给出最终回复，或触发步数、时间、预算等上限时停止。

```python
messages = [system_prompt, user_task]
for step in range(MAX_STEPS):
    resp = llm(messages, tools=TOOL_SCHEMAS)
    messages.append(resp)
    if not resp.tool_calls:           # 没有工具调用 → 视为最终答案
        return resp.text
    for call in resp.tool_calls:      # 可能有多个（并行工具调用）
        try:
            result = execute(call)    # harness 执行：参数校验 / 权限 / 沙箱
        except Exception as e:
            result = f"ERROR: {e}"    # 错误也要回填，让模型有机会纠正
        messages.append(tool_result(call.id, result))
raise StepLimitExceeded()             # 防止无限循环
```

```mermaid
flowchart LR
  C["上下文"] --> M["LLM 推理"]
  M -->|"工具调用"| H["Harness 执行工具"]
  H -->|"结果 / 错误"| C
  M -->|"最终回复"| E["结束"]
  H -.->|"步数 / 预算 / 超时"| E
```

## 关键细节与变体

- **Workflow 与 Agent**：如果步骤是预先用代码编排好的（链式调用、路由、并行），属于 workflow。如果由模型在循环中动态决定下一步，才是 agent。能用 workflow 解决的问题，通常优先使用 workflow，因为它更可控、更便宜、更容易调试。
- **ReAct**：让模型在行动前显式写出推理（Thought → Action → Observation）。现代原生工具调用 API 可以看作它的工程化形态（见 `agent.react`）。
- **并行工具调用**：一次推理返回多个互不依赖的调用，harness 可以并发执行，减少轮次。
- **人在回路**：对高风险操作（写文件、发消息、付款）暂停循环，等人工确认后再继续。
- **子代理**：把子任务交给另一个拥有独立上下文的循环处理，只回传结论，用来控制主上下文的膨胀（见 `agent.multi-agent`）。

## 工程实践与权衡

| 问题 | 常见做法 |
|---|---|
| 无限循环 / 原地打转 | 最大步数、重复调用检测、总 token 和费用预算、超时 |
| 上下文膨胀 | 截断或摘要过长的工具输出、对历史进行压缩（compaction）、将大结果存外部只回传引用 |
| 工具出错 | 把可读的错误信息回填给模型，而不是直接抛异常终止；为可重试错误设置有限次重试 |
| 安全 | 最小权限的工具集、参数校验、沙箱执行、敏感操作需人工确认；工具返回的内容可能包含提示注入 |
| 可观测性 | 记录每一步的输入、输出、工具调用、耗时和 token（tracing），便于回放和评测 |
| 成本与延迟 | 每一步都要重新发送完整历史，累计输入 token 随步数近似平方增长：从源头控制工具输出、利用提示缓存（稳定前缀、只追加历史）、减少不必要的步骤、按步骤选择合适的模型 |

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：吞异常 + 无重复熔断 + 切片裁掉 system 提示
def run_bad(llm, tools, msgs, max_steps=20):
    for _ in range(max_steps):
        resp = llm(msgs[-12:])                   # 隐患1：FIFO 切片把 msgs[0] 系统安全策略裁掉
        msgs.append(resp)
        if not resp.tool_calls: return resp.text
        for c in resp.tool_calls:
            try: out = str(tools[c.name](**c.args))
            except Exception: out = ""           # 隐患2：异常吞为空串，模型无反馈原地重跑
            msgs.append({"role": "tool", "tool_call_id": c.id, "content": out})

# Production Pattern：预算预检 + system 锚定裁剪 + 规范化同参熔断 + 头尾截断错误回填
def run_prod(llm, tools, msgs, cfg):
    used, last_sig, streak = 0, None, 0
    for _ in range(cfg.max_steps):
        ctx = trim_pin_system(msgs, cfg.max_msgs, cfg.max_ctx_chars)  # 永不裁 system 与孤立 tool
        if used + estimate_tokens(ctx) > cfg.max_total_tokens: raise BudgetExceededError(used)
        resp = llm(ctx); used += resp.usage_tokens; msgs.append(resp)
        if not resp.tool_calls: return resp.text
        for c in resp.tool_calls:
            sig = (c.name, json.dumps(c.args, sort_keys=True, separators=(",", ":")))
            streak = streak + 1 if sig == last_sig else 1; last_sig = sig
            if streak >= cfg.max_consecutive_repeats: raise LoopDetectedError(sig)
            msgs.append({"role": "tool", "tool_call_id": c.id, "content": exec_safe_truncate(tools, c, cfg.max_tool_chars)})
    raise StepLimitExceeded(cfg.max_steps)
```

### 工程参考量级

以下为 Agent 循环容量与护栏设计的典型生产量级及可推导公式（非特定论文跑分）：

| 维度 | 典型工程量级 / 推导公式 | 工程含义 |
|---|---|---|
| 累计输入 Token 增长 | $T_{\text{in}}(N) = N S_0 + \frac{N(N-1)}{2}\Delta$（$S_0$ 为初始前缀，$\Delta$ 为单步新增） | 例：$S_0=3\text{K}, \Delta=1.5\text{K}$ 时，10 步累计约 `97.5K` tokens，20 步飙升至 `345K` tokens（约 `3.5×`） |
| 步数上限（`max_steps`） | 在线交互 `6–15` 步；异步后台任务 `20–50` 步 | 超过 15 步仍无明显进展通常需触发压缩或人工介入，而非盲目放大步数 |
| 单工具输出截断 | `2,000–8,000` 字符（约 `600–2,500` tokens） | 优先头尾保留（保住元信息与末尾报错栈），完整大结果落盘并提供分页读取工具 |
| 连续同参熔断 / 硬超时 | 连续同参 `2–3` 次；在线超时 `30–90 s`，异步 `5–30 min` | 允许偶发网络故障重试 1 次，第 3 次执行前强制熔断；参数必须用 `sort_keys=True` 规范化 |
| Prompt Cache 命中收益 | 前缀只追加不改写时，后续步骤约 `70%–90%` 输入 token 可命中缓存 | 缓存命中通常可将长程循环输入侧费用降低数倍并明显压缩 TTFT；头部滑动裁剪会破坏缓存 |

## 常见误区

- **认为模型会自己执行工具或代码**：模型只输出调用意图，执行权在 harness，安全边界也在这里。
- **没有终止条件**：只依赖“模型说完成了”，没有步数或预算上限。
- **工具越多越好**：工具过多、描述含糊会让选择出错率上升，并占用上下文。
- **把框架当答案**：只说“用 LangChain / LangGraph 实现”，讲不清循环本身和其中的工程问题。

## 面试视角

- 高频问法：“讲一下 Agent 的基本工作原理 / 你会怎么从零实现一个 Agent？”（→ `q.agent.0001`）
- 排障题：“Agent 反复调用同一个工具直到撞上步数上限，怎么排查？”（→ `q.agent.0019`）
- 场景题：“长任务的 token 费用和延迟随步数暴涨，怎么优化？”（→ `q.agent.0020`）
- 实战排障编码题：“线上 Agent 出现步数耗尽、同参死循环烧穿预算且长日志冲垮系统安全提示，如何定位并最小化修复？”（→ `q.agent.0074`）
- 回答框架：**一句话定义 → 循环四步（推理、调用、执行、回填）→ 强调执行在 harness → 终止条件 → 2–3 个生产问题（上下文、错误、安全、可观测）→ 什么时候不该用 Agent**

## 动手

- **基础实现实验 `ex.agent.mini-loop`**（`exercises/agent/mini-loop/`，约 45 分钟，纯 Python 标准库）：针对脚本化假模型 `ScriptedLLM`，实现工具调用分发、按 `tool_call_id` 结果回填、并行调用处理、工具错误回填与 `max_steps` 上限。在作答目录运行验收：`python3 -m unittest discover -s tests -t .`（14 个用例）。
- **生产故障排障沙盒 `ex.agent.debug-runaway-loop`**（`exercises/agent/debug-runaway-loop/`，约 55 分钟，对应实战编码面试题 `q.agent.0074`）：阅读线上 P1 事故轨迹 `incident_log.txt`，在已有运行时 `runtime.py` 中定位并修复三处叠加缺陷——工具异常静默吞没、缺少规范化连续同参熔断与调用前 Token 预算硬闸门、50KB 原始日志未截断且滑动窗口裁掉 `system` 安全提示。运行回放与验收：`python3 demo.py && python3 -m unittest discover -s tests -t .`（16 个用例）。

## 参考来源

- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（workflow 与 agent 的区分、何时使用 agent）
- [LLM Powered Autonomous Agents](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent`（规划、记忆、工具使用的整体框架）
- [Hugging Face Agents Course](https://github.com/huggingface/agents-course) — `src.hf-agents-course`（Thought-Action-Observation 循环）
