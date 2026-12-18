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
related_questions: [q.infra.0003, q.infra.0004, q.infra.0005, q.infra.0016, q.llm.0053, q.sysdesign.0014, q.sysdesign.0015]
related_exercises: [ex.infra.debug-cache-thrashing, ex.llm.kv-cache-budget]
status: reviewed
updated: 2026-12-18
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

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：全量走旗舰模型、系统提示塞动态时间戳毁缓存、独立子调用串行且无命中监控
def serve_bad(req: Request, history: list) -> str:
    sys_p = f"Current time: {req.now_iso}\n{STATIC_RULES}"   # 每轮时间变化 → Prompt Cache 命中率 0%
    a = llm_call("flagship", sys_p, history + [req.sub_a], max_tokens=200)  # 串行等待且硬截断易破 JSON
    b = llm_call("flagship", sys_p, history + [req.sub_b], max_tokens=200)
    return merge(a.text, b.text)

# ✅ Production Pattern：复杂度分级路由 + 静态前缀稳定化 + 独立调用并发 + 缓存命中率埋点
def serve_prod(req: Request, history: list, tools: list) -> str:
    model = "small-fast" if is_simple_task(req) else "flagship"   # 简单流量分流小模型，降本数倍至十倍
    stable_tools = canonical_sorted_tools(tools)                  # 按名称排序 + sort_keys=True 保前缀稳定
    base_msgs = list(history)                                     # 历史只追加、不原地改写
    tail_meta = f"<meta time='{req.now_iso}' req_id='{req.id}'/>" # 易变遥测信息统一后置末尾
    with ThreadPoolExecutor(max_workers=2) as pool:               # 无依赖子任务并行，显著缩短端到端等待
        f_a = pool.submit(llm_call, model, STATIC_RULES, stable_tools, base_msgs + [req.sub_a + tail_meta])
        f_b = pool.submit(llm_call, model, STATIC_RULES, stable_tools, base_msgs + [req.sub_b + tail_meta])
        res_a, res_b = f_a.result(), f_b.result()
    for r in (res_a, res_b):
        hit_ratio = r.usage.cache_read_tokens / max(1, r.usage.input_tokens)
        metrics.observe("llm.prompt_cache_hit_ratio", hit_ratio, tags={"model": model})
    return merge(res_a.text, res_b.text)
