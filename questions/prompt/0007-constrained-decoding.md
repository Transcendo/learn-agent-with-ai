---
id: q.prompt.0007
title: 约束解码的原理、保证与代价
topics: [prompt.structured-output, llm.decoding]
type: concept
difficulty: 4
roles: [role.agent-engineer, role.llm-app-engineer]
interview_weight: medium
time_min: 8
sources:
  - id: src.paper-guided-generation
  - id: src.outlines
  - id: src.paper-format-restrictions
  - id: src.dottxt-say-what-you-mean
status: reviewed
updated: 2026-11-17
---

## 题目

很多推理服务都支持“按 JSON Schema 输出”，其背后通常是约束解码（constrained decoding）。请讲讲它的原理。它能保证什么、不能保证什么？使用时要注意哪些问题？

## 考察意图

考察候选人是否理解结构化输出在解码层的实现机制（logits 屏蔽 + 语法状态机），能否说清 token 与字符不对齐的难点，以及约束解码对内容质量的潜在影响和工程限制。

## 参考答案要点

1. **原理**：把 JSON Schema、正则或上下文无关文法编译成状态机或语法解析器。每一步解码时，根据当前状态算出哪些 token 可以合法地接在后面，把其他 token 的 logits 设为负无穷，再在合法 token 中采样，并推进状态。
2. **难点**：token 与字符不对齐。一个 token 可能包含多个字符，甚至跨越结构边界（例如引号和逗号在同一个 token 中），因此需要在词表层面判断“这个 token 整体是否合法”。常见优化是预先在词表上建立“状态 → 合法 token 集合”的索引（Outlines 基于有限状态机的做法），使每步开销很小。
3. **能保证**：输出在语法上合法，并符合 schema（字段、类型、枚举、必填项），前提是 schema 在实现支持的子集内。
4. **不能保证**：内容正确。字段值仍可能是编造的；信息缺失时，必填字段会逼模型编一个值，所以 schema 要允许 `null` 或 `"unknown"`。
5. **对质量的影响**：屏蔽改变了概率分布，模型可能被迫走上低概率路径；有研究报告严格的格式约束会降低某些推理任务的表现，也有反驳认为是实验设置问题。缓解办法：推理字段放在结论字段之前，或先自由推理再转换格式。
6. **工程注意**：厂商实现通常只支持 JSON Schema 的子集；部分实现首次使用新 schema 需要编译，可能增加首请求延迟；输出被截断或模型拒答时仍需单独处理；schema 中的字段描述本身也是提示词。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 讲清 logits 屏蔽 + 语法状态推进的核心机制 | 3 |
| 2 | 指出 token 与字符不对齐的难点，或提到在词表上预建索引 | 2 |
| 3 | 区分格式保证与内容正确，并给出 schema 设计上的应对（可空、unknown） | 2 |
| 4 | 提到格式约束可能影响推理质量，并给出缓解方式（字段顺序或两阶段） | 2 |
| 5 | 提到 schema 子集限制、编译开销、截断或拒答中的至少一项 | 1 |

## 追问链

1. 如果 schema 中有一个自由文本字段，约束解码在这个字段内部还起作用吗？如何限制它的长度？
2. 约束解码和 beam search、投机解码（speculative decoding）一起使用时，可能会有什么问题？
3. 你会怎么设计实验，验证某个 schema 是否让任务准确率下降？

## 常见错误 / 减分项

- 认为约束解码是“生成后再校验、不合格就重试”
- 认为约束解码保证了内容正确
- 不知道 token 边界带来的实现难点
- 认为约束解码没有任何质量或性能代价
