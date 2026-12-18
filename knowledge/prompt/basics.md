---
id: prompt.basics
title: 提示词基础
level: L1
prerequisites: []
tags: [prompt-engineering, system-prompt, few-shot, in-context-learning, prompt-template]
interview_weight: high
sources:
  - id: src.anthropic-courses
    path: prompt_engineering_interactive_tutorial
  - id: src.prompt-engineering-guide
    path: pages/introduction
  - id: src.lilianweng-prompt-engineering
  - id: src.paper-gpt3
  - id: src.paper-prompt-report
related_questions: [q.prompt.0001, q.prompt.0002, q.prompt.0003]
related_exercises: []
status: reviewed
updated: 2026-11-17
---

## TL;DR

提示词（prompt）是一次调用时送进模型的**全部输入**：系统提示、用户消息、示例、资料和历史消息。提示词工程（prompt engineering）就是设计这份输入，让模型**稳定地**产出符合预期的结果。它不修改模型权重，迭代成本最低，因此通常是改进 LLM 应用时最先尝试的手段，排在 RAG 和微调之前。

## 为什么需要它

- **模型只能看到你给它的东西**：它不知道你的业务背景、读者是谁、输出要交给哪段代码处理。信息缺失时，模型会用“最常见的情况”去补，结果就是答非所问或格式飘忽。
- **同一个模型，提示词不同，表现差异很大**：措辞含糊、指令冲突、示例带偏，都会直接反映在输出上。
- **最便宜的杠杆**：改提示词只需几分钟，不需要标注数据或训练，也容易回滚。先把提示词做好，才能判断问题是否真的需要 RAG（缺知识）或微调（缺能力、要压成本）。

## 核心原理

经过指令微调的对话模型会把输入看作带角色的消息序列，并在此基础上续写 assistant 的回复：

- **system**：长期有效的设定，包括身份、任务边界、规则和输出格式。模型被训练得更重视它，但这只是训练习惯，**不是安全边界**（见 `prompt.injection`）。
- **user**：本轮任务和输入数据。
- **assistant**：模型的输出。多轮对话中，历史回复也会成为后续输入。

一份结构清晰的提示词通常包含以下要素（不必全部都有）：

| 要素 | 作用 | 例子 |
|---|---|---|
| 角色 / 受众 | 设定语气、专业深度 | “你是资深 SRE，读者是新入职的后端工程师” |
| 任务指令 | 说清要做什么、成功标准是什么 | “把以下告警归类，并给出排查第一步” |
| 背景 / 资料 | 补齐模型不知道的信息 | 业务规则、检索到的文档 |
| 输入数据 | 本次要处理的内容 | 用户的工单原文 |
| 输出格式 | 让下游可以解析 | JSON 字段、Markdown 小节、字数上限 |
| 示例 | 用例子示范难以言传的模式 | 2–3 组输入输出 |
| 约束 / 兜底 | 规定边界情况的处理方式 | “资料中没有答案时回答‘不确定’” |

```text
[system]
你是电商客服质检员。任务：判断客服回复是否违规，并说明依据。
规则：
1. 只依据 <policy> 中的条款，不要自行引申。
2. 无法判断时，verdict 填 "uncertain"，不要猜测。
输出：只输出 JSON，格式为 {"verdict": "pass|violation|uncertain", "clause": "条款编号或 null", "reason": "一句话"}

<policy>{{policy_text}}</policy>

[user]
<reply>{{agent_reply}}</reply>
```

这个例子体现了几条通用原则：**指令和数据分开放**（用 XML 标签或分隔符包住变量）、**明确输出格式**、**给出兜底路径**（允许“不确定”，可以减少编造）、**说明规则来源**（只依据给定条款）。

## 关键细节与变体

