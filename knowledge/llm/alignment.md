---
id: llm.alignment
title: 对齐（RLHF、DPO 等）
level: L3
prerequisites: [llm.sft]
tags: [alignment, rlhf, reward-model, ppo, kl-penalty, dpo, preference-optimization, reward-hacking, constitutional-ai, rlaif]
interview_weight: high
sources:
  - id: src.paper-instructgpt
  - id: src.paper-deep-rl-human-preferences
  - id: src.paper-learning-to-summarize
  - id: src.paper-ppo
  - id: src.paper-dpo
  - id: src.paper-ipo
  - id: src.paper-kto
  - id: src.paper-orpo
  - id: src.paper-simpo
  - id: src.paper-deepseekmath-grpo
  - id: src.paper-rm-overoptimization
  - id: src.paper-hh-rlhf
  - id: src.paper-constitutional-ai
  - id: src.paper-rlaif
  - id: src.paper-rlhf-open-problems
  - id: src.lilianweng-reward-hacking
  - id: src.hf-blog-rlhf
related_questions: [q.llm.0023, q.llm.0024, q.llm.0025, q.llm.0026]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

对齐（alignment）在这里指后训练中让模型的行为符合人类偏好与价值约束的一组方法。经典路线是 **RLHF**：先用人类偏好数据训练**奖励模型（reward model，RM）**，再用 **PPO** 等强化学习算法最大化奖励，同时用 **KL 惩罚**约束模型不要偏离参考模型太远。**DPO** 等直接偏好优化方法证明了可以绕过显式奖励模型和 RL，直接在偏好对上做类似分类的训练。核心风险是**奖励黑客（reward hacking）**：优化的是代理指标，而不是真正的意图。

## 为什么需要它

SFT 只告诉模型“好答案长什么样”（见 `llm.sft`），但很多目标难以写成示范：怎样算“更有帮助”、什么时候该拒绝、语气是否得体。人类**比较**两个回答往往比**写出**完美回答更容易、更一致。偏好学习利用的正是这种比较信号，还能让模型从自己生成的回答中学习，而不仅仅模仿示范。

## 核心原理

### RLHF 三阶段

```mermaid
flowchart LR
  S["SFT 模型 π_SFT"] --> G["对同一提示采样多个回答"]
  G --> H["人类标注偏好<br/>y_w ≻ y_l"]
  H --> RM["训练奖励模型 r_φ"]
  S --> PPO["PPO 优化策略 π_θ<br/>奖励 r_φ − β·KL(π_θ ‖ π_ref)"]
  RM --> PPO
  PPO --> OUT["对齐后的模型"]
```

1. **SFT**：得到一个会遵循指令的起点，同时作为参考模型 `π_ref`。
2. **奖励模型**：通常由 SFT 模型去掉输出头、接一个标量头得到。用 Bradley-Terry 模型拟合偏好对：`L_RM = −log σ(r(x, y_w) − r(x, y_l))`。
3. **RL 优化**：目标是 `max E[r_φ(x, y)] − β·KL(π_θ(·|x) ‖ π_ref(·|x))`。实践中 KL 项常按 token 计算并并入奖励。PPO 用裁剪的重要性比率限制每次更新的幅度，并训练一个价值网络（critic）估计优势。

KL 惩罚的作用：防止策略钻奖励模型的空子、保持语言流畅与多样性、避免远离奖励模型见过的数据分布。β 越大越保守，越小越容易奖励黑客。

PPO 版 RLHF 训练时通常要同时维护**策略、参考模型、奖励模型、价值模型**四个大模型，在线采样，超参敏感，工程成本高——这是后来各种简化方法的动机。

### DPO：把 RL 换成分类损失

推导直觉（三步）：

1. 带 KL 约束的奖励最大化有闭式最优解：`π*(y|x) = π_ref(y|x) · exp(r(x,y)/β) / Z(x)`。
2. 反解出奖励：`r(x,y) = β·log[π*(y|x)/π_ref(y|x)] + β·log Z(x)`。也就是说，**策略本身隐式定义了一个奖励**。
3. 代入 Bradley-Terry，两个回答的奖励相减时 `Z(x)` 抵消，得到只依赖策略和参考模型的损失：

