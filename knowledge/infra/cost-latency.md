---
id: infra.cost-latency
title: 成本与延迟优化
level: L2
prerequisites: [llm.tokenization]
tags: [cost, latency, ttft, prompt-caching, routing, cascade, batching, streaming]
interview_weight: high
sources:
  - id: src.aie-book
    path: chapter-summaries.md
    anchor: Chapter 9. Inference Optimization
  - id: src.claude-docs-prompt-caching
  - id: src.paper-frugalgpt
  - id: src.paper-routellm
  - id: src.claude-cookbooks
    path: misc/prompt_caching.ipynb
  - id: src.openai-cookbook
    path: examples/How_to_stream_completions.ipynb
related_questions: [q.infra.0003, q.infra.0004, q.infra.0005]
related_exercises: []
status: draft
updated: 2026-11-18
---

## TL;DR

调用 LLM 的成本和延迟主要由 **token 数量**和**调用次数**决定。优化的抓手可以归为四类：**少算**（裁剪上下文、控制输出长度、减少步数）、**算得便宜**（模型路由 / 级联、批处理）、**复用**（提示词缓存、结果缓存）和**让用户少等**（流式输出、并行）。每项优化都可能影响质量，因此必须在评测集上验证后再上线。

## 为什么需要它

- 按 token 计费的 API 成本会随用户量线性增长，Agent 还会因多步调用和上下文累积进一步放大。
- 延迟直接影响体验：对话产品的用户在意多久开始看到回复；后端流水线在意总耗时和吞吐。
- 很多团队在原型阶段直接使用最强的模型、最长的提示词，上线后才发现单位经济模型（unit economics）不成立。

## 核心原理

**成本模型**（单次调用）：

```text
cost ≈ 未命中缓存的输入 token × 输入单价
     + 缓存读取 token × 缓存读取单价（通常远低于普通输入）
     + 缓存写入 token × 缓存写入单价（部分厂商会额外收费）
     + 输出 token × 输出单价（通常高于输入单价）
```

Agent 每一步都会把完整历史重新发送一次。如果每步新增的内容大致相同，**累计输入 token 会随步数近似平方增长**，因此减少步数和压缩历史对 Agent 特别有效。

**延迟模型**：

```text
总延迟 ≈ 网络与排队 + TTFT + 输出 token 数 × 每个输出 token 的耗时（TPOT）
TTFT（time to first token）主要取决于预填充（prefill），随输入长度增长
TPOT（time per output token）取决于解码（decode），逐 token 生成
Agent 端到端延迟 ≈ Σ 各串行步骤（LLM 调用 + 工具执行）
```

由此可以推出：输出越长，总延迟越高，在多数生成类任务中输出是总延迟的主要来源（但输入极长、输出很短时，如长文档分类，预填充可能占大头）；输入越长，TTFT 越高；流式输出只能降低用户**感知**到的等待（让 TTFT 之后就开始显示），不会减少总耗时。

**优化手段对照**

| 手段 | 主要作用 | 代价 / 风险 |
|---|---|---|
| 提示词缓存（prompt caching） | 共享前缀的输入成本 ↓，TTFT ↓ | 要求前缀逐字节稳定；有最短长度和过期时间（TTL）限制 |
| 模型路由 / 级联 | 简单请求用小模型，成本 ↓、延迟 ↓ | 路由出错会降低质量；级联在升级时延迟反而增加 |
| 批处理（Batch API） | 离线任务单价 ↓ | 结果异步返回，完成时间长，不适合交互场景 |
| 流式输出（streaming） | 感知延迟 ↓ | 总延迟不变；输出护栏和结构化解析更复杂 |
| 控制输出长度 | 成本 ↓、总延迟 ↓（输出占比高时收益很大） | 只靠 `max_tokens` 硬截断会得到不完整的 JSON 或回答 |
| 裁剪上下文 / 压缩历史 | 输入成本 ↓、TTFT ↓ | 丢失信息导致质量下降；修改历史会破坏缓存前缀 |
| 并行调用 | 端到端延迟 ↓ | 成本不变；只适用于相互独立的调用 |
| 减少步数（能用 workflow 就不用 agent） | 成本 ↓、延迟 ↓ | 灵活性降低 |
| 结果缓存 / 语义缓存 | 重复请求直接返回 | 语义缓存可能把不同问题判为相同，返回错误答案；需要考虑数据新鲜度和用户隔离 |

## 关键细节与变体

**提示词缓存**：服务端保存某段提示词前缀计算出的中间状态（KV cache），后续请求只要**前缀完全相同**就可以复用，跳过这部分的预填充计算。设计要点：

- **静态内容在前，动态内容在后**：工具定义、系统提示、few-shot 示例、长文档放在前面；用户问题、当前时间、检索结果放在后面。
- **前缀中不要出现变化的内容**：系统提示开头的时间戳、请求 ID、用户名，或者每次顺序不同的工具列表，都会让缓存永远无法命中。
- **层级失效**：以 Claude 为例，缓存前缀的顺序是工具定义 → 系统提示 → 消息，修改前面的层级会让后面的缓存全部失效。
- **触发方式因厂商而异**：有的自动缓存足够长的前缀，有的需要显式标记缓存断点；最短长度、TTL 和计费方式以厂商文档为准。
- **监控命中率**：从响应的 usage 字段读取缓存读写 token 数，作为可观测性指标。

