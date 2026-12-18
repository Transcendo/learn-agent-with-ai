---
id: q.prompt.0014
title: 实战编码：实现结构化输出严格 Schema 校验与定向错误回填修复循环
topics: [prompt.structured-output]
type: coding
difficulty: 2
roles: [role.agent-engineer, role.llm-app-engineer]
exercise: ex.prompt.schema-repair-loop
interview_weight: high
time_min: 18
sources:
  - id: src.openai-cookbook
  - id: src.paper-guided-generation
  - id: src.paper-format-restrictions
status: reviewed
updated: 2026-12-18
---

## 题目

在动手实验 `ex.prompt.schema-repair-loop` 中，业务需要从非结构化文本中抽取发票 JSON 数据。即便开启了 JSON Mode 或约束解码，生产中仍会频繁遇到 4 类异常：模型拒答（`stop_reason="refusal"`）、输出超长半路截断（`stop_reason="max_tokens"`）、包裹了 Markdown 代码块围栏的语法错误，以及**语法与 Schema 都合法但违背业务语义规则**（如 `total != sum(items)` 或把布尔值 `true` 填进整数数量字段）。

请用纯 Python 标准库实现 `validate_schema`、`parse_and_classify`、`build_repair_feedback` 与 `run_schema_repair_loop`，跑通 `tests/test_schema_repair.py` 全部 21 个测试，并说明为什么“语法合法 ≠ 业务可用”。

## 考察意图

考察候选人把结构化输出落地到生产管线的实战编码功底：精准处理 Python `bool`/`int` 陷阱、四类错误优先级分诊（特别是拒绝盲目重试 `refusal` 与为 `max_tokens` 动态扩预算）、字段路径级错误回填，以及 Schema 校验与业务语义校验的分层职责。

## 参考答案要点

1. **严格 JSON Schema 子集校验（`validate_schema`）**：
   - 支持 `type`（含可空联合类型）、`required`、`additionalProperties: false`、`enum`、`minimum`/`maximum`、`minLength`/`maxLength`、`properties` 与 `items` 递归校验；
   - **关键陷阱**：Python 中 `isinstance(True, int)` 为 `True` 且 `True == 1`！判断 `integer`/`number` 时必须显式排除 `isinstance(val, bool)`，`enum` 比对同样要区分 `True` 与 `1`；
   - 校验通过后执行可选 `business_validator(data) -> list[str]` 检查跨字段业务不变量（如日期先后、明细求和等于总额），所有错误按 `(path, kind, message)` 确定性排序并带精确 JSONPath（如 `$.items[1].qty`）。
