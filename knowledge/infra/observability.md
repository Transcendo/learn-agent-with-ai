---
id: infra.observability
title: 可观测性与 Tracing
level: L2
prerequisites: [agent.loop]
tags: [observability, tracing, span, opentelemetry, metrics, prompt-versioning, feedback]
interview_weight: medium
sources:
  - id: src.otel-genai-semconv
  - id: src.aie-book
    path: chapter-summaries.md
    anchor: Chapter 10. AI Engineering Architecture and User Feedback
  - id: src.hamel-evals
  - id: src.claude-cookbooks
    path: observability/opentelemetry_tracing.ipynb
related_questions: [q.infra.0001, q.infra.0002]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

LLM 应用的可观测性（observability），是把每个请求记录成一棵 **trace**：LLM 调用、检索、工具执行、护栏检查各是一个 **span**，记录输入输出、token、成本、延迟、模型与提示词版本和最终反馈。这样既能**回放单个失败**，也能**监控整体指标**，还能把线上问题变成评测数据。

## 为什么需要它

- **“200 OK 但答错了”**：传统 APM 关注状态码、错误率和延迟，而 LLM 最常见的失败是请求成功、内容错误。只有记录了实际输入输出，才能发现和定位这类问题。
- **多步系统难以定位**：一个 Agent 请求可能包含十几次模型调用和工具调用。答错时需要知道是检索没召回、工具返回错误，还是模型误解了结果。
- **无法复现**：输出具有随机性，上下文又是动态拼出来的。不记录当时完整的提示词和参数，事后几乎无法复现。
- **成本归因**：费用按 token 计算，需要知道钱花在哪个功能、哪一步、哪类用户上。
- **版本变化频繁**：提示词、模型、检索参数经常改动，指标变化时要能对应到具体版本。

## 核心原理

**Trace 与 span**（沿用 OpenTelemetry 的概念）：trace 表示一次端到端请求；span 是其中一个有起止时间的操作，带有属性（attributes）、事件（events）和父子关系。一次 Agent 请求的 span 树大致如下：

```text
trace: 用户请求 (session_id, user_hash, app_version)
└─ agent.run              steps=4, stop_reason=final_answer, total_cost
   ├─ guardrail.input     decision=allow
   ├─ llm.chat            model, prompt_version, input/output tokens, cache_read_tokens, ttft, finish_reason
   ├─ tool.search_orders  args, status=ok, duration, result_size
   ├─ llm.chat            ...
   ├─ tool.update_order   status=error, error="地址格式不合法"
   ├─ llm.chat            ...
   └─ guardrail.output    decision=allow, checks=[schema, pii]
```

**每类 span 记录什么**

| Span 类型 | 关键字段 |
|---|---|
| LLM 调用 | 模型名、采样参数、提示词模板 ID 与版本、输入和输出消息（可选、需脱敏）、输入 / 输出 / 缓存 token 数、结束原因（finish reason）、首 token 时间（TTFT）、总耗时、估算成本 |
| 工具调用 | 工具名、参数、结果摘要或引用、错误类型、耗时、重试次数 |
| 检索 | 查询（含改写后的查询）、返回文档 ID、分数、过滤条件 |
| 护栏 | 检查项、判定结果、命中的规则或类别 |
| Agent 整体 | 步数、终止原因（最终回答 / 步数上限 / 预算 / 超时）、总 token 与成本 |

OpenTelemetry 的 **GenAI 语义约定**为这类 span 定义了标准属性名，例如 `gen_ai.operation.name`、`gen_ai.request.model`、`gen_ai.usage.input_tokens`、`gen_ai.tool.name`。消息内容属于**可选（opt-in）记录**，因为它可能包含敏感数据。该规范仍处于开发（Development）状态，属性名可能变化，落地时以官方仓库为准。使用标准约定的好处是可以更换后端而不用改代码中的埋点。

```python
with tracer.start_as_current_span(f"chat {model}") as span:
    span.set_attribute("gen_ai.request.model", model)
    span.set_attribute("app.prompt.id", prompt.id)          # 自定义：提示词模板与版本
    span.set_attribute("app.prompt.version", prompt.version)
    t0 = now()
    resp = client.chat(model=model, messages=msgs, stream=True)
    first = next(resp); span.set_attribute("app.ttft_ms", ms_since(t0))   # 简化：应以首个内容 token 到达为准
    out = collect(first, resp)
    span.set_attribute("gen_ai.usage.input_tokens", out.usage.input_tokens)   # 标准属性
    span.set_attribute("gen_ai.usage.output_tokens", out.usage.output_tokens)
    span.set_attribute("app.cost_usd", price_table.cost(model, out.usage))  # 价格表也要版本化
    if CAPTURE_CONTENT:                  # 内容记录默认关闭（规范中为 opt-in），开启前先脱敏
        span.set_attribute("app.output.redacted", redact(out.text))  # 标准内容属性名随规范版本变化，以官方为准
```