- **Zero-shot 与 Few-shot**：只给指令叫 zero-shot；在提示词里放几组示范叫 few-shot，也叫上下文学习（in-context learning，GPT-3 论文系统展示了这种能力）。示例的价值在于传达“难以用语言描述的模式”，比如语气、格式和边界判断。代价是占用 token，而且模型会模仿示例的表面特征（长度、措辞、标签分布）。
- **示例怎么选**：覆盖典型情况和关键边界情况；彼此之间要有差异，避免模型只学到一种模式；格式与目标输出完全一致；分类任务注意各类别的数量平衡。示例顺序也可能影响结果，重要决策要做实验验证。示例很多时，可以按输入相似度**动态检索**出最相关的几条。
- **说明原因比堆规则更有效**：解释“为什么要这样做”（例如“输出会被语音合成朗读，所以不要用 Markdown”）能帮助模型把规则推广到没写到的情况。
- **正向表述优先**：直接说“要做什么”通常比只说“不要做什么”更可靠。
- **提示链（prompt chaining）**：把复杂任务拆成多次调用（抽取 → 分析 → 撰写），每一步的提示词更简单，也更容易单独评测和定位问题。
- **预填充（prefill）**：部分 API 允许预先写好 assistant 回复的开头（比如先写一个 `{`），用来锁定输出格式。是否支持取决于厂商和模型。
- **采样参数**：temperature 等参数决定输出的随机程度（见 `llm.decoding`）。抽取和分类类任务一般使用较低的温度。

## 工程实践与权衡

| 实践 | 说明 |
|---|---|
| 提示词即代码 | 纳入版本控制，记录改动原因；模板变量与固定文本分开管理 |
| 先有评测集再迭代 | 准备覆盖典型和边界情况的样例集，每次修改都跑回归，不要只看两三个例子 |
| 一次只改一处 | 便于把效果变化归因到具体改动 |
| 换模型要重新调 | 不同模型、不同版本对同一提示词的反应不同，升级模型等同于一次提示词迁移 |
| 控制长度 | 提示词越长，成本和延迟越高；规则过多还会互相冲突、相互稀释 |
| 用户输入当数据处理 | 用标签包住用户输入，不要直接拼进指令句子中 |

**提示词不够用时怎么办**：缺少私有或实时知识 → RAG 或工具调用；需要大规模、低延迟地稳定执行某种格式或风格，或者提示词已经长到成本无法接受 → 考虑微调；需要精确计算或执行操作 → 交给工具或代码。

## 常见误区

- **把提示词当成咒语**：依赖“给小费”“威胁模型”等技巧。这类技巧效果不稳定，会随模型变化，不能替代清晰的任务描述。
- **越长越好**：不断叠加规则，结果规则互相矛盾，关键指令反而被淹没。
- **凭感觉判断效果**：只试了几个例子就上线，没有评测集，也没有回归测试。
- **认为 system prompt 是保密或安全的**：它可能被诱导泄露，也可能被注入内容覆盖。
- **只写“不要……”**：只列禁止项，不说明期望的行为是什么。

## 面试视角

- 高频问法：
  - “一个好的提示词由哪些部分组成？你写提示词遵循哪些原则？”（→ `q.prompt.0001`）
  - “Few-shot 示例怎么选、怎么排？有什么副作用？”（→ `q.prompt.0002`）
  - “你怎么系统地迭代和管理线上提示词？”（→ `q.prompt.0003`）
- 回答框架：**定义（全部输入 + 不改权重）→ 组成要素 → 3–4 条核心原则（清晰具体、指令与数据分离、明确格式、示例、兜底）→ 工程化（评测集、版本、回归）→ 提示词的边界（何时转向 RAG、工具或微调）**

## 动手

暂无（可以自行尝试：挑一个分类任务，准备 20 条带标签的样例，比较 zero-shot、加格式约束、加 3 个示例三个版本的准确率和解析成功率）

## 参考来源

- [Anthropic Courses：Prompt Engineering Interactive Tutorial](https://github.com/anthropics/courses) — `src.anthropic-courses`（清晰直接、角色、指令与数据分离、输出格式、示例、减少幻觉等章节）
- [Prompt Engineering Guide（DAIR.AI）](https://github.com/dair-ai/Prompt-Engineering-Guide) — `src.prompt-engineering-guide`（提示词要素与通用技巧）
- [Prompt Engineering（Lilian Weng）](https://lilianweng.github.io/posts/2023-03-15-prompt-engineering/) — `src.lilianweng-prompt-engineering`（few-shot 示例选择与排序的相关研究综述）
- [Language Models are Few-Shot Learners](https://arxiv.org/abs/2005.14165) — `src.paper-gpt3`（上下文学习与 zero/few-shot 设定）
- [The Prompt Report](https://arxiv.org/abs/2406.06608) — `src.paper-prompt-report`（提示技术的系统分类）
