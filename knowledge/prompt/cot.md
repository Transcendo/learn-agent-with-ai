---
id: prompt.cot
title: 思维链与推理提示
level: L1
prerequisites: [prompt.basics]
tags: [chain-of-thought, cot, self-consistency, tree-of-thoughts, reasoning]
interview_weight: medium
sources:
  - id: src.paper-cot
  - id: src.paper-zero-shot-cot
  - id: src.paper-self-consistency
  - id: src.paper-least-to-most
  - id: src.paper-pal
  - id: src.paper-tree-of-thoughts
  - id: src.paper-cot-unfaithful
  - id: src.paper-cot-faithfulness
  - id: src.prompt-engineering-guide
    path: pages/techniques/cot.en.mdx
  - id: src.anthropic-courses
    path: prompt_engineering_interactive_tutorial
    anchor: 06_Precognition_Thinking_Step_by_Step
related_questions: [q.prompt.0004, q.prompt.0005]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

思维链（Chain-of-Thought，CoT）指让模型在给出最终答案之前，先写出中间推理步骤。它能明显改善多步推理任务（数学应用题、逻辑推理、多跳问答）的表现。做法有两种：在示例中示范推理过程（few-shot CoT），或者直接加一句“请一步步思考”（zero-shot CoT）。

## 为什么需要它

直接要求模型输出答案时，模型必须在很少的几个 token 内“一步到位”，中间步骤没有地方放。多步问题的每一步都依赖上一步的结果，跳步很容易出错。CoT 把中间结果写进上下文，让后续 token 可以以这些中间结果为条件继续生成。

常见的解释有两点（属于直觉解释，不是严格证明）：

- **更多计算**：自回归模型生成每个 token 的计算量大致固定。多写推理步骤，相当于给这道题分配了更多串行计算。
- **外化的工作记忆**：中间结果写在上下文里，后面的步骤可以直接“看到”并引用，不需要全部靠模型内部状态记住。

## 核心原理

**Few-shot CoT**（Wei et al., 2022）：示例中不只给出答案，还给出推理过程，模型会模仿这种“先推理后作答”的格式。原论文观察到，收益主要出现在规模足够大的模型上；小模型可能写出通顺但错误的推理。

**Zero-shot CoT**（Kojima et al., 2022）：不需要示例，在问题后面加一句类似“Let's think step by step”的触发语即可。原论文使用两阶段：先生成推理，再用第二个提示从推理中抽取最终答案。

```text
[示例]
问：仓库有 23 箱货，上午运走 9 箱，下午又运来 12 箱，现在有几箱？
答：开始有 23 箱。运走 9 箱后剩 23 - 9 = 14 箱。又运来 12 箱，变成 14 + 12 = 26 箱。答案：26

[待解问题]
问：……
答：
```

工程中常把推理和答案放进不同的标签或字段，方便程序只解析答案：

```text
先在 <thinking> 中逐步分析，再在 <answer> 中只给出最终结论。
```

**Self-consistency**（Wang et al., 2022）：用较高的温度对同一问题采样多条推理路径，然后对最终答案做多数投票。直觉是：正确答案往往可以从多条不同路径得到，而错误路径之间的答案比较分散。

```mermaid
flowchart LR
  Q["问题 + CoT 提示"] --> S1["采样路径 1 → 答案 A"]
  Q --> S2["采样路径 2 → 答案 A"]
  Q --> S3["采样路径 3 → 答案 B"]
  S1 --> V["多数投票"]
  S2 --> V
  S3 --> V
  V --> F["最终答案 A"]
```

## 关键细节与变体

- **Least-to-most**：先把问题拆成从易到难的子问题，再按顺序求解，前面子问题的答案作为后面的输入。适合需要分解的组合型问题。
- **程序辅助（PAL / Program-of-Thoughts）**：让模型把推理写成代码，由解释器执行计算。可以避免模型在算术上出错，计算部分完全可以验证。
- **Tree of Thoughts（ToT）**：把推理看成在“思路”树上搜索。每一步生成多个候选思路，由模型自我评估，再配合 BFS 或 DFS 进行扩展和回溯。适合需要试错的搜索类问题，但调用次数会成倍增加。
- **推理模型（reasoning models）**：这类模型通过训练学会在回答前自行进行较长的内部推理（见 `llm.reasoning-models`）。对它们来说，再写“请一步步思考”或者规定死推理步骤，通常收益不大。更常见的做法是给出清晰的目标、约束和评判标准；部分厂商的 API 还提供控制思考预算或推理强度的参数，具体以所用模型的文档为准。
- **忠实性（faithfulness）问题**：模型写出的推理过程**不一定**是它得出答案的真实原因。有研究在输入中加入偏置特征（例如让示例答案总是同一个选项），模型被带偏后，写出的推理却几乎从不提及这个偏置，而是在为错误答案找理由。因此 CoT 文本可以帮助调试，但不能当作可靠的解释或审计证据。
- **顺序很重要**：必须**先推理后作答**。如果让模型先给答案再解释，解释只是事后合理化，对准确率基本没有帮助（Wei et al. 的消融实验中，“先答案、后推理”的效果与直接作答相当）。结构化输出中，同样应该把推理字段放在结论字段之前（见 `prompt.structured-output`）。

