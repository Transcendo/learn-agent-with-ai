---
id: prompt.context-engineering
title: 上下文工程
level: L2
prerequisites: [prompt.basics, agent.loop]
tags: [context-engineering, context-window, compaction, context-rot, prompt-caching, sub-agent]
interview_weight: high
sources:
  - id: src.anthropic-context-engineering
  - id: src.langchain-context-engineering
  - id: src.chroma-context-rot
  - id: src.paper-lost-in-the-middle
  - id: src.dbreunig-context-failures
  - id: src.anthropic-writing-tools
related_questions: [q.prompt.0009, q.prompt.0010, q.prompt.0011, q.agent.0072, q.agent.0073, q.infra.0016]
related_exercises: [ex.agent.mini-harness, ex.agent.subagent-handoff, ex.infra.debug-cache-thrashing]
status: reviewed
updated: 2026-12-18
---

## TL;DR

上下文工程（context engineering）研究的是：**在每一次模型调用时，让哪些 token 进入有限的上下文窗口**，包括系统提示、工具定义、示例、检索到的资料、对话历史、工具结果和记忆。目标是用尽量少而有效的信息，最大化得到期望结果的概率。提示词工程关注“怎么写指令”，上下文工程关注“整个输入怎么组成，以及在多轮运行中怎么持续管理”，前者可以看作后者的一部分。

## 为什么需要它

- **Agent 的上下文会不断膨胀**：每一轮的工具调用和结果都会追加到上下文中。几十步之后，真正与当前决策相关的信息只占一小部分。
- **窗口装得下，不等于用得好**：多项研究发现，随着输入变长，模型表现会变得越来越不稳定，即使任务本身很简单（Chroma 将其称为 context rot）。相关信息放在长上下文的中间位置时，效果往往比放在开头或结尾时差（lost in the middle）。Anthropic 用“注意力预算（attention budget）”来比喻：每多一个 token，都会分走一部分注意力。
- **成本和延迟随 token 增长**：按 token 计费时成本大致线性增长；每轮都重复发送大量无关内容，费用和首 token 延迟都会上升。
- **失败往往来自上下文，而不是模型能力**：一个错误的中间结论被反复引用（上下文中毒）；过多相似工具让模型选错；前后信息互相矛盾。这些都需要从“给模型看什么”的角度解决。

## 核心原理

上下文的组成部分，以及它们在一次调用中的大致布局：

```mermaid
flowchart TB
  subgraph Stable["稳定前缀（适合缓存）"]
    SP["系统提示"] --> TD["工具定义"] --> EX["少量示例"]
  end
  subgraph Dynamic["动态部分（每轮变化）"]
    MEM["记忆 / 笔记摘要"] --> RAG["检索资料"] --> HIS["历史消息与工具结果"] --> Q["当前任务 / 问题"]
  end
  Stable --> Dynamic --> LLM["模型调用"]
```

常见的上下文管理策略可以归为四类：

| 策略 | 含义 | 典型做法 |
|---|---|---|
| 写出（write） | 把信息存到窗口外，需要时再取回 | 草稿板、待办清单、`NOTES.md`、长期记忆 |
| 选择（select） | 只把相关内容放进窗口 | RAG、按需读取文件、筛选相关工具和记忆 |
| 压缩（compress） | 用更少的 token 保留必要信息 | 历史摘要（compaction）、清理旧工具结果、截断长输出 |
| 隔离（isolate） | 把上下文拆到不同的执行单元 | 子代理各用独立窗口，只回传摘要；沙箱中保存大对象 |

一个上下文构造函数的示意：

```python
def build_context(state, budget):
    ctx = [SYSTEM_PROMPT, select_tools(state.task)]       # 稳定前缀放最前，便于缓存
    ctx += [state.notes.summary()]                         # 窗口外笔记的摘要
    ctx += retrieve(state.task, k=5)                       # 只取最相关的资料
    history = clear_old_tool_results(state.history, keep_last=3)
    if tokens(ctx + history) > budget * 0.8:
        history = compact(history)                         # 接近上限时压缩历史
    return ctx + history + [state.current_goal]            # 当前目标放在最后
```

## 关键细节与变体

- **系统提示的“高度”**：太细，就会把脆弱的 if-else 逻辑硬编码进提示词，难以维护；太粗，模型拿不到具体信号。合适的做法是给出明确的原则和启发式规则。另外，“最少”不等于“最短”，必要的信息要给全。
- **工具也是上下文**：工具名称、描述、参数定义每轮都会占用 token。工具集要精简，功能不要重叠；工具返回的内容要节省 token（支持分页、过滤、截断，返回有意义的字段，而不是原始大对象）。
- **预先检索与即时检索**：传统 RAG 在推理前一次性把资料放入上下文。即时检索（just-in-time）则只保留轻量的引用（文件路径、查询、链接），由 Agent 在需要时用工具加载，还可以根据文件名、目录结构等线索逐步探索（渐进式披露，progressive disclosure）。即时检索更精准、信息更新鲜，但更慢，也依赖模型的探索能力。两者可以混合使用。
- **长任务的三种手段**：
  - **压缩（compaction）**：接近窗口上限时，把历史总结成摘要，用摘要开启新的上下文。调压缩提示词时，先追求“不漏”（召回），再追求“精简”（精确）。最轻量、风险最小的形式是清理很久以前的原始工具结果。
  - **结构化笔记**：Agent 定期把进度、决策、待办写到窗口外，之后再读回来。
  - **子代理**：子任务在独立的上下文中进行大量探索，只把精炼的结论交给主代理（见 `agent.multi-agent`）。
