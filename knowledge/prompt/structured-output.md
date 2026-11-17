---
id: prompt.structured-output
title: 结构化输出
level: L2
prerequisites: [prompt.basics, llm.decoding]
tags: [structured-output, json-schema, constrained-decoding, json-mode, function-calling, pydantic]
interview_weight: high
sources:
  - id: src.openai-cookbook
    path: examples/Structured_Outputs_Intro.ipynb
  - id: src.anthropic-courses
    path: prompt_engineering_interactive_tutorial
    anchor: 05_Formatting_Output_and_Speaking_for_Claude
  - id: src.paper-guided-generation
  - id: src.outlines
  - id: src.paper-format-restrictions
  - id: src.dottxt-say-what-you-mean
related_questions: [q.prompt.0006, q.prompt.0007, q.prompt.0008]
related_exercises: []
status: draft
updated: 2026-11-17
---

## TL;DR

结构化输出（structured output）是让模型按预先定义的结构（通常是 JSON Schema，也可以是枚举、正则或语法）生成**机器可解析**的结果，供下游代码直接使用。可靠性从低到高依次是：提示词约束 → JSON 模式 → 工具调用 schema → 约束解码（constrained decoding）。无论用哪种，程序侧的校验都不能省，因为**格式正确不等于内容正确**。

## 为什么需要它

LLM 应用中，模型的输出往往要交给程序处理：信息抽取后入库、分类结果用于路由、工具参数用于执行、字段用于渲染界面。自由文本很难稳定解析，常见的失败有：

- 在 JSON 前后多出一句“好的，以下是结果：”，或者加上 Markdown 代码块标记
- 语法错误：缺少引号、多出尾逗号、括号不闭合
- 被 `max_tokens` 截断，JSON 不完整
- 缺少字段、类型不对（`"3"` 和 `3`）、枚举值写成了同义词
- 原文中没有的信息被“编”出来填进必填字段

这些问题量小时靠正则修补还能应付，规模一大就会成为线上故障的主要来源。

## 核心原理

主流做法按可靠性排列：

| 方法 | 做法 | 能保证什么 |
|---|---|---|
| 提示词约束 | 在提示词中描述格式、给出示例，用标签包裹输出 | 什么都不保证，只是提高概率 |
| 预填充 | 让 assistant 回复以 `{` 开头（部分 API 支持） | 减少开头的多余文字 |
| JSON 模式 | 厂商提供的开关，保证输出是合法 JSON | 语法合法，**不保证符合 schema** |
| 工具调用 / Function Calling | 把目标结构定义为工具的参数 schema，让模型“调用”这个工具 | 取决于是否启用严格模式；非严格时仍可能不符合 schema |
| 原生结构化输出 / 约束解码 | 把 schema 编译成语法，在解码时屏蔽不合法的 token | 输出符合 schema（在实现支持的 schema 子集内） |

**约束解码的原理**：模型每一步会对整个词表输出 logits。约束解码在采样前，根据“到目前为止已生成的内容 + 目标语法”算出哪些 token 可以合法地接在后面，把其余 token 的概率置零（logits 设为负无穷），然后只在合法 token 中采样。

```python
state = grammar.initial_state()          # 由 JSON Schema / 正则 / CFG 编译而来
while not state.is_final():
    logits = model.next_token_logits(prefix)
    allowed = state.allowed_tokens()     # 预先在词表上建好索引，查询开销小
    logits[~allowed] = -inf              # 屏蔽会破坏格式的 token
    tok = sample(logits)
    prefix.append(tok); state = state.advance(tok)
```

难点在于 token 和字符不是一一对应的：一个 token 可能包含多个字符，甚至跨越 JSON 的结构边界（例如 `",` 合在一个 token 里）。Outlines 的做法是把正则或语法转换成有限状态机，并在词表上预先建立“状态 → 可接受 token”的索引，因此每步解码的额外开销很小。开源推理框架普遍提供类似的语法约束生成能力。

**完整的生产链路**：

```mermaid
flowchart LR
  G["生成（带 schema）"] --> P["解析 JSON"]
  P --> S["Schema 校验"]
  S --> B["业务规则校验"]
  B -->|"通过"| OK["交给下游"]
  P -->|"失败"| R["带错误信息重试（有上限）"]
  S -->|"失败"| R
  B -->|"失败"| R
  R --> G
  R -->|"超过上限"| FB["兜底：人工 / 默认值 / 报错"]
```

## 关键细节与变体

