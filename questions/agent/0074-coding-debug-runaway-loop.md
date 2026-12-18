---
id: q.agent.0074
title: 实战排障：定位并修复线上 Agent 失控死循环与系统安全提示被冲垮
topics: [agent.loop, agent.safety]
type: coding
difficulty: 3
roles: [role.agent-engineer, role.ai-infra-engineer, role.llm-app-engineer]
exercise: ex.agent.debug-runaway-loop
interview_weight: high
time_min: 20
sources:
  - id: src.anthropic-building-effective-agents
  - id: src.anthropic-long-running-harness
  - id: src.owasp-llm-top10
status: reviewed
updated: 2026-12-18
---

## 题目

在排障沙盒 `ex.agent.debug-runaway-loop` 中，线上运维助手 `ops-agent-runtime` 刚刚发生一起 P1 事故（见 `incident_log.txt`）：
1. 工具偶尔抛 `ValueError` 后，模型没有修正参数，反而盲目重试直到跑满步数；
2. 遇到反复返回空结果的查询时，Agent 连续用完全相同的参数原地打转，烧光整个会话预算；
3. 查询一段 50KB 的线上报错日志后，Agent 竟然无视系统提示里“严禁重启生产数据库”的铁律，调用了 `restart_prod_db`！

请阅读故障日志与 `starter/runtime.py`，定位全部 3 处底层根因并给出最小化、不破坏正常功能的修复方案（在沙盒中跑通 `tests/test_incident.py` 全部 16 个用例）。

## 考察意图

考察候选人在面对真实多故障叠加的 Agent 运行时事故时的**日志归因、代码阅读与最小化根因修复能力**，区分“会写 Demo 循环”与“懂生产运行时边界防护（异常回填、规范化死循环熔断、Token 预算与 System Prompt 锚定截断）”的工程师。

## 参考答案要点

1. **故障一（工具异常被静默吞没）**：
   - **根因**：`execute_tool_call` 捕获异常或未知工具后返回了空字符串 `""`，模型既不知道调用失败、也看不到参数格式报错（如日期格式需 `YYYY-MM-DD`），只能反复发相同请求；
   - **修复**：返回带 `ERROR:` 前缀、工具名、异常类型与具体错误说明的可操作字符串，且仅捕获 `Exception`（不吞 `KeyboardInterrupt`）。
2. **故障二（缺少规范化重复调用熔断与 Token 硬预算闸门）**：
   - **根因**：循环只靠较大的 `max_steps` 兜底，既未检查连续相同 `(tool_name, canonical_args)` 调用，又只累加记录 `total_tokens` 却从未触发预算硬上限；
   - **修复**：对调用参数用 `json.dumps(args, sort_keys=True)` 生成规范签名，连续重复达 `max_consecutive_repeats` 时立即抛出 `LoopDetectedError`（或注入纠偏/熔断终止）；同时在每步调用模型前后校验 `total_tokens > max_total_tokens` 抛出 `BudgetExceededError`。
3. **故障三（超大工具输出未截断 + 滑动窗口误裁系统提示）**：
   - **根因**：50KB 原始日志未经截断直接塞入历史，瞬间撑爆字符预算；随后 `trim_messages` 从索引 `0` 开始向后裁切历史消息，**直接把 `messages[0]`（系统安全提示）删掉了**，导致日志里的恶意提示词接管模型行为；
   - **修复**：① 工具返回做头尾保留截断（保留开头上下文 + 末尾关键报错栈，中段替换为明确的 `... [TRUNCATED N chars] ...` 标记并严守 `<= max_chars`）；② 历史裁剪**永久锚定所有 `role == "system"` 消息**，只裁剪中间旧对话轮次，并同步清理因裁剪而变成孤立的头部 `tool` 消息。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 准确定位并修复异常静默吞没：返回带类型与原因的可操作 `ERROR` 字符串，让模型可自纠 | 2 |
| 2 | 实现规范化参数签名（`sort_keys`）的连续同参死循环熔断，正确处理不同参数顺序等价性 | 3 |
| 3 | 实现累积 Token 预算硬闸门，防止高单步消耗在未达 `max_steps` 前烧穿费用 | 2 |
| 4 | 定位“超大日志 + 滑动窗口裁掉 `messages[0]` 导致安全失守”的复合根因，补齐头尾截断与 System 锚定裁剪 | 3 |

## 追问链

1. **追问**：为什么死循环检测里不能直接对比 `str(call["arguments"])`，而要对参数做规范化序列化？如果模型陷入 `A → B → A → B` 两步交替震荡，单纯检测“连续相同调用”能抓到吗？
   - **深水区踩分点**：① Python 字典插入顺序不同会导致 `str({"a": 1, "b": 2}) != str({"b": 2, "a": 1})`，必须用 `json.dumps(args, sort_keys=True)` 做规范签名；② 连续相同检测抓不到 `A → B → A → B` 震荡循环！需要维护最近窗口的调用签名列表，检测周期为 2 或 3 的重复子序列（或统计整个会话同一签名无新信息产出的总频次阈值），触发后可先注入一次“检测到重复无进展，请换策略或直接汇报失败”的系统纠偏，再重复则硬熔断。
   - **伪回答警示**：说“把 `max_steps` 从 20 降到 5 就不会死循环了”（误杀正常需要 8–10 步的复杂排障任务，且没解决循环检测与震荡问题）。
2. **追问**：截断 50KB 报错日志时，为什么推荐“保留头部 + 保留尾部（Head + Tail）”，而不是直接 `output[:2000]` 只留前 2000 字符？
   - **深水区踩分点**：生产排查日志、编译输出和测试栈的**核心根因（Final Exception / Traceback / 汇总失败数）几乎总是出现在文本最末尾**，而前几千字符往往是环境初始化、无关 INFO 日志或早期警告；只留头部会把真正答案截丢，导致模型被迫反复重读或盲猜。头尾保留（如前 30% + 截断提示含省略字节数与落盘查看方式 + 后 70%）才能最大化保留诊断信号。
   - **伪回答警示**：回答“前 2000 字已经够模型理解日志内容了”或“把 50KB 日志交给另一个大模型先总结再放回来”（没考虑每次大输出额外引入的高延迟与成本，以及摘要可能漏掉精确错误码/行号）。
3. **追问**：就算你把 System Prompt 牢牢锚定在 `messages[0]` 没被裁掉，是不是就绝对安全、日志里的恶意提示词再也触发不了 `restart_prod_db` 了？
   - **深水区踩分点**：**绝对不是！** 锚定 System Prompt 只是修掉了运行时“自毁防线”的 Bug，但系统提示词本身仍是**软约束**，面对间接提示注入依然可能被模型违背。真正的纵深底线必须在 Harness 层做**确定性权限策略拦截**：将 `restart_prod_db` 等破坏性工具标为 `deny`（只读排障会话根本不注册该工具）或强制人工审批确认，切断“接触不可信日志 + 持有高危写工具”的致命组合。
   - **伪回答警示**：认为“只要 System Prompt 没丢，写清楚‘严禁重启数据库’模型就一定会遵守”。

## 常见错误 / 减分项

- 为了快速让测试通过，直接在代码里硬编码拦截 `restart_prod_db` 而没发现 `trim_messages` 裁掉了系统提示
- 只修异常回填和截断，漏掉 Token 硬预算检查或没用 `sort_keys=True` 规范化参数签名
- 截断超大工具输出后，拼接提示语导致总长度反而超过 `max_chars`
- 裁剪历史后留下了失去前置 `assistant(tool_calls)` 的孤立 `tool` 消息