```

### 工程参考量级

> 以下精确推导公式与典型量级表可用于成本预算测算、Prompt Cache 收益评估与延迟预算拆解（具体单价以所用模型文档为准）。

- **Prompt Cache 成本折算与写入回本公式**：
  - 设单次请求输入 `N_in`、缓存命中率 `h`、缓存读取折后系数 `d_read`（主流云端 API 常见为 **0.1×–0.5×**），则有效输入计费系数为 `(1 - h) + h · d_read`。例如 `h = 0.85, d_read = 0.1` 时，输入费用降至无缓存的 **`0.235×`**（节省 **76.5%**，便宜约 **4.25×**）。由于输出单价通常为输入的 **3×–5×**，输入主导型任务（如长历史 Agent、RAG）省钱最显著，输出主导型任务总账单降幅则相对有限。
  - **写入附加费回本门槛**：若首次写入缓存的计费系数为 `w`（如 `w = 1.25`，多付 `0.25×` 溢价），回本所需复用次数为 `n_breakeven = (w - 1) / (1 - d_read)`。当 `w = 1.25, d_read = 0.1` 时，`n_breakeven ≈ 0.28`，即 **TTL 内复用 ≥ 1 次即净赚**；但若前缀抖动导致次次写入、0 次命中，开启缓存反而**倒亏 25%**。
- **典型业务场景延迟预算与杠杆量级对照**：

| 业务场景 | 典型延迟目标参考 | 主要耗时瓶颈 | 最高杠杆优化手段 |
|---|---|---|---|
| 对话问答 / 客服 | TTFT < 1 s，流式 ≥ 20–40 tok/s | TTFT（长前缀）+ 输出长度 | 流式输出 + Prompt Cache + 结构化控长 |
| 多轮 Coding / Tool Agent | 端到端 15–90 s，避免 TTFT 随轮次飙升 | 重复前缀 Prefill + 串行工具等待 | 静态前缀布局 + 阈值批压缩 + 并行只读工具 |
| 实时语音 / 多模态交互 | 端到端语音首响 P50 ≤ 600 ms、P95 ≤ 1 s | ASR + 首句 LLM + TTS 串行叠加 | 流式分段流水线（VAD + 增量生成 + 流式 TTS）或原生端到端模型 |
| 离线批处理抽取 / 评测 | 小时级吞吐优先 | 单 token 费用 | Batch API（常见约 **0.5×** 折扣）+ 小模型/级联路由 |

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
  - “实战排障：多轮 Agent 会话的 Prompt Cache 命中率从 85% 跌至 0%、成本飙升 4 倍，如何定位并修复三级前缀断点？”（→ `q.infra.0016`）
  - “实战编码：实现 MHA/GQA KV Cache 显存、Roofline TTFT/TPOT 延迟与 Prompt Cache 账单预算器”（→ `q.llm.0053`）
  - “设计推理模型（Reasoning / RLVR）的生产级路由与动态思考预算控制平台”（→ `q.sysdesign.0014`）
  - “设计端到端首字语音响应 P50 ≤ 600ms 的实时语音 / 多模态交互 Agent 架构”（→ `q.sysdesign.0015`）
- 回答框架：**先拆解（成本公式 / 延迟公式）→ 测量定位最大头 → 按“少算、算得便宜、复用、少等”列出手段 → 每项的质量风险 → 用评测和监控兜底**。

## 动手

- **实验 `ex.infra.debug-cache-thrashing`**（`exercises/infra/debug-cache-thrashing/`，约 55 分钟）：生产排障沙盒，针对 12 轮 Coding Agent 会话 Prompt Cache 命中率归零、成本飙升 4.7 倍的故障，利用 token 级前缀分叉诊断（`python3 demo.py --diffs`）依次修复系统提示易变遥测头、非确定性工具序列化与前置动态 RAG / 原地改写历史三处 Bug，将命中率恢复至 ≥ 80%、Turn-12 TTFT 压低至 ≤ 450 ms（16 个验收测试）。
- **实验 `ex.llm.kv-cache-budget`**（`exercises/llm/kv-cache-budget/`，约 55 分钟）：用纯 Python 标准库实现 KV Cache 显存、TP 并发上限、Roofline TTFT/TPOT 估算与 Prompt Cache 成本预算器（`estimate_request_cost_usd`），量化对比不同命中率与输入/输出比下的真实账单节省（18 个验收测试）。
- **延伸实测**：参考 Claude Cookbooks 的 `misc/prompt_caching.ipynb`，在真实 API 上对同一长文档连续提问，实测开启缓存前后的 TTFT 与 `usage` 缓存读写字段。

## 参考来源

- [AI Engineering 配套资源：章节摘要（第 9 章）](https://github.com/chiphuyen/aie-book/blob/main/chapter-summaries.md) — `src.aie-book`（TTFT 与 TPOT、延迟与成本的权衡、提示词缓存）
- [Prompt caching（Claude 文档）](https://docs.claude.com/en/docs/build-with-claude/prompt-caching) — `src.claude-docs-prompt-caching`（前缀缓存、层级失效、TTL）
- [FrugalGPT](https://arxiv.org/abs/2305.05176) — `src.paper-frugalgpt`（LLM 级联）
- [RouteLLM: Learning to Route LLMs with Preference Data](https://arxiv.org/abs/2406.18665) — `src.paper-routellm`（强 / 弱模型路由）
- [Claude Cookbooks: prompt_caching.ipynb](https://github.com/anthropics/claude-cookbooks/blob/main/misc/prompt_caching.ipynb) — `src.claude-cookbooks`
- [OpenAI Cookbook: How to stream completions](https://github.com/openai/openai-cookbook/blob/main/examples/How_to_stream_completions.ipynb) — `src.openai-cookbook`