```text
L_DPO = −log σ( β·log[π_θ(y_w|x)/π_ref(y_w|x)] − β·log[π_θ(y_l|x)/π_ref(y_l|x)] )
```

直观理解：相对于参考模型，提高好回答的概率、降低差回答的概率，β 控制偏离程度。训练只需要策略和冻结的参考模型，没有采样、没有价值网络，像监督学习一样稳定。

## 关键细节与变体

- **偏好优化家族**（只列思路）：IPO 针对 DPO 在偏好近乎确定时容易过拟合的问题，改用有界的平方损失；KTO 只需要“好/坏”的单条标注而不需要成对数据；ORPO 把偏好项并入 SFT 损失，不需要参考模型；SimPO 用长度归一化的对数概率作为隐式奖励，也去掉参考模型。各方法在不同数据和规模上的优劣并无统一结论。
- **在线 vs 离线**：DPO 用固定的离线偏好数据；PPO 在线采样当前策略的回答。离线方法简单，但数据分布与当前策略不匹配；实践中常做“迭代式 DPO”，用新模型重新采样、打分、再训练。
- **GRPO**：DeepSeekMath 提出，对同一提示采样一组回答，用组内奖励的相对值（减均值、除标准差）作为优势，去掉价值网络，省显存。它在推理模型的 RL 中被广泛使用（见 `llm.reasoning-models`）。
- **奖励模型过优化**：Gao 等人用一个“金标准”奖励模型做实验，发现随着对代理奖励模型的优化加深（用与初始策略的 KL 距离衡量），金标准分数先升后降，且这一规律可以用缩放定律拟合。
- **Constitutional AI / RLAIF**：用一组书面原则（constitution）让模型自我批评并修改回答，再用修改后的回答做 SFT；之后让 AI 按原则比较回答、产生偏好标签，训练偏好模型做 RL，即 RLAIF（来自 AI 反馈的强化学习）。后续研究在其实验的摘要、对话等任务上报告 RLAIF 能达到与 RLHF 相当的效果。好处是降低人工标注成本、原则可读可改；代价是会继承标注模型的偏差。
- **有用性与无害性的张力**：Anthropic 的 HH 研究观察到两者之间存在权衡：过度强调无害会导致**过度拒答（over-refusal）**，过度强调有用可能顺从有害请求。InstructGPT 还报告了“对齐税（alignment tax）”：RLHF 后部分公开 NLP 基准退步，可通过混入预训练梯度（PPO-ptx）缓解。

## 工程实践与权衡

| 方案 | 适用 | 代价 |
|---|---|---|
| PPO 类 RLHF | 有可靠奖励信号，追求在线探索与上限 | 四模型显存、采样慢、超参敏感 |
| DPO 类 | 已有偏好对数据，想要稳定、便宜的对齐 | 受离线数据分布限制；可能过拟合或让回答变长 |
| GRPO / RLOO 类 | 奖励可程序化验证（数学、代码） | 需要较大采样量 |
| RLAIF / 宪法式方法 | 人工标注贵，规则能写清楚 | 继承 AI 标注者偏差，需人工抽检 |

落地要点：

- **偏好数据质量**：标注指南要明确（有用、真实、无害的优先级），监控标注一致性；位置偏差、长度偏差会直接被奖励模型学走。
- **监控奖励黑客**：同时看奖励分、KL、回答长度、拒答率，并定期做人工或独立评测；奖励上升而人工评测下降是典型信号。
- **长度偏差**：奖励模型和 DPO 都容易偏好更长的回答。可以做长度控制的评测、在奖励中加入长度惩罚，或用长度归一化的方法。
- **安全回归**：对齐后要同时评测有害请求的拒答率和正常请求的误拒率。

## 常见误区

