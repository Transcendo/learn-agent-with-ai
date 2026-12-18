---
id: agent.reflection
title: 反思与自我纠错
level: L2
prerequisites: [agent.loop]
tags: [reflection, self-correction, reflexion, self-refine, critic, evaluator-optimizer]
interview_weight: medium
sources:
  - id: src.paper-reflexion
  - id: src.paper-self-refine
  - id: src.paper-critic
  - id: src.paper-llm-cannot-self-correct
  - id: src.anthropic-building-effective-agents
    anchor: "Workflow: Evaluator-optimizer"
  - id: src.lilianweng-agent
    anchor: Self-Reflection
  - id: src.hello-agents
    path: docs/chapter4
    anchor: 4.4 Reflection
related_questions: [q.agent.0014, q.agent.0015]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

**反思（Reflection）** 指让 Agent 检查自己的输出或执行轨迹，找出问题并据此修正。代表方法有两类：**Self-Refine** 在同一次任务内反复“生成 → 反馈 → 改写”；**Reflexion** 在任务失败后写下文字形式的反思，存入记忆，供下一次尝试参考。关键结论是：**有外部反馈信号（测试、工具核查、环境结果）时，反思最有效**；只靠模型自己检查，效果并不稳定。

## 为什么需要它

- 模型的第一次输出不一定是最好的，多步执行的 Agent 更会不断犯错，需要能从错误中恢复。
- 传统强化学习通过更新权重从试错中学习，需要大量样本和训练成本。Reflexion 的思路是**用语言反馈代替权重更新**：把“哪里错了、下次怎么做”写成文字，放进下一次尝试的上下文。
- 很多任务天然带有反馈信号（单元测试、编译器、查询结果），反思机制可以把这些信号转化为改进行动。

## 核心原理

### 三种代表形态

1. **Self-Refine**：同一个模型轮流担任生成者、反馈者和改写者，迭代到满足停止条件为止。不需要额外的训练、标注数据或外部环境，改进对象是**单个输出**。
2. **Reflexion**：包含三个角色：
   - **执行者（Actor）**：完成一次尝试，可以是 ReAct 或 CoT 智能体；
   - **评估者（Evaluator）**：判断成败或打分，可以用规则、精确匹配、LLM 评判，编程任务中还可以用测试；
   - **自我反思（Self-Reflection）**：把失败轨迹和评估结果总结成文字教训，存入情景记忆（episodic memory），下一次尝试时放进上下文。

   它跨多次尝试（trial）学习，**不更新模型权重**。
3. **借助工具核查（CRITIC）**：模型先给出初稿，再调用外部工具（用搜索引擎核对事实、用代码解释器运行代码）检查，然后根据核查结果修改。论文特别强调外部反馈的重要性。

```mermaid
flowchart LR
  T["任务"] --> A["Actor：执行一次尝试"]
  A --> E["Evaluator：成功？得分？"]
  E -->|"成功"| D["结束"]
  E -->|"失败"| S["Self-Reflection：错在哪、下次怎么改"]
  S --> M["反思记忆（跨尝试保留）"]
  M --> A
```

一个 Reflexion 风格的编程 Agent：

```python
reflections, best = [], None
for trial in range(MAX_TRIALS):
    code = actor(task, reflections)                   # 之前的教训放进上下文
    passed, report = run_tests(code)                  # 外部信号：测试结果
    best = pick_better(best, code, report)
    if passed:
        return code
    reflections.append(reflect(task, code, report))   # 写“失败原因 + 下次具体怎么改”
    reflections = reflections[-3:]                    # 只保留最近几条，控制上下文长度
return best                                           # 返回最好的一版，而不是最后一版
```

### 自我纠错的边界

Huang 等（2023）专门研究了**内在自我纠错（intrinsic self-correction）**，也就是在没有任何外部反馈的情况下，让模型自己检查和修改答案。结论是：在推理任务上，模型很难可靠地纠正自己，修改之后表现有时反而下降，会把原本正确的答案改错。论文还指出，一些早期研究中报告的提升，依赖了用正确答案（oracle）来决定何时停止修正。

