---
id: q.eval.0010
title: 常见基准家族与如何看待公开榜单
topics: [eval.benchmarks]
type: concept
difficulty: 2
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: medium
time_min: 8
sources:
  - id: src.paper-mmlu
  - id: src.paper-humaneval
  - id: src.paper-swe-bench
  - id: src.paper-chatbot-arena
  - id: src.paper-ruler
  - id: src.lm-evaluation-harness
status: reviewed
updated: 2026-11-18
---

## 题目

模型发布时通常会附一张基准分数表。你能说说常见的 LLM 基准大致分成哪几类、各自测什么、怎么打分吗？你看到这样一张表时，会怎么判断这些分数的参考价值？

## 考察意图

考察候选人是否知道主流基准在测什么能力、用什么指标，以及是否具备批判地阅读榜单的意识。

## 参考答案要点

1. **知识与综合理解**：MMLU、MMLU-Pro、GPQA 等多学科选择题，用准确率。
2. **数学推理**：GSM8K、MATH，以最终答案精确匹配评分。
3. **代码**：HumanEval、LiveCodeBench，用单元测试判定，指标 pass@k；pass@1 更接近真实使用。
4. **软件工程与 Agent**：SWE-bench（真实仓库修 issue，看测试是否通过）、τ-bench（多轮工具使用，看环境最终状态）。
5. **长上下文**：RULER、大海捞针类测试，看准确率随长度的变化，区分标称长度和有效长度。
6. **对话偏好**：MT-Bench（LLM 评委打分）、Chatbot Arena（众包两两对比，拟合排名分）。
7. **读榜要问**：测的能力与我的任务是否相关；评测设置（少样本、CoT、采样次数、Agent 脚手架）是否一致；自报还是第三方复现；差距是否超过噪声；是否存在污染或饱和；达到分数的成本。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 至少说出四个家族及代表基准，并说对各自测的能力 | 4 |
| 2 | 说对至少两种评分方式（准确率、pass@k、测试通过、对战排名等） | 2 |
| 3 | 提出至少三个读榜时要问的问题（相关性、设置一致性、显著性、污染 / 饱和、成本） | 3 |
| 4 | 指出公开基准只适合初筛，业务决策需要私有评测 | 1 |

## 追问链

1. pass@1 和 pass@10 有什么区别？各自适合回答什么问题？
2. Chatbot Arena 的排名和 MMLU 分数衡量的东西有什么不同？各自可能有什么偏差？
3. 什么是基准饱和？饱和后应该怎么办？

## 常见错误 / 减分项

- 只能说出名字，说不清测什么、怎么打分
- 认为不同来源、不同设置下的分数可以直接比较
- 认为榜单第一就适合自己的业务
