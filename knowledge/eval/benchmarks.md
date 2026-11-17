---
id: eval.benchmarks
title: 常见基准
level: L2
prerequisites: [eval.llm-eval]
tags: [benchmark, leaderboard, mmlu, gpqa, gsm8k, humaneval, swe-bench, chatbot-arena, contamination, saturation, pass-at-k]
interview_weight: medium
sources:
  - id: src.paper-mmlu
  - id: src.paper-mmlu-pro
  - id: src.paper-gpqa
  - id: src.paper-hle
  - id: src.paper-gsm8k
  - id: src.paper-math-dataset
  - id: src.paper-humaneval
  - id: src.paper-livecodebench
  - id: src.paper-swe-bench
  - id: src.paper-tau-bench
  - id: src.paper-ruler
  - id: src.paper-mt-bench-judge
  - id: src.paper-chatbot-arena
  - id: src.paper-helm
  - id: src.paper-gsm1k
  - id: src.paper-rephrased-contamination
  - id: src.lm-evaluation-harness
related_questions: [q.eval.0010, q.eval.0011]
related_exercises: []
status: draft
updated: 2026-11-18
---

## TL;DR

公开基准（benchmark）是一组固定的题目加评分规则，用来在同一把尺子上比较模型的某种能力：知识、推理、代码、Agent、长上下文、对话偏好等。它们适合**初筛模型、追踪能力趋势**，但会受到**数据污染**（题目进了训练数据）、**饱和**（分数接近上限，拉不开差距）和**评测设置差异**的影响。看榜单时要问清“测的是什么、怎么测的、谁测的”；做业务决策时，要用自己的私有基准。

## 为什么需要它

- 模型发布时都会附一张基准分数表，面试和选型讨论也离不开这些名字，需要知道每个基准实际在测什么。
- 公开分数是最便宜的初筛信息，能帮你从几十个候选模型里缩小到几个。
- 但“榜单第一”和“在你的业务上最好”之间有很大距离，理解基准的局限，才能设计自己的评测（见 `eval.llm-eval`）。

## 核心原理

### 1. 主要基准家族

| 家族 | 代表 | 测什么 | 评分方式 |
|---|---|---|---|
| 知识与综合理解 | MMLU、MMLU-Pro、GPQA、Humanity's Last Exam | 多学科选择题；GPQA 是专家编写、难以直接搜索到答案的研究生级问题；HLE 面向前沿难题 | 准确率 |
| 数学推理 | GSM8K（小学应用题）、MATH（竞赛题） | 多步计算与推理 | 最终答案精确匹配 |
| 代码 | HumanEval、LiveCodeBench | 根据描述写函数，用单元测试判定 | pass@k |
| 软件工程与 Agent | SWE-bench、τ-bench | 在真实仓库中修 issue；在模拟业务环境中多轮使用工具 | 测试通过、环境最终状态（见 `eval.agent-eval`） |
| 长上下文 | RULER（及“大海捞针”类测试） | 在长输入中检索、追踪、聚合信息 | 准确率随长度的变化 |
| 对话与偏好 | MT-Bench、Chatbot Arena | 开放式回答的质量与人类偏好 | LLM 评委打分；众包两两对比后拟合排名分 |
| 综合框架 | HELM | 在多场景、多指标（准确性、校准、鲁棒性、公平性、效率等）下统一评测 | 多指标报告 |

### 2. 几个常见指标

- **准确率 / 精确匹配**：选择题和有唯一答案的题。要注意答案抽取规则：模型答对了但格式不符，也可能被判错。
- **pass@k**：生成 k 个答案，至少一个通过测试的概率。HumanEval 论文给出了从 n 个样本估计 pass@k 的无偏方法。pass@1 更接近真实使用；pass@k 衡量的是“能力上限”。
- **对战排名**：Chatbot Arena 收集匿名两两对比投票，再用 Bradley-Terry 一类模型拟合出排名分数，并给出置信区间。

### 3. 分数是怎么来的

```mermaid
flowchart LR
  D["题目集"] --> P["提示模板<br/>零样本 / 少样本 / CoT"]
  P --> M["模型 + 解码参数<br/>（Agent 基准还有 harness）"]
  M --> X["答案抽取与判分"]
  X --> S["分数 ± 不确定性"]
```

每个环节都会影响分数：提示模板、示例个数、是否允许思维链、温度、答案抽取的正则、Agent 用的脚手架（scaffold）与工具。lm-evaluation-harness 等开源框架统一了一部分设置，但不同来源的数字仍然经常不可直接比较。

## 关键细节与变体

**数据污染（contamination）**：测试题或答案出现在预训练、微调数据里，分数反映的是记忆而不是能力。

- **检测**：在训练数据上做 n-gram 重叠检查；但改写过的题目可以绕过这种检查（Yang 等人的研究展示了这一点）。
- **对照新题**：GSM1k 按 GSM8K 的风格新写了一批题，比较模型在新旧题上的差距，用来发现可能的过拟合。
- **按时间切分**：LiveCodeBench 持续收集新发布的题目，只用模型训练截止日期之后的题来评测。
- **私有或隐藏测试集**：只公开一部分，或完全由第三方持有。