- **位置与顺序**：重要指令放在开头；长文档放在前面，具体问题放在最后；关键约束可以在末尾再提醒一次。这些是部分厂商（如 Anthropic）给出的经验建议，不同模型的位置敏感性不同，需要实测。
- **提示词缓存（prompt caching）**：很多推理服务会对相同的前缀复用计算结果。把稳定内容（系统提示、工具定义）放在最前面，动态内容放在后面；缓存按前缀精确匹配，前缀中任何一处改动（包括调整工具顺序、在系统提示中插入时间戳）都会让该位置之后的缓存全部失效。具体的缓存方式（自动或显式标记、最小长度、有效期）因厂商而异。
- **上下文失效的四种模式**（Drew Breunig 的归纳）：中毒（poisoning，错误信息进入上下文后被反复引用）、分心（distraction，上下文过长，模型过度依赖历史而不是自身能力）、混淆（confusion，无关内容干扰回答）、冲突（clash，前后信息互相矛盾）。

## 工程实践与权衡

| 问题 | 做法与代价 |
|---|---|
| 需要知道上下文花在了哪里 | 按组成部分记录每次调用的 token 分布（系统提示、工具、历史、检索），这是优化的前提 |
| 压缩会丢信息 | 用真实的长轨迹评测压缩前后的任务成功率；关键事实（目标、约束、用户偏好）单独保存，不参与摘要 |
| 即时检索更慢 | 对高频、稳定的资料预先加载，对长尾资料按需检索 |
| 子代理多花 token | 隔离带来的总 token 消耗可能显著增加，只在任务可以并行、子任务探索量大时使用 |
| 缓存友好与动态内容冲突 | 动态内容（时间、用户状态）放在末尾；避免每轮重排工具或改动系统提示 |
| 长上下文与 RAG 的取舍 | 资料能完整放进窗口且调用次数少时，可以直接放入；资料量大、需要频繁调用、对成本敏感时，用检索 |

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：系统提示塞时间戳 + 工具动态排序 + 朴素 [-6:] 切片（毁缓存且拆散工具配对）
def build_ctx_bad(sys_base: str, tools: list, history: list, rag: str, now: str) -> tuple:
    sys_prompt = f"[{now}] {sys_base}"                        # 每轮时间变化 → token 0 处缓存全废
    ordered_tools = sorted(tools, key=lambda t: -t.used_cnt)  # 工具顺序漂移 → TOOLS 段缓存失效
    msgs = [{"role": "user", "content": rag}] + history[-6:]  # 前置动态 RAG，且切片易拆散 tool_calls/tool
    return sys_prompt, ordered_tools, msgs

# ✅ Production Pattern：静态前缀稳定化 + 易变尾部后置 + 阈值触发且保配对的结构化压缩
def build_ctx_prod(sys_base: str, tools: list, history: list, rag: str, now: str, max_tok: int) -> tuple:
    stable_tools = [canonical_schema(t) for t in sorted(tools, key=lambda t: t.name)]  # 名称与 JSON 键序确定
    msgs = list(history)                                      # 历史默认只追加、不原地改写
    if estimate_tokens(sys_base, stable_tools, msgs) > max_tok:
        split = align_before_tool_group(msgs, keep_recent=4)  # 切点对齐至 assistant(tool_calls)，绝不孤立 tool
        goal, older, recent = msgs[:1], msgs[1:split], msgs[split:]
        summary = {"role": "user", "content": f"<compacted_summary>\n{summarize(older)}\n</compacted_summary>"}
        msgs = goal + [summary] + recent                      # 越阈值时集中压缩，避免每轮滑窗毁缓存
    volatile_tail = {"role": "user", "content": f"<turn_meta time='{now}'/>\n<rag>\n{rag}\n</rag>"}
    return sys_base, stable_tools, msgs + [volatile_tail]     # 动态时间戳与本轮 RAG 统一放在最末尾