| 反馈来源 | 例子 | 可靠性 |
|---|---|---|
| 环境 / 执行结果 | 单元测试、编译器、SQL 执行结果、API 返回状态 | 高 |
| 工具核查 | 检索核对事实、计算器复算、校验引用是否存在 | 较高 |
| 独立评审 | 另一个提示或模型按 rubric 评审（LLM-as-a-Judge） | 中等，有偏差 |
| 同一模型自查 | “请检查你的答案” | 低，且不稳定 |

## 关键细节与变体

- **反思的粒度**：单步（调用工具前检查参数）、单个输出（改写答案）、整条轨迹（Reflexion）、跨任务（把经验沉淀为长期记忆或规则，见 `agent.memory`）。
- **与评估-优化 workflow 的关系**：“一个生成、一个评审、循环改进”是一种 workflow 模式，适合评价标准清晰、迭代确实能带来改进的场景（见 `agent.overview`）。
- **Reflexion 的前提**：任务可以重试，也就是环境可以重置、操作没有不可逆的副作用。已经发出的邮件不能“再试一次”。对这类任务，反思只能用于行动前的检查，或沉淀为下一次任务的经验。
- **评审与生成的分离程度**：从同一上下文自查，到独立提示，再到换一个模型评审，同源偏差逐步降低，但成本逐步增加。

## 工程实践与权衡

- **先找外部验证器**：能执行就执行，能测试就测试，能查证就查证。没有验证器时，先考虑能不能构造一个（例如检查格式、约束、引用）。
- **把评审做“硬”**：用独立的评审提示和明确的 rubric，要求评审给出具体证据，并允许“不需要修改”这个结论，避免诱导模型改动正确答案。
- **停止条件与择优**：验证通过、达到最大轮数或连续几轮没有改进时停止。记录每一版的得分，保留最好的一版。
- **选择性触发**：每轮反思至少多一次调用。对延迟敏感的场景，只在低置信度、验证失败或高风险操作时才触发。
- **反思内容要具体可执行**：“测试 X 失败，因为没有处理空输入；下次先处理边界情况”，而不是“我应该更仔细”。
- **警惕走捷径**：Agent 可能为了通过检查而修改检查本身，例如改测试而不是修代码。评估者和被评估对象之间要有权限隔离。
- **用评测说话**：在标注集上比较有无反思的效果，统计“错改对”和“对改错”的比例，再结合增加的成本和延迟决定是否保留。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：无外部验证器 + 同上下文诱导改写把对的改错 + 总取最后一版
def refine_bad(llm, task, rounds=4):
    draft = llm(task)
    for _ in range(rounds):
        # 隐患1：缺少客观信号时，“找错并改进”常诱发模型自我怀疑、改坏正确答案
        critique = llm(f"任务:{task}\n答案:{draft}\n请找出错误并改进：")
        draft = llm(f"根据批评重写：{critique}")     # 隐患2：不保留历史最优，越改越差也直接返回
    return draft

# Production Pattern：确定性外部验证优先 + 通过即停 + 择优留档 + 反思记忆限长
def refine_prod(actor, reflector, verifier, task, max_trials=3):
    reflections, best_draft, best_score = [], None, -1.0
    for _ in range(max_trials):
        draft = actor(task, reflections=reflections[-3:])        # 仅保留最近 3 条教训防上下文膨胀
        verdict = verifier(draft)                                # 只读沙箱单测 / Schema / 规则校验
        if verdict.score > best_score:                           # 始终保留得分最高版本，而非最后版本
            best_draft, best_score = draft, verdict.score
        if verdict.passed:                                       # 通过立刻终止，杜绝多余改写
            return best_draft
        lesson = reflector(task, draft, evidence=verdict.errors) # 绑定具体报错生成可执行教训
        if not lesson or lesson == "NO_CHANGE": break
        reflections.append(lesson)
    return best_draft