**聚合指标**：在 span 数据之上建立仪表盘和告警。

- 延迟：p50 / p95 / p99、TTFT、每步耗时。
- 用量与成本：每请求 token 和成本，按功能、模型、租户拆分；缓存命中率。
- 错误：按类型拆分（模型服务错误、超时、限流、输出解析失败、工具错误、护栏拦截）。
- Agent：平均步数、步数或预算超限比例、工具错误率。
- 质量信号：用户反馈率、重新生成率、转人工率、线上抽样 judge 分数。

## 关键细节与变体

- **提示词与配置版本化**：提示词放在版本库或提示词注册表（prompt registry）中，每个 span 记录模板 ID 和版本，以及模型、温度、工具集版本和应用版本。这样才能按版本对比指标，并在出问题时快速回滚。
- **会话关联**：多轮对话用 `session_id` / `conversation_id` 串起多个 trace；用户 ID 做假名化处理。
- **采样**：全量记录内容的成本很高。常见做法是错误、超时、护栏命中、差评的请求全部保留，正常请求按比例采样；需要根据整条 trace 的结果决定是否保留时，使用尾部采样（tail-based sampling）。
- **反馈闭环**：显式反馈（点赞、点踩、评论）和隐式信号（重新生成、复制答案、放弃会话）都要挂到对应的 trace 上。差评 trace → 分类 → 人工确认 → 加入评测集（见 `eval.llm-eval`）。
- **流式与并行**：流式输出要单独记录 TTFT；并行工具调用的 span 要挂在同一个父 span 下，才能看清关键路径。

```mermaid
flowchart LR
  R["请求"] --> TR["Trace / Span 采集"]
  TR --> M["指标与告警"]
  TR --> V["单条回放与排查"]
  F["用户反馈 / 线上 judge"] --> TR
  V --> D["失败案例 → 评测集"]
  D --> E["离线评测 → 修复上线"]
```

## 工程实践与权衡

| 问题 | 做法 |
|---|---|
| 隐私与合规 | 内容记录默认关闭或先脱敏；对 PII 做掩码；设置保留期限和访问权限；内容与指标分开存储 |
| 数据量与性能 | 大段文档和工具结果只存引用或摘要；异步批量导出，不阻塞请求路径 |
| 成本计算 | 根据 token 用量和版本化的价格表计算，不要把价格写死在代码里；缓存读写要单独计价 |
| 告警 | 除了错误率和延迟，还要监控成本突增、拒答率变化、护栏拦截率变化、平均步数上升 |
| 厂商锁定 | 埋点遵循开放约定（如 OpenTelemetry），后端可以替换 |

先看数据：再好的仪表盘也替代不了定期**人工阅读 trace**。很多失败模式（例如模型误解了某个工具的返回格式）只有在读过几十条真实 trace 后才会被发现，之后才能为它设计指标和评测用例。

## 常见误区

- **只记录最终输入和输出**：多步系统无法定位出错的步骤。
- **不记录提示词版本**：指标变化时无法对应到具体改动。
- **把原始用户内容和 PII 直接写进日志**：带来合规风险。
- **只监控延迟和错误率**：内容质量退化不会触发任何告警。
- **有 trace 但不用**：反馈和失败案例没有回流到评测集，可观测性只停留在“出了事去查”。

## 面试视角

- 高频问法：
  - “LLM 应用的可观测性要记录哪些东西？和传统服务监控有什么不同？”（→ `q.infra.0001`）
  - “用户反馈 Agent 最近变慢、变贵、答错变多，你怎么借助 tracing 排查？”（→ `q.infra.0002`）
- 回答框架：**为什么传统 APM 不够 → trace / span 结构与每类 span 的字段 → 版本与会话关联 → 聚合指标与告警 → 隐私与采样 → 反馈闭环到评测**。

## 动手

暂无。可以参考 Claude Cookbooks 的 `observability/opentelemetry_tracing.ipynb`，给一个带两个工具的最小 Agent 加上 span，并统计每步的 token 和耗时。

## 参考来源

- [OpenTelemetry GenAI semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai) — `src.otel-genai-semconv`（GenAI span 与属性的标准约定）
- [AI Engineering 配套资源：章节摘要（第 10 章）](https://github.com/chiphuyen/aie-book/blob/main/chapter-summaries.md) — `src.aie-book`（监控与可观测性、用户反馈）
- [Your AI Product Needs Evals](https://hamel.dev/blog/posts/evals/) — `src.hamel-evals`（记录 trace 并人工阅读数据）
- [Claude Cookbooks: opentelemetry_tracing.ipynb](https://github.com/anthropics/claude-cookbooks/blob/main/observability/opentelemetry_tracing.ipynb) — `src.claude-cookbooks`