**路由（routing）与级联（cascade）**：

```mermaid
flowchart LR
  Q["请求"] --> R{"路由器<br/>规则 / 分类器"}
  R -->|"简单"| S["小模型"]
  R -->|"复杂"| L["大模型"]
  S --> C{"质量检查<br/>（校验 / 打分）"}
  C -->|"通过"| OUT["返回"]
  C -->|"不通过"| L
  L --> OUT
```

- **路由**在调用前决定使用哪个模型：可以基于规则（任务类型、输入长度、租户等级），也可以训练分类器。RouteLLM 用人类偏好数据训练强 / 弱模型之间的路由器。
- **级联**先用便宜的模型回答，经过质量检查后决定是否升级到更贵的模型。FrugalGPT 研究了这种级联策略。级联的关键是检查器要可靠且便宜；升级的请求要付两次成本、等两次时间。
- 两者都需要在评测集上按切片验证：整体质量没有下降，不代表难例没有被错误地分到小模型。

**输出长度控制**：在指令中明确格式和长度（例如“只返回 JSON，字段如下”“不超过三句话”），使用结构化输出；对推理模型设置合理的推理预算。`max_tokens` 只作为安全上限，而不是主要的控制手段。

**上下文裁剪**：减少 RAG 的 top-k、对长工具输出做截断或摘要、对历史做压缩（compaction）。但要注意它与缓存的冲突：压缩或删除中间的历史会改变前缀，导致缓存失效。比较好的做法是只在少数时机集中压缩，而不是每轮都改写历史。

## 工程实践与权衡

1. **先测量再优化**：按功能、步骤拆分 token 来源（系统提示、工具定义、历史、检索内容、工具结果、输出），找出最大的一块（见 `infra.observability`）。
2. **定好目标**：对话场景重点看 TTFT 和 p95 总延迟；离线流水线重点看单位成本和吞吐。
3. **每项优化都要过评测**：换小模型、缩短提示词、裁剪上下文都可能降低质量，必须用评测集确认没有回归（见 `eval.llm-eval`）。
4. **关注尾部延迟**：限流后的重试、超长输出、模型服务排队都会拉高 p99。设置超时、有限次重试和备用模型。
5. **看单任务总成本，而不是单价**：便宜的模型如果需要更多步骤、更多重试，总成本可能更高。

## 常见误区

- **认为流式输出降低了总延迟**：它只改善感知延迟。
- **只看每 token 单价选模型**：忽略步数、重试和输出长度。
- **在系统提示开头插入时间戳或用户信息**：缓存一直不命中。
- **用 `max_tokens` 控制长度**：截断后得到不完整的 JSON，反而触发重试。
- **为了省钱裁剪上下文却不做评测**：质量悄悄下降。
- **语义缓存不做用户隔离**：可能把 A 用户的答案返回给 B 用户。

## 面试视角

- 高频问法：
  - “LLM 应用的延迟由哪几部分组成？TTFT 和总延迟分别怎么优化？”（→ `q.infra.0003`）
  - “API 账单翻倍了，要求降低一半成本且质量不明显下降，你怎么做？”（→ `q.infra.0004`）
  - “Agent 的提示词缓存命中率很低，可能是什么原因？怎么改？”（→ `q.infra.0005`）
- 回答框架：**先拆解（成本公式 / 延迟公式）→ 测量定位最大头 → 按“少算、算得便宜、复用、少等”列出手段 → 每项的质量风险 → 用评测和监控兜底**。

## 动手

暂无。可以参考 Claude Cookbooks 的 `misc/prompt_caching.ipynb`：对同一个长文档连续提问，比较开启缓存前后的 TTFT 和 usage 中的缓存 token 数。

## 参考来源

- [AI Engineering 配套资源：章节摘要（第 9 章）](https://github.com/chiphuyen/aie-book/blob/main/chapter-summaries.md) — `src.aie-book`（TTFT 与 TPOT、延迟与成本的权衡、提示词缓存）
- [Prompt caching（Claude 文档）](https://docs.claude.com/en/docs/build-with-claude/prompt-caching) — `src.claude-docs-prompt-caching`（前缀缓存、层级失效、TTL）
- [FrugalGPT](https://arxiv.org/abs/2305.05176) — `src.paper-frugalgpt`（LLM 级联）
- [RouteLLM: Learning to Route LLMs with Preference Data](https://arxiv.org/abs/2406.18665) — `src.paper-routellm`（强 / 弱模型路由）
- [Claude Cookbooks: prompt_caching.ipynb](https://github.com/anthropics/claude-cookbooks/blob/main/misc/prompt_caching.ipynb) — `src.claude-cookbooks`
- [OpenAI Cookbook: How to stream completions](https://github.com/openai/openai-cookbook/blob/main/examples/How_to_stream_completions.ipynb) — `src.openai-cookbook`
