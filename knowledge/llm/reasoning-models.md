---
id: llm.reasoning-models
title: 推理模型与测试时计算
level: L3
prerequisites: [llm.alignment, prompt.cot]
tags: [reasoning-models, test-time-compute, long-cot, rlvr, grpo, process-reward-model, outcome-reward, distillation, overthinking]
interview_weight: high
sources:
  - id: src.paper-cot
  - id: src.paper-self-consistency
  - id: src.paper-star
  - id: src.paper-test-time-compute
  - id: src.paper-process-outcome-feedback
  - id: src.paper-lets-verify-step-by-step
  - id: src.paper-deepseekmath-grpo
  - id: src.paper-tulu3
  - id: src.paper-deepseek-r1
  - id: src.paper-overthinking
  - id: src.lilianweng-why-we-think
  - id: src.lilianweng-reward-hacking
  - id: src.claude-docs-extended-thinking
related_questions: [q.llm.0027, q.llm.0028, q.llm.0029, q.sysdesign.0014]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

推理模型（reasoning model）指在给出最终答案之前，先生成一段较长的**思考链（long chain-of-thought）**的模型。它把一部分能力提升从“训练更大的模型”转移到“推理时多花计算”，即**测试时计算（test-time compute）**。公开资料中，让模型学会长思考的关键手段是**基于可验证奖励的强化学习（RL with verifiable rewards，RLVR）**，再通过**蒸馏**把能力迁移到小模型。代价是更高的延迟和 token 成本。

## 为什么需要它

- 提示词层面的思维链（见 `prompt.cot`）已经证明“先写推理过程”能提升多步问题的准确率，但效果依赖提示，且模型不会主动检查和回溯。
- 继续扩大预训练规模的边际收益在变贵，而推理时多采样、多思考提供了另一条扩展维度。Snell 等人的研究表明，在其实验设置中，按问题难度自适应分配测试时计算，可以比单纯增大模型更有效；但对最难的问题，增加预训练算力仍更划算。
- 数学、代码等任务的答案可以自动判对错，为大规模 RL 提供了廉价、难以伪造的奖励信号。

## 核心原理

### 测试时计算的两种形态

| 形态 | 做法 | 特点 |
|---|---|---|
| 并行（广度） | 采样多个答案，用多数投票（self-consistency）、验证器或奖励模型选最优（best-of-N） | 容易实现，可与任何模型配合；需要好的选择器 |
| 串行（深度） | 单条更长的思考链：分解、尝试、自我检查、回溯、修正 | 推理模型的主要形态；模型需经过训练才能用好长思考 |

### 用 RLVR 训练长思考

```mermaid
flowchart LR
  Q["题目（带可验证答案/测试）"] --> S["策略模型采样 G 个回答<br/>思考 + 答案"]
  S --> V["规则验证器<br/>答案对错 · 格式 · 测试通过"]
  V --> A["组内相对优势<br/>(r − mean) / std"]
  A --> U["策略更新（如 GRPO）<br/>+ KL 约束"]
  U --> S
```

- **奖励**：结果正确性（数学答案匹配、代码单测通过）加格式奖励（思考放在指定标签内）。由于是规则判定，比神经网络奖励模型更难被“黑”。Tulu 3 把这类做法称为 RLVR。
- **算法**：GRPO 对同一题采样一组回答，以组内相对表现作为优势，不需要价值网络（见 `llm.alignment`）。
- **DeepSeek-R1 的公开报告**：R1-Zero 直接在基座模型上做大规模 RL，思考长度随训练增长，并出现自我验证、反思等行为，但可读性差、会混用语言；R1 在 RL 前加入少量高质量长思维链数据做“冷启动”SFT，并经过多阶段训练。报告还把 R1 生成的推理数据用于 SFT 蒸馏到多个小规模稠密模型，并指出对这些小模型而言，蒸馏比直接对其做大规模 RL 效果更好。

### 过程奖励 vs 结果奖励

- **结果奖励模型（ORM）**：只看最终答案是否正确。标注便宜，但存在**信用分配**问题：推理有错但蒙对的答案也会得到奖励。
- **过程奖励模型（PRM）**：对每一步推理打分。Uesato 等人在小学数学题上发现，两者最终答案错误率相近，但要让推理过程本身正确，需要过程监督（或学会模仿过程监督的奖励模型）；Lightman 等人在更难的 MATH 数据集上报告，用过程监督训练的奖励模型做 best-of-N 选择优于结果监督。
- **局限**：步骤级标注昂贵，“一步”的边界难定义；自动生成的过程标签有噪声；PRM 作为 RL 奖励时也可能被钻空子。DeepSeek-R1 报告中把 PRM 和蒙特卡洛树搜索列为在其大规模 RL 中没有成功的尝试。因此当前常见做法是：训练时以结果奖励为主，PRM 更多用于推理时的重排序、搜索或数据筛选。

## 关键细节与变体