## 工程实践与权衡

| 维度 | 影响与做法 |
|---|---|
| 适用任务 | 多步计算、逻辑推理、复杂规则判断收益明显；简单分类、事实查询、格式转换往往没有收益，只增加成本 |
| 延迟与成本 | 输出 token 成倍增加；self-consistency 再乘以采样次数。可以只对困难样本或低置信样本启用 |
| 解析 | 用标签或字段把推理与答案分开；只解析答案部分，并检查格式 |
| 展示给用户 | 原始推理可能冗长、含有错误中间步骤或内部信息，一般只展示结论或整理后的依据 |
| 评测 | 用评测集对比加不加 CoT 的准确率、延迟和成本，而不是默认“加了一定更好” |
| 开放式任务 | 多数投票只适用于答案可比较的任务（数值、选项）；开放式生成需要改用打分或让模型选择最一致的回答 |

## 常见误区

- **把 CoT 当万能药**：对简单任务或推理模型照搬“一步步思考”，只增加了延迟和费用。
- **把推理文本当真实解释**：直接用 CoT 向用户或审计方“证明”决策依据，忽略了忠实性问题。
- **先答案后推理**：格式写反，推理失去作用。
- **认为 self-consistency 适合所有任务**：开放式回答无法简单投票，采样成本也常被低估。
- **混淆 CoT 与 ReAct**：CoT 的推理只依赖模型自身的知识，不与外界交互；ReAct 在推理中穿插工具调用和外部观察（见 `agent.react`）。

## 面试视角

- 高频问法：
  - “什么是 CoT？为什么有效？zero-shot 和 few-shot CoT 有什么区别？”（→ `q.prompt.0004`）
  - “加了 CoT 之后准确率上升，但延迟、成本和解析都出了问题，还有人提议用 self-consistency，你怎么权衡？”（→ `q.prompt.0005`）
- 回答框架：**定义 → 为什么有效（更多计算 + 外化中间结果）→ 两种用法 → 变体（self-consistency / ToT / PAL）→ 代价与适用边界 → 忠实性 → 推理模型时代的变化**

## 动手

暂无（可以自行尝试：选 20 道多步算术应用题，比较直接作答、zero-shot CoT、self-consistency（5 次采样）三种方式的准确率与 token 用量）

## 参考来源

- [Chain-of-Thought Prompting Elicits Reasoning in Large Language Models](https://arxiv.org/abs/2201.11903) — `src.paper-cot`
- [Large Language Models are Zero-Shot Reasoners](https://arxiv.org/abs/2205.11916) — `src.paper-zero-shot-cot`
- [Self-Consistency Improves Chain of Thought Reasoning in Language Models](https://arxiv.org/abs/2203.11171) — `src.paper-self-consistency`
- [Least-to-Most Prompting](https://arxiv.org/abs/2205.10625) — `src.paper-least-to-most`
- [PAL: Program-aided Language Models](https://arxiv.org/abs/2211.10435) — `src.paper-pal`
- [Tree of Thoughts](https://arxiv.org/abs/2305.10601) — `src.paper-tree-of-thoughts`
- [Language Models Don't Always Say What They Think](https://arxiv.org/abs/2305.04388) — `src.paper-cot-unfaithful`（CoT 解释不忠实的实验）
- [Measuring Faithfulness in Chain-of-Thought Reasoning](https://arxiv.org/abs/2307.13702) — `src.paper-cot-faithfulness`
- [Prompt Engineering Guide：Chain-of-Thought](https://github.com/dair-ai/Prompt-Engineering-Guide) — `src.prompt-engineering-guide`
- [Anthropic Courses：Thinking Step by Step 章节](https://github.com/anthropics/courses) — `src.anthropic-courses`
