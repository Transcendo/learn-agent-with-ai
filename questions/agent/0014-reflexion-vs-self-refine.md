---
id: q.agent.0014
title: Reflexion 与 Self-Refine 的机制和区别
topics: [agent.reflection, agent.memory]
type: concept
difficulty: 3
roles: [role.agent-engineer]
interview_weight: medium
time_min: 6
sources:
  - id: src.paper-reflexion
  - id: src.paper-self-refine
status: draft
updated: 2026-11-17
---

## 题目

Reflexion 和 Self-Refine 都属于让模型“自我改进”的方法。它们分别是怎么工作的？主要区别在哪里？

## 考察意图

考察候选人是否准确理解两种代表性反思方法的机制：反馈从哪里来、作用在什么范围（单个输出还是跨多次尝试）、是否更新模型权重、需要哪些前提。

## 参考答案要点

1. **Self-Refine**：同一个模型先生成初稿，再对自己的输出给出具体反馈，然后根据反馈改写，如此迭代到满足停止条件。它不需要额外训练、额外数据或外部环境，作用是打磨单个输出。
2. **Reflexion**：
   - 执行者（Actor，可以是 ReAct 或 CoT 智能体）完成一次尝试；
   - 评估者（Evaluator）判断成败或打分，可以用规则、精确匹配、LLM 评判，编程任务中还可以用测试；
   - 失败后，自我反思模块把失败轨迹和反馈总结成文字教训，存入情景记忆，下一次尝试时放进上下文。

   论文称之为“语言强化学习（verbal reinforcement）”，整个过程不更新模型权重。
3. **主要区别**：
   - 粒度：Self-Refine 改进的是一份输出；Reflexion 跨多次完整尝试进行学习。
   - 反馈：Self-Refine 主要依靠模型自身给出的反馈；Reflexion 以任务的反馈信号（环境、测试、评估者）为基础，再生成反思。
   - 记忆：Reflexion 有显式的反思记忆；Self-Refine 只保留当前迭代的历史。
   - 前提：Reflexion 要求任务可以重试，并且有可用的评估信号。
4. **共同点与局限**：两者都不训练模型，都会增加调用次数和延迟；反馈的质量决定了效果上限，缺少外部信号时，自我纠正可能无效，甚至会变差。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 正确描述 Self-Refine 的“生成 → 反馈 → 改写”循环 | 2 |
| 2 | 正确描述 Reflexion 的执行者、评估者、自我反思和反思记忆 | 3 |
| 3 | 指出两者在作用粒度（单个输出 vs 跨尝试）和反馈来源上的区别 | 2 |
| 4 | 指出两者都不更新权重，以及 Reflexion 要求任务可以重试 | 2 |
| 5 | 提到反馈质量决定上限，缺少外部信号时效果不稳定 | 1 |

## 追问链

1. Reflexion 的反思记忆要不要限制长度？为什么？
2. 对于有副作用、不能重来的任务，Reflexion 的思路还能怎么用？
3. Reflexion 在编程任务中可以用模型自己生成的测试来评估，这样做有什么风险？
4. 如果想把一次任务中学到的教训用到以后的其他任务上，你会怎么设计？

## 常见错误 / 减分项

- 认为 Reflexion 会微调或更新模型参数
- 把两者混为一谈，说不出作用范围和反馈来源的区别
- 忽略反思所需的前提（任务可以重试、有评估信号）