```

### 工程参考量级

> 以下公式与参考区间用于 Agent 上下文预算分配、压缩阈值设定与 Prompt Cache 收益估算。

- **多轮会话输入二次方膨胀与前缀缓存折算**：设静态前缀（系统提示 + 工具定义）为 `S` tokens、每轮净增 `Δ` tokens，运行 `N` 轮且无缓存时，总计费输入为 `Total_In = N·S + N(N-1)/2 · Δ`。若前缀逐 token 稳定，第 `2..N` 轮仅尾部 `Δ` 走全价预填充，前缀部分走缓存读取（主流云端 API 缓存读取单价通常为原价的 **0.1×–0.5×**）；相反，只要在系统提示头部插入动态时间戳或每轮重排工具列表，命中率会从 **80%+ 跌至 0%**，多轮会话输入成本可放大 **3×–5×**。
- **长任务上下文分区典型预算分配（以 32K–64K 有效工作预算为例）**：

| 上下文分区 | 典型占比 / 量级参考 | 工程控制策略 |
|---|---|---|
| 静态系统提示 + 核心原则 | 5%–10%（1K–3K tok） | 保持“恰当高度”，绝不混入时间戳、请求 ID 或用户易变态 |
| 工具定义（Tool Schemas） | 5%–15%（1K–5K tok） | 精简至 5–15 个正交工具，按工具名 + `sort_keys=True` 序列化 |
| 外部笔记 / 压缩摘要 | 5%–10%（1K–3K tok） | 保留不可丢失的任务目标、硬约束与待办项 |
| 近期历史 + 检索 + 工具输出 | 55%–70% | 单次工具输出截断（2K–8K 字符），大文件/日志外置按需翻页 |
| 压缩水位线与输出预留 | 约 75%–85% 触发压缩，预留 10%–15% 给输出 | 阈值触发批处理压缩，不每轮滑动删旧；探索类重活交由只读子代理隔离 |

## 常见误区

- **窗口越大越好，全部塞进去**：忽视 context rot、成本和延迟。
- **把上下文工程等同于 RAG**：检索只是“选择”的一种，还有压缩、隔离、写出、工具设计和布局。
- **认为摘要不会丢信息**：过于激进的压缩可能丢掉后来才发现很关键的细节。
- **工具结果原样回填**：一次返回几万 token 的日志或网页，挤掉真正重要的内容。
- **只优化系统提示**：上下文的大部分 token 往往来自历史和工具结果，而不是系统提示。

## 面试视角

- 高频问法：
  - “什么是上下文工程？和提示词工程有什么区别？”（→ `q.prompt.0009`）
  - “Agent 运行几十步之后开始遗忘目标、重复调用工具，你怎么从上下文的角度诊断和优化？”（→ `q.prompt.0010`）
  - “在固定的 token 预算下，你怎么决定放什么、放在哪里？”（→ `q.prompt.0011`）
  - “实战编码：如何实现不拆散 `tool_calls/tool` 配对的结构化历史压缩与上下文截断？”（→ `q.agent.0072`）
  - “实战编码：如何通过主从子代理隔离上下文并回传有界 JSON 摘要，压低主上下文噪声污染率？”（→ `q.agent.0073`）
  - “实战排障：多轮 Agent 会话的 Prompt Cache 命中率归零、成本飙升 4 倍，如何定位并重构前缀布局？”（→ `q.infra.0016`）
- 回答框架：**定义（每次调用的 token 集合）→ 为什么（有限窗口 + context rot + 成本）→ 组成部分 → 四类策略（写出、选择、压缩、隔离）→ 长任务手段 → 布局与缓存 → 可观测与评测**

## 动手

- **实验 `ex.agent.mini-harness`**（`exercises/agent/mini-harness/`，约 60 分钟）：实现基于确定性 token 预算的结构化历史压缩（原样保留 `system` 与原始 `user` 任务目标、切分边界自动对齐绝不拆散 `assistant(tool_calls)` 与对应 `tool` 消息）及工具长输出截断（20 个验收测试）。
- **实验 `ex.agent.subagent-handoff`**（`exercises/agent/subagent-handoff/`，约 60 分钟）：实现主从 Agent 只读上下文隔离派发与受 `max_chars` 约束的合法 JSON 摘要回传，在模拟代码库排障任务上量化对比单 Agent 与主从模式的峰值上下文节省率与噪声污染率（19 个验收测试）。
- **实验 `ex.infra.debug-cache-thrashing`**（`exercises/infra/debug-cache-thrashing/`，约 55 分钟）：生产排障沙盒，借助 token 级前缀分叉诊断修复系统提示易变遥测头、非确定性工具序列化与前置动态 RAG 三处 Bug，将 12 轮会话 Prompt Cache 命中率从 0% 拉升至 ≥ 80%（16 个验收测试）。

## 参考来源

- [Effective Context Engineering for AI Agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) — `src.anthropic-context-engineering`（注意力预算、系统提示的“高度”、即时检索、压缩、结构化笔记、子代理）
- [Context Engineering for Agents](https://blog.langchain.com/context-engineering-for-agents/) — `src.langchain-context-engineering`（write / select / compress / isolate 四类策略）
- [Context Rot](https://www.trychroma.com/research/context-rot) — `src.chroma-context-rot`（输入变长后模型表现变得不稳定）
- [Lost in the Middle](https://arxiv.org/abs/2307.03172) — `src.paper-lost-in-the-middle`（相关信息的位置对效果的影响）
- [How Long Contexts Fail](https://www.dbreunig.com/2025/06/22/how-contexts-fail-and-how-to-fix-them.html) — `src.dbreunig-context-failures`（上下文失效的四种模式）
- [Writing Effective Tools for Agents](https://www.anthropic.com/engineering/writing-tools-for-agents) — `src.anthropic-writing-tools`（节省 token 的工具设计）
