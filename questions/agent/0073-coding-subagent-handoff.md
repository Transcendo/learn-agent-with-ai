---
id: q.agent.0073
title: 实战编码：实现主从 Agent 上下文隔离派发与结构化摘要回传
topics: [agent.multi-agent, prompt.context-engineering]
type: coding
difficulty: 3
roles: [role.agent-engineer]
exercise: ex.agent.subagent-handoff
interview_weight: high
time_min: 20
sources:
  - id: src.anthropic-multi-agent-research
  - id: src.anthropic-context-engineering
  - id: src.cognition-dont-build-multi-agents
status: reviewed
updated: 2026-12-18
---

## 题目

在动手实验 `ex.agent.subagent-handoff` 中，单 Agent 排查 `checkout-service` 仓库的并发重试故障时，读入大量日志和干扰文件会把主上下文塞满近 5,000 tokens（89%+ 都是噪声）。

请用纯 Python 标准库实现主从 Agent 隔离派发框架（`filter_read_only_tools`、`parse_handoff_report`、`format_handoff_payload`、`run_subagent`、`run_orchestrator`、`compare_single_vs_subagent`），要求：
1. **严格只读工具边界**：派发给探索子 Agent 时必须剥离所有写/删工具（`write_patch`、`delete_file`），只保留只读工具；
2. **独立干净上下文 + 步数优雅降级**：子 Agent 在全新消息历史中运行，不继承父历史；耗尽 `max_steps` 时不抛异常打崩父 Agent，而是合成有界 `status="partial"` 摘要回传；
3. **有界合法 JSON 回传契约**：`format_handoff_payload` 严格遵守 `max_summary_chars` 上限且截断后**仍然是合法 JSON**（不能硬切字符串砍坏括号）；
4. **并行派发与定量上下文收益对比**：支持主 Agent 单轮并行派发多个子 Agent（结果仍按调用顺序回填），量化对比单 Agent 与主从模式的峰值上下文与噪声隔离率。

完成代码后跑通 `tests/test_subagent.py` 全部 19 个测试，并解释为什么盲目把子 Agent 的全量消息拼回父上下文会让多智能体架构适得其反。

## 考察意图

考察候选人是否真正理解多智能体“上下文隔离与结构化压缩交接（Context Isolation & Structured Handoff）”的核心价值，能用代码写对权限降级、合法 JSON 预算截断、并发派发保序回填以及定量收益评估。

## 参考答案要点

1. **工具最小权限过滤（`filter_read_only_tools`）**：依据 `ToolSpec.read_only`（而非硬编码工具名）过滤出只读子集；运行时子 Agent 若幻觉调用写工具，直接返回 `DENIED: read-only subagent` 错误且绝不触碰底层写函数。
2. **结构化交接契约与有界合法 JSON 截断（`parse_handoff_report` / `format_handoff_payload`）**：
   - 校验必含字段 `status`（`ok | partial | error`）、`summary`、`findings`（每条含 `file / line / evidence`）、`open_questions`；若子 Agent 输出非合法 JSON 或缺字段，先给一次定向纠错重试；
   - 超出 `max_summary_chars` 时，**按结构逐级裁剪**（先截断 `evidence` / 削减 `findings` 条数 / 缩短 `summary` 并重新 `json.dumps`），确保输出字符串长度 `<= max_summary_chars` 且 `json.loads()` 始终成功，绝不用 `raw[:max_summary_chars]` 把 JSON 截残！
3. **子 Agent 独立运行与优雅降级（`run_subagent`）**：
   - 仅接收 `goal` 与 `scope` 构造全新消息列表，所有 `grep`/`read_doc` 的庞大原始输出留在子上下文内部消化，运行完毕直接丢弃；
   - 步数耗尽时，汇总已访问文件/线索生成 `status="partial"` 的 `SubagentReport` 回传主 Agent，让主 Agent 决定继续补查或直接决策。
4. **主从编排、并发派发与量化指标（`run_orchestrator` / `compare_single_vs_subagent`）**：
   - 当主 Agent 一次发起多个 `delegate_research` 调用时，可用 `ThreadPoolExecutor` 并发执行子 Agent，但**严格按原 `tool_calls` 顺序**将各 `tool_call_id` 结果追加回父历史；
   - 统计 `parent_peak_tokens`、`raw_tool_tokens_absorbed`、`contamination_ratio`（本实验中单 Agent 峰值 ~4,811 tok / 89.8% 噪声 vs 主从峰值 ~489 tok / 0% 噪声渗透，节省近 90% 主上下文）。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | `filter_read_only_tools` 按元数据严格剥离写工具，运行时拦截子 Agent 越权写操作 | 2 |
