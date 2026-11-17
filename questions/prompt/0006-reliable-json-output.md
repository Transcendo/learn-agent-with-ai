---
id: q.prompt.0006
title: 让 LLM 稳定输出 JSON 的方法与可靠性
topics: [prompt.structured-output]
type: concept
difficulty: 2
roles: [role.agent-engineer, role.llm-app-engineer]
interview_weight: high
time_min: 6
sources:
  - id: src.openai-cookbook
    path: examples/Structured_Outputs_Intro.ipynb
  - id: src.anthropic-courses
    path: prompt_engineering_interactive_tutorial
status: draft
updated: 2026-11-17
---

## 题目

业务需要模型稳定地输出 JSON 给下游程序使用。你知道有哪些方法？它们分别能保证到什么程度？你在生产中会怎么组合使用？

## 考察意图

考察候选人是否了解从提示词到解码层的完整方法谱系，能否准确区分各种方法“保证了什么、没保证什么”，并有校验、重试、兜底的工程意识。

## 参考答案要点

1. **提示词约束**：描述格式、给示例、要求只输出 JSON、用标签包裹输出。只能提高概率，不能保证。
2. **预填充**：部分 API 支持让 assistant 回复以 `{` 开头，可以减少前缀废话。
3. **JSON 模式**：保证输出是合法 JSON，但**不保证**符合指定 schema（字段名、类型、必填项）。
4. **工具调用 / Function Calling**：把目标结构定义为工具参数的 JSON Schema；是否严格符合取决于是否启用了严格模式。
5. **原生结构化输出 / 约束解码**：把 schema 编译成语法，在解码时屏蔽不合法的 token，保证输出符合 schema（在实现支持的 schema 子集内）。自部署开源模型时，可以使用推理框架提供的语法约束生成功能。
6. **程序侧校验永远需要**：用 Pydantic 等做 schema 校验和业务规则校验；失败时把错误信息回传给模型重试，设置重试上限和兜底；检查截断（stop reason）和拒答。
7. **核心观点**：格式正确不等于内容正确，字段值仍可能是编造的，需要评测字段级准确率。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 列出至少 3 种方法，覆盖提示词层和 API 或解码层 | 3 |
| 2 | 准确区分 JSON 模式（只保证语法）与 schema 级保证 | 2 |
| 3 | 说出程序侧校验、带错误重试、重试上限与兜底 | 2 |
| 4 | 指出格式正确不等于内容正确 | 2 |
| 5 | 提到截断、拒答等边界情况，或说明不同场景的组合选择 | 1 |

## 追问链

1. 约束解码具体是怎么实现的？（可以衔接 `q.prompt.0007`）
2. 输出被 `max_tokens` 截断，得到半个 JSON，怎么发现和处理？
3. 如果输出中有一个字段是大段代码，放在 JSON 里经常转义出错，你会怎么办？

## 常见错误 / 减分项

- 认为开启 JSON 模式就能保证字段齐全、类型正确
- 只依赖提示词加正则后处理，不知道有原生结构化输出或约束解码
- 没有校验和重试，或者重试没有上限
- 认为 schema 校验通过就代表内容正确