- **格式保证不等于语义保证**：约束解码只保证“长得对”。原文中没有的值，模型仍然可能编出来填进必填字段。缺失信息应该允许 `null` 或提供 `"unknown"` 枚举值，否则就是在逼模型编造。
- **字段顺序会影响质量**：模型按顺序生成字段。应该把推理或证据字段放在结论字段之前（例如 `evidence` 在前、`label` 在后），让结论以证据为条件生成；顺序反了，“理由”就变成事后补充。
- **格式约束可能影响推理**：有研究报告，严格的格式约束会降低某些推理任务的表现；也有人对其实验设置提出质疑，结论依赖任务、模型和实现。稳妥的做法是：保留一个自由文本的推理字段，或者分两步，先自由推理，再转换成结构化格式。
- **Schema 支持的是子集**：厂商的结构化输出通常只支持 JSON Schema 的一个子集，可能对可选字段、额外属性、嵌套深度和递归有限制。具体以所用 API 的文档为准，并在 CI 中加入 schema 兼容性测试。
- **编译开销**：部分实现第一次使用新 schema 时需要编译语法，可能增加首次请求的延迟，之后会被缓存。
- **长文本字段**：如果输出中包含代码或大段带引号的文本，JSON 转义容易出错。可以考虑使用 XML 标签分隔，或者把长文本单独输出。
- **拒答与截断**：模型因为安全策略拒答，或者输出被截断时，结果都可能不符合 schema。要检查停止原因（stop reason），并单独处理这两种情况。
- **常用库**：Python 中常用 Pydantic 定义 schema 并做校验，也有封装好“定义 schema → 调用 → 校验 → 重试”流程的库。

## 工程实践与权衡

| 场景 | 推荐做法 |
|---|---|
| 调用厂商 API，需要稳定 JSON | 优先使用原生结构化输出或严格模式的工具调用，再加 Pydantic 校验 |
| 自部署开源模型 | 在推理框架中启用语法约束生成 |
| 模型或 API 不支持约束 | 提示词 + 示例 + 预填充 + 解析失败后带错误重试 |
| 输出内容主要是长文本，只需少量元数据 | 使用 XML 标签分区，不必强行塞进 JSON |

**Schema 设计建议**：结构尽量扁平；能用枚举就用枚举；每个字段写清楚 `description`（这些描述本身也是提示词）；明确缺失值的表示方式；数组设置合理的上限。

**评测指标**：解析成功率、schema 通过率、字段级准确率（按字段分别统计）、重试率，以及因为重试带来的额外延迟。

## 常见误区

- **把 JSON 模式等同于 schema 保证**：JSON 模式只保证语法合法，字段名和类型仍可能出错。
- **认为结构化输出等于内容正确**：没有对字段值做业务校验，也没有评测字段准确率。
- **所有字段都设为必填**：信息缺失时逼模型编造。
- **结论字段放在最前面**：失去“先推理后结论”的好处。
- **无限重试**：没有重试上限和兜底路径，一个坏样本就能拖垮延迟和成本。
- **用正则从自由文本中“抠” JSON 作为主方案**：在有原生支持时仍然依赖脆弱的后处理。

## 面试视角

- 高频问法：
  - “怎么让 LLM 稳定输出 JSON？有哪些方法，可靠性分别如何？”（→ `q.prompt.0006`）
  - “约束解码的原理是什么？它能保证什么、不能保证什么？”（→ `q.prompt.0007`）
  - “设计一个从合同中抽取字段的管线，schema、校验和失败处理怎么做？”（→ `q.prompt.0008`）
- 回答框架：**为什么需要 → 方法谱系与各自保证 → 约束解码原理（logits 屏蔽）→ 格式 ≠ 语义 → schema 设计（可空、枚举、字段顺序）→ 校验、重试与兜底 → 评测指标**

## 动手

暂无（可以自行尝试：用 Pydantic 定义一个含枚举和可空字段的 schema，分别用“纯提示词”和“原生结构化输出”各跑 50 次，统计解析成功率和字段准确率）

## 参考来源

- [OpenAI Cookbook：Structured Outputs Intro](https://github.com/openai/openai-cookbook) — `src.openai-cookbook`（原生结构化输出的用法示例）
- [Anthropic Courses：Formatting Output 章节](https://github.com/anthropics/courses) — `src.anthropic-courses`（用标签约束输出、预填充）
- [Efficient Guided Generation for Large Language Models](https://arxiv.org/abs/2307.09702) — `src.paper-guided-generation`（基于有限状态机的约束生成）
- [Outlines](https://github.com/dottxt-ai/outlines) — `src.outlines`（结构化生成的开源实现）
- [Let Me Speak Freely?](https://arxiv.org/abs/2408.02442) — `src.paper-format-restrictions`（格式约束对推理表现的影响，结论有争议）
- [Say What You Mean: A Response to 'Let Me Speak Freely'](https://blog.dottxt.ai/say-what-you-mean.html) — `src.dottxt-say-what-you-mean`（Outlines 团队的反驳，注意其利益相关）