| 2 | 子 Agent 上下文完全隔离，且在格式异常时定向重试、步数耗尽时返回 `partial` 不崩溃 | 3 |
| 3 | `format_handoff_payload` 在严格字符预算内按结构裁剪并保持合法 JSON，不破坏协议 | 2 |
| 4 | 主编排支持并行子任务保序回填，并正确计算单 Agent vs 主从模式的上下文节省与污染指标 | 3 |

## 追问链

1. **追问**：为什么说“把子 Agent 的 `findings` 格式化后超长直接做 `payload[:max_summary_chars]`”是一个危险的工程 Bug？同样道理，为什么直接把子 Agent 的完整对话轨迹拼回父 Agent 会毁掉多智能体最大的收益？
   - **深水区踩分点**：① 直接字符串切片会砍断 JSON 右括号和引号，导致主 Agent 或下游解析器崩溃/丢失结构化边界，必须按字段层级缩减后再 `json.dumps` 保证语法完整；② 多智能体最核心的工程价值是**上下文隔离（用子上下文吸收 90% 的试错和原始日志噪声，只把高信噪比结构化结论交给父上下文）**；如果把子 Agent 全量轨迹拼回主历史，不仅 Token 成本翻倍（父子各付一遍），还把“上下文腐烂（Context Rot）”和干扰噪声原封不动搬回了主决策上下文。
   - **伪回答警示**：回答“把子 Agent 完整记录给父 Agent 可以防止丢失细节，更安全”，完全没意识到多智能体隔离上下文的本质目的。
2. **追问**：主 Agent 派发子 Agent 时，如果只写了一句含糊的任务目标“帮我看看支付服务有什么问题”，而不给 `scope`、结构化输出契约和证据要求，线上最常出现什么故障（参考 Cognition *Don't Build Multi-Agents* 的批评）？
   - **深水区踩分点**：会出现经典的 **交接信息断层与决策失配（Lost-in-Handoff / Context Clash）**：① 两个并行的子 Agent 各自基于片面上下文做出互相矛盾的假设，主 Agent 拿不到精确 `file:line` 原文证据无法仲裁；② 子 Agent 缺乏范围边界会漫无目的地扫整个仓库烧光步数；因此生产经验是：**只读并行检索/调研类任务适合派给子 Agent（汇总高信号 `file:line:evidence` 契约），而强耦合的代码修改与核心决策应留在单一连续主上下文中，避免多个写 Agent 互踩状态**。
   - **伪回答警示**：鼓吹“拆成产品、架构、开发、测试 5 个 Agent 互相聊天效果最好”，完全不了解多智能体交接信息损耗与写冲突问题。
3. **追问**：当主 Agent 一次并发派发 4 个只读探索子 Agent 时，整体墙钟耗时下来了，但总 Token 消耗比单 Agent 反而多出 30%–50%（甚至更多）。怎么向老板解释这笔账，什么时候该用、什么时候不该用？
   - **深水区踩分点**：① **多智能体是用 Token 换时间（并行延迟）和主上下文质量（抗 Context Rot）**：每个子 Agent 都要重复加载一份 System Prompt + 任务说明（好在相同子 Agent 静态 System Prompt 可以命中 Prefix Cache 摊薄一部分成本），且跨子 Agent 会有少量重复读文件，因此**总 Token 往往高于单 Agent**；② **选型边界**：当任务是简单单文件修改或顺序依赖强的短链路时，用单 Agent 更便宜更稳；只有当任务涉及**多模块广度探索、原始检索输出远大于最终结论（如 10:1 压缩比）、且对端到端墙钟时间敏感**时，主从隔离派发才真正划算。
   - **伪回答警示**：误以为“用了子 Agent 总 Token 消耗一定比单 Agent 更低”（混淆了“主 Agent 峰值上下文更低”与“全系统累计总 Token 更低”）。

## 常见错误 / 减分项

- 按工具名字符串硬编码过滤 `!= "write_patch"` 而非依据 `ToolSpec.read_only` 元数据
- 截断回传摘要时直接硬切字符串破坏 JSON 合法性
- 并行执行子 Agent 后按“谁先完成谁先入队”乱序回填，破坏与原 `tool_calls` 的对应清晰度
- 混淆“主 Agent 上下文 Token 节省”与“全系统总 Token 消耗”，忽视子 Agent 自身的系统前缀开销