**饱和（saturation）**：当头部模型都接近满分，基准就失去区分度，而剩余的错误里还混着题目本身的标注错误。MMLU-Pro 就是为了应对 MMLU 区分度下降而提出的更难、选项更多的版本；GPQA、HLE 等也是为拉开前沿模型差距而设计。基准“被做满”的周期在变短，新的难基准会不断出现。

**偏好类评测的特殊性**：人类和 LLM 评委都可能偏爱更长、格式更丰富、语气更自信的回答（评委偏差见 `eval.llm-as-judge`）。公开投票平台的排名也可能被针对性地优化。偏好排名反映的是“这批用户在这类问题上的喜好”，不等于事实正确性或任务完成率。

**长上下文的“标称长度”与“有效长度”**：模型声称支持很长的上下文，不代表在这个长度上仍能可靠地使用信息。RULER 用多种合成任务考察有效长度，比单一的“大海捞针”更严格。

## 工程实践与权衡

**批判地读榜单**，至少问这几件事：

1. **测的是什么能力**，和我的任务有多相关？选择题知识测验不等于开放式写作或工具调用能力。
2. **设置是否一致**：少样本数量、是否用 CoT、采样次数、Agent 脚手架是否相同？自报分数和第三方复现分数要分开看。
3. **差距是否显著**：题目数量有限时，一两个百分点可能在噪声范围内，要看置信区间或多次运行的方差。
4. **有没有污染和饱和风险**：基准发布时间与模型训练截止时间的关系；是否接近天花板。
5. **代价**：达到这个分数用了多少推理 token、多少次采样、多长时间。

**构建私有基准**：

- 从真实业务流量和线上失败案例中取题，覆盖主要场景和难例切片；
- 写清每道题的判分规则（精确匹配、单元测试、断言或 rubric 评委）；
- 测试集不进任何训练或提示示例，访问受控，带版本号；
- 定期补充新题、淘汰已饱和的题，防止团队对固定题目“调参过拟合”；
- 在相同设置下比较候选模型，同时记录成本和延迟（方法论见 `eval.llm-eval`）。

## 常见误区

- **“榜单分数高就适合我的业务”**：任务分布、提示方式和评分标准都不同。
- **“不同来源的分数可以直接比较”**：设置不同的数字往往不可比。
- **“n-gram 去重就能排除污染”**：改写后的题目可以绕过。
- **“Arena 排名第一就是最准确的模型”**：偏好排名受风格和长度影响，不直接衡量正确性。
- **“pass@10 很高，说明一次就能写对”**：真实使用通常更接近 pass@1。
- **把基准分数的小幅差异当成显著提升**：不看方差就下结论。

## 面试视角

- 高频问法：“常见的 LLM 基准有哪些？分别测什么？你怎么看待公开榜单？”（→ `q.eval.0010`）
- 高频问法：“一个模型公开榜单分数很高，接到业务里效果却很差，可能是什么原因？你会怎么评估？”（→ `q.eval.0011`）
- 回答框架：**按能力家族列代表基准与评分方式 → 分数的生成链路（提示、解码、判分、脚手架）→ 三大问题（污染、饱和、设置差异）→ 读榜清单 → 私有基准的构建与维护**。算法岗会追问污染检测和 pass@k 估计，应用岗更看重私有评测落地。

## 动手

暂无实验。可以用 lm-evaluation-harness 在一个小模型上跑同一个基准两次：一次零样本、一次少样本，对比分数差异，体会“评测设置”对结果的影响。

## 参考来源

- [MMLU](https://arxiv.org/abs/2009.03300) — `src.paper-mmlu`；[MMLU-Pro](https://arxiv.org/abs/2406.01574) — `src.paper-mmlu-pro`；[GPQA](https://arxiv.org/abs/2311.12022) — `src.paper-gpqa`；[Humanity's Last Exam](https://arxiv.org/abs/2501.14249) — `src.paper-hle`
- [GSM8K（Training Verifiers to Solve Math Word Problems）](https://arxiv.org/abs/2110.14168) — `src.paper-gsm8k`；[MATH](https://arxiv.org/abs/2103.03874) — `src.paper-math-dataset`
- [HumanEval（Evaluating Large Language Models Trained on Code）](https://arxiv.org/abs/2107.03374) — `src.paper-humaneval`（pass@k 无偏估计）；[LiveCodeBench](https://arxiv.org/abs/2403.07974) — `src.paper-livecodebench`
- [SWE-bench](https://arxiv.org/abs/2310.06770) — `src.paper-swe-bench`；[τ-bench](https://arxiv.org/abs/2406.12045) — `src.paper-tau-bench`
- [RULER](https://arxiv.org/abs/2404.06654) — `src.paper-ruler`（长上下文有效长度）
- [Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena](https://arxiv.org/abs/2306.05685) — `src.paper-mt-bench-judge`；[Chatbot Arena](https://arxiv.org/abs/2403.04132) — `src.paper-chatbot-arena`
- [HELM](https://arxiv.org/abs/2211.09110) — `src.paper-helm`（多场景多指标评测）
- [A Careful Examination of LLM Performance on Grade School Arithmetic（GSM1k）](https://arxiv.org/abs/2405.00332) — `src.paper-gsm1k`；[Rethinking Benchmark and Contamination with Rephrased Samples](https://arxiv.org/abs/2311.04850) — `src.paper-rephrased-contamination`（数据污染）
- [lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness) — `src.lm-evaluation-harness`