2. **四类错误优先级分诊（`parse_and_classify`）**：
   - 严格优先级：`REFUSAL`（`stop_reason == "refusal"`）> `TRUNCATED`（`stop_reason == "max_tokens"`）> `SYNTAX_ERROR`（非法 JSON；仅在显式开启 `allow_fence_extract=True` 时剥离 ` ```json ` 围栏）> `SCHEMA_OR_SEMANTIC_ERROR`。
3. **定向修复循环（`run_schema_repair_loop`）**：
   - 遇到 `REFUSAL` **立刻快速失败**（只调用 1 次 LLM，绝不盲目重试或走静默默认值兜底）；
   - 遇到 `TRUNCATED` 在修复反馈中提示截断并**按倍增（受 `max_tokens_cap` 封顶）提高下次请求的 `max_tokens`**，防止用同样过小的预算无限死循环截断；
   - 遇到 `SYNTAX_ERROR` / `SCHEMA_OR_SEMANTIC_ERROR` 时构造包含精确字段路径与违规原因的定向修复消息追加入历史，在 `max_retries` 内重试；耗尽后走可选 `fallback` 兜底降级并返回完整诊断结果。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | `validate_schema` 正确实现递归 Schema 校验、嵌套 JSONPath（如 `$.items[1].qty`），并规避 `bool` vs `int`/`enum` 陷阱 | 3 |
| 2 | 正确按优先级区分 `REFUSAL` / `TRUNCATED` / `SYNTAX_ERROR` / `SCHEMA_OR_SEMANTIC_ERROR` 四类失败 | 2 |
| 3 | 修复循环实现 `REFUSAL` 立即中止、`TRUNCATED` 扩 `max_tokens` 上限、错误回填定向路径以及重试耗尽兜底 | 3 |
| 4 | 支持后置业务规则校验（体现格式合法 ≠ 业务正确），通过自动化测试验证 | 2 |

## 追问链

1. **追问**：既然现在主流 API 都支持原生 Structured Outputs（语法约束解码），为什么生产代码里依然不能省掉客户端的 Pydantic / `validate_schema` 校验和 `business_validator` 修复循环？
   - **深水区踩分点**：原生约束解码有三大无法覆盖的盲区：① **不支持复杂跨字段语义约束**（如 `end_date >= start_date`、`sum(line_items) == total`、订单号必须存在于数据库）；② **Schema 特性受限**（部分厂商不支持 `minimum/maximum`、复杂正则或深层递归）；③ **仍会发生 `max_tokens` 截断、安全 `refusal` 与内容幻觉**（语法 100% 合法，但字段里填的是编造的金额或 `null`）。因此正确分层是：约束解码保底语法与骨架 + 程序侧校验语义与业务规则 + 有限次错误回填修复 + 兜底降级。
   - **伪回答警示**：回答“开了 OpenAI / Anthropic 的 Structured Outputs 之后输出 100% 合法，后端直接 `json.loads` 写库就行，不需要再写校验和重试”。
2. **追问**：遇到 `stop_reason == "max_tokens"` 截断时，为什么不能直接把报错信息“JSON 解析失败：unexpected EOF”原样塞给模型并用原来的 `max_tokens` 重试？
   - **深水区踩分点**：① 如果不识别 `stop_reason` 只是原预算重试，模型大概率再次输出同样长度的 JSON 并在同一位置再次截断，白白烧光 `max_retries` 次费用；② 同时还要检查“为什么会超长”——若单次抽取 500 条发票明细超过模型单次输出上限，单纯倍增 `max_tokens` 也触顶，需要拆分输入分块抽取或去掉冗余描述字段（如不要让模型在每个 item 里复述原文段落）。
   - **伪回答警示**：回答“截断了用代码自动把末尾缺失的 `}]}` 括号补全就能直接用”（强行补全括号会把后半段丢失的业务明细静默吞掉，造成更隐蔽的数据残缺事故！）。
3. **追问**：你发现开启严格约束解码后，JSON 解析成功率从 94% 涨到了 100%，但复杂字段（如“争议责任判定”）的业务准确率反而降了 5 个百分点。最可能是什么原因，怎么调？
   - **深水区踩分点**：经典研究（如 *Let Me Speak Freely?*）发现：**强迫模型在第一个 token 就直接吐出最终分类/结论 JSON 字段，剥夺了模型用自然语言展开推理（CoT）的计算空间**！解法是在 Schema 里把一个简短的 **`reasoning` / `evidence` 字段放在最终结论字段之前**（因为自回归是从左到右生成，先生成依据再生成判定字段），或者拆成两阶段“自由推理 → 轻量抽取转结构化”。
   - **伪回答警示**：认为“结构化输出只影响格式不影响模型智商，准确率下降肯定是 Prompt 写错了”。

## 常见错误 / 减分项

- Python 中直接用 `isinstance(v, int)` 校验 JSON `integer`，导致把 `True/False` 当合法整数放行
- 对 `refusal` 盲目重试 3 次，或在 `max_tokens` 截断时不调整 token 预算就原地重试
- 遇到截断 JSON 时试图“自动补括号硬解析”，静默丢弃后半部分业务数据
- 修复提示只笼统说“你的 JSON 不合法请重试”，不回传具体字段路径与违规原因