- **推理能力的蒸馏**：用强推理模型生成带思考链的答案，经过正确性过滤后对小模型做 SFT。思路可追溯到 STaR（生成推理、保留答对的、再微调、循环迭代）。
- **思考的可见性**：不同产品对思考内容的呈现不同，有的返回完整思考、有的返回摘要、有的完全隐藏。思考链是否忠实反映模型真实的决策过程仍有争议（见 `prompt.cot`）。
- **思考预算**：部分 API 允许开发者设定思考 token 上限，也有的由模型自适应决定思考长度（截至 2026 年，接口形态仍在快速变化，以各厂商文档为准）。思考 token 通常按输出 token 计费。
- **过度思考（overthinking）**：研究发现这类模型在很简单的问题上也会生成大量冗余思考，浪费计算并增加延迟。
- **RL 中的奖励黑客**：例如代码任务中修改测试或特判用例，数学任务中利用答案解析器的漏洞。验证器要足够严格，并结合抽检。

## 工程实践与权衡

| 场景 | 建议 |
|---|---|
| 多步数学/逻辑、复杂代码、规划、需要权衡多个约束的分析 | 适合推理模型或开启思考 |
| 简单问答、抽取、分类、格式转换、闲聊 | 普通模型通常更快更便宜，效果接近 |
| 低延迟交互（如实时客服、补全） | 关闭思考或设小预算；首 token 延迟会显著增加 |
| Agent 多步任务 | 关键规划步骤用推理模型，简单工具调用用小模型；注意多轮间思考内容的传递规则 |

提示词方面的常见差异（经验性建议，具体以模型文档为准）：

- 不必再写“请一步步思考”，也不必规定详细的思考步骤；给出清晰的目标、约束和验收标准通常更有效。
- 少样本示例可能限制模型自己的推理方式，先尝试零样本。
- 评测时同时记录准确率、思考 token 数和端到端延迟，按“单位成本的准确率”比较方案，而不是只看准确率。

## 常见误区

- **“推理模型就是提示里加了 CoT”**：它经过专门训练（常见为 RL + 蒸馏）才能稳定地进行长思考、自我检查和回溯。
- **“思考越长越准”**：存在收益递减和过度思考；简单问题上长思考只增加成本。
- **“过程奖励一定优于结果奖励”**：取决于用途和标注质量，大规模 RL 训练中结果奖励反而更常用。
- **“能看到的思考链就是模型的真实推理”**：思考链的忠实性没有保证，不能完全当作解释或审计依据。
- **“推理模型在所有任务上都更好”**：在知识检索、风格写作等任务上未必有优势。

## 面试视角

- 高频问法：“DeepSeek-R1 这类推理模型是怎么训练出来的？什么是 RLVR？GRPO 和 PPO 有什么不同？”（→ `q.llm.0027`）
- 高频问法：“过程奖励和结果奖励各有什么优缺点？为什么大规模 RL 里多用结果奖励？”（→ `q.llm.0028`）
- 场景题：“业务想把线上助手全部换成推理模型，你怎么评估和落地？”（→ `q.llm.0029`）
- 回答框架：**测试时计算的两种形态 → 训练配方（冷启动 SFT、RLVR、GRPO、蒸馏）→ 奖励设计（结果/过程、可验证性、奖励黑客）→ 使用代价（延迟、成本、过度思考）→ 选型与提示差异**。对闭源模型的内部细节，只说公开资料能支持的部分。

## 动手

暂无实验。可以在一个小型数学题集上对比：同一模型单次回答、自洽性投票（N=5）、开启思考三种方式的准确率、token 数和延迟，画出“准确率—成本”曲线。

## 参考来源

- [Chain-of-Thought Prompting](https://arxiv.org/abs/2201.11903) — `src.paper-cot`
- [Self-Consistency](https://arxiv.org/abs/2203.11171) — `src.paper-self-consistency`（并行采样 + 多数投票）
- [STaR: Bootstrapping Reasoning With Reasoning](https://arxiv.org/abs/2203.14465) — `src.paper-star`
- [Scaling LLM Test-Time Compute Optimally](https://arxiv.org/abs/2408.03314) — `src.paper-test-time-compute`
- [Solving Math Word Problems with Process- and Outcome-Based Feedback](https://arxiv.org/abs/2211.14275) — `src.paper-process-outcome-feedback`
- [Let's Verify Step by Step](https://arxiv.org/abs/2305.20050) — `src.paper-lets-verify-step-by-step`（过程监督、PRM800K）
- [DeepSeekMath](https://arxiv.org/abs/2402.03300) — `src.paper-deepseekmath-grpo`（GRPO）
- [Tulu 3](https://arxiv.org/abs/2411.15124) — `src.paper-tulu3`（RLVR）
- [DeepSeek-R1](https://arxiv.org/abs/2501.12948) — `src.paper-deepseek-r1`（R1-Zero、冷启动、蒸馏、未成功的尝试）
- [Do NOT Think That Much for 2+3=?](https://arxiv.org/abs/2412.21187) — `src.paper-overthinking`
- [Why We Think](https://lilianweng.github.io/posts/2025-05-01-thinking/) — `src.lilianweng-why-we-think`（测试时计算综述）
- [Reward Hacking in Reinforcement Learning](https://lilianweng.github.io/posts/2024-11-28-reward-hacking/) — `src.lilianweng-reward-hacking`
- [Extended thinking（Claude Platform Docs）](https://docs.claude.com/en/docs/build-with-claude/extended-thinking) — `src.claude-docs-extended-thinking`（思考预算与计费的一个厂商实例）