- **“DPO 没有奖励模型，所以不会奖励黑客”**：DPO 仍在优化一个隐式奖励，同样可能过拟合偏好数据中的偏差（如长度）。
- **“KL 惩罚只是正则项，可有可无”**：去掉或调得过小时，策略很快找到奖励模型的漏洞，输出可能退化。
- **“RLHF 教会了模型新知识”**：对齐主要调整行为分布；知识主要来自预训练。
- **“RLAIF 不需要人”**：原则仍要人写，结果仍要人评估。
- **“越安全越好”**：过度拒答本身是质量问题，会损害有用性。

## 面试视角

- 高频问法：“讲一下 RLHF 的完整流程。奖励模型怎么训？PPO 里的 KL 惩罚是干什么的？”（→ `q.llm.0023`）
- 高频问法：“DPO 是怎么推出来的？和 PPO 相比有什么优缺点？”（→ `q.llm.0024`）
- 场景题：“RL 训练中奖励分一路上涨，但人工评测变差、回答越来越长，怎么排查？”（→ `q.llm.0025`）
- 场景题：“上线后用户抱怨模型动不动就拒答，同时安全团队又不允许放松，怎么做？”（→ `q.llm.0026`）
- 回答框架：**为什么需要偏好信号 → RLHF 三阶段与目标函数 → DPO 推导三步 → 方法族与在线/离线权衡 → 风险（奖励黑客、长度偏差、对齐税、过度拒答）与监控**。

## 动手

暂无实验。建议用 Hugging Face TRL 库在一个小模型上分别跑一次 DPO 训练，记录训练过程中好/坏回答的隐式奖励差与平均回答长度的变化，体会 β 的作用。

## 参考来源

- [Training language models to follow instructions with human feedback](https://arxiv.org/abs/2203.02155) — `src.paper-instructgpt`（SFT → RM → PPO 流程、PPO-ptx、对齐税）
- [Deep Reinforcement Learning from Human Preferences](https://arxiv.org/abs/1706.03741) — `src.paper-deep-rl-human-preferences`（从人类比较中学习奖励）
- [Learning to Summarize from Human Feedback](https://arxiv.org/abs/2009.01325) — `src.paper-learning-to-summarize`（语言模型上的 RLHF 与 KL 约束）
- [Proximal Policy Optimization Algorithms](https://arxiv.org/abs/1707.06347) — `src.paper-ppo`
- [Direct Preference Optimization](https://arxiv.org/abs/2305.18290) — `src.paper-dpo`
- [A General Theoretical Paradigm to Understand Learning from Human Preferences](https://arxiv.org/abs/2310.12036) — `src.paper-ipo`（IPO）
- [KTO](https://arxiv.org/abs/2402.01306) — `src.paper-kto`
- [ORPO](https://arxiv.org/abs/2403.07691) — `src.paper-orpo`
- [SimPO](https://arxiv.org/abs/2405.14734) — `src.paper-simpo`
- [DeepSeekMath](https://arxiv.org/abs/2402.03300) — `src.paper-deepseekmath-grpo`（GRPO）
- [Scaling Laws for Reward Model Overoptimization](https://arxiv.org/abs/2210.10760) — `src.paper-rm-overoptimization`
- [Training a Helpful and Harmless Assistant with RLHF](https://arxiv.org/abs/2204.05862) — `src.paper-hh-rlhf`（有用性与无害性的权衡）
- [Constitutional AI: Harmlessness from AI Feedback](https://arxiv.org/abs/2212.08073) — `src.paper-constitutional-ai`
- [RLAIF vs. RLHF](https://arxiv.org/abs/2309.00267) — `src.paper-rlaif`
- [Open Problems and Fundamental Limitations of RLHF](https://arxiv.org/abs/2307.15217) — `src.paper-rlhf-open-problems`（RLHF 局限性综述）
- [Reward Hacking in Reinforcement Learning](https://lilianweng.github.io/posts/2024-11-28-reward-hacking/) — `src.lilianweng-reward-hacking`
- [Illustrating RLHF](https://huggingface.co/blog/rlhf) — `src.hf-blog-rlhf`（入门图解）