```

### 工程参考量级

以下为反思与自我纠错环路的典型生产量级与可推导判定公式（非特定论文跑分）：

| 维度 | 典型工程量级 / 推导公式 | 工程含义 |
|---|---|---|
| 净准确率变化门禁公式 | $\Delta A = (1 - A_0)\,p_{W\to R} - A_0\,p_{R\to W}$ | 设初稿正确率 $A_0=0.85$，无外部验证时哪怕仅 $5\%$ 对改错率（$p_{R\to W}=0.05$），也需 $p_{W\to R} > 28.3\%$ 才不亏分 |
| 调用与延迟放大系数 | Self-Refine $R$ 轮为 $1 + 2R$ 次调用；外部验证 Reflexion 为 $1$ 至 $2R$ 次 | 固定跑 3 轮无外部信号的自查会带来 `7×` 调用与延迟；带单测验证的方案在首轮通过时额外开销为 `0` |
| 有效重试上限 | 典型 `max_trials = 2–3` 轮 | 有明确测试/编译器报错时，多数可解缺陷集中在前 `1–3` 轮修复；超过 3 轮边际收益骤降且易反复打转 |
| 反思记忆窗口控制 | 保留最近 `2–3` 条，单条 `< 150` tokens | 教训需精炼为“根因 + 下次具体改动”，避免把冗长失败日志直接堆进反思记忆挤占注意力 |

## 常见误区

- 以为在提示里加一句“请检查你的答案”就能稳定提升准确率。
- 以为 Reflexion 会训练或微调模型。它只把文字反思放进上下文，不更新权重。
- 混淆 Reflexion 和 Self-Refine：前者跨尝试、依赖任务反馈信号；后者针对单个输出、主要依靠模型自身的反馈。
- 迭代没有上限，或者总是采用最后一版输出。
- 让同一个模型在同一个上下文中既当选手又当裁判，并且完全信任它的评判。

## 面试视角

- 高频问法：“Reflexion 和 Self-Refine 分别怎么工作？有什么区别？”（→ `q.agent.0014`）
- 场景题：“加了自我检查之后效果没提升、甚至变差，为什么？怎么改？”（→ `q.agent.0015`）
- 回答框架：**为什么需要反思 → 代表方法的机制（Self-Refine / Reflexion / 工具核查）→ 反馈信号的来源与可靠性 → 内在自我纠错的局限 → 工程做法（外部验证、独立评审、停止与择优、评测）**

## 动手

**15 分钟最小验证（本机纯 Python）**：挑选 10 道带边界条件单元测试的小编程题（如区间合并、版本号比较、括号合法性），编写一个简短评测脚本对比三种策略：① 单次生成；② 纯内在自查（不提供单测结果，要求模型自行检查并修改 2 轮）；③ 外部验证驱动反思（运行隔离的 `unittest`，把失败断言喂回模型，最多 3 轮且通过即停、保留最高分版本）。记录三组的最终通过率、总调用次数，以及策略②与③各自的「错改对（$W\to R$）」与「对改错（$R\to W$）」条数，实测验证纯自查的退化风险。

## 参考来源

- [Reflexion: Language Agents with Verbal Reinforcement Learning](https://arxiv.org/abs/2303.11366) — `src.paper-reflexion`（执行者 / 评估者 / 自我反思与情景记忆）
- [Self-Refine: Iterative Refinement with Self-Feedback](https://arxiv.org/abs/2303.17651) — `src.paper-self-refine`（单模型迭代反馈与改写）
- [CRITIC: Large Language Models Can Self-Correct with Tool-Interactive Critiquing](https://arxiv.org/abs/2305.11738) — `src.paper-critic`（借助工具核查，强调外部反馈）
- [Large Language Models Cannot Self-Correct Reasoning Yet](https://arxiv.org/abs/2310.01798) — `src.paper-llm-cannot-self-correct`（内在自我纠错的局限）
- [Building Effective Agents · Evaluator-optimizer](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（评估-优化 workflow 的适用条件）
- [LLM Powered Autonomous Agents · Self-Reflection](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent`（反思在 Agent 框架中的位置）
- [Hello-Agents · 第四章 4.4 Reflection](https://github.com/datawhalechina/hello-agents) — `src.hello-agents`（中文的 Reflection 实现与成本收益分析）
