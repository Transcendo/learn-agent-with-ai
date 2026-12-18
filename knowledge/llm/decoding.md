---
id: llm.decoding
title: 解码策略与采样参数
level: L1
prerequisites: [llm.tokenization]
tags: [decoding, temperature, top-p, top-k, beam-search, sampling, repetition-penalty, determinism]
interview_weight: high
sources:
  - id: src.paper-nucleus-sampling
  - id: src.hf-blog-how-to-generate
  - id: src.paper-min-p
  - id: src.paper-ctrl
  - id: src.thinking-machines-nondeterminism
related_questions: [q.llm.0003, q.llm.0004]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

LLM 每一步只输出“下一个 token 在整个词表上的分数（logits）”，**解码策略**决定从中选哪个 token：贪心、束搜索（beam search），或者按概率采样并用 temperature、top-k、top-p 等参数调整分布。这些参数在“确定、保守”和“多样、有创意”之间做权衡，直接影响输出质量、稳定性和可复现性。

## 为什么需要它

模型给出的是概率分布，而不是文本，“怎么从分布中选”本身就是一个设计问题：

- **总选概率最大的**（贪心或束搜索）：在开放式生成中容易产生重复、空洞、循环的文本。
- **从完整分布中直接采样**：长尾里大量低概率 token 累计起来概率不小，偶尔采到一个就会让文本跑偏、变得不连贯。

Holtzman 等人把这类现象称为“文本退化”，并提出 top-p（nucleus）采样：只在概率集中的“核心”里采样。不同任务需要的权衡不同：信息抽取要稳定，头脑风暴要多样，所以解码参数需要按场景设置。

## 核心原理

**自回归生成循环**：

```python
def generate(prompt_ids, T=0.7, top_k=50, top_p=0.9, max_new_tokens=256):
    ids = prompt_ids
    for _ in range(max_new_tokens):
        logits = model(ids)[-1]                    # 最后一个位置对整个词表的分数
        logits = apply_penalties(logits, ids)      # 重复惩罚等（可选）
        if T == 0:                                 # 约定：T=0 视为贪心
            next_id = argmax(logits)
        else:
            probs = softmax(logits / T)            # temperature 缩放
            probs = keep_top_k(probs, top_k)       # 只保留概率最高的 k 个
            probs = keep_top_p(probs / probs.sum(), top_p)  # 在 top-k 之后的分布上，保留累计概率达到 p 的最小集合
            next_id = sample(probs / probs.sum())  # 重新归一化后采样
        ids.append(next_id)
        if next_id == EOS or hits_stop_sequence(ids):
            break
    return ids
```

各参数的作用：

- **Temperature（温度）T**：`p_i = exp(z_i / T) / Σ_j exp(z_j / T)`。T < 1 让分布更尖锐，高概率 token 更占优；T > 1 让分布更平坦，低概率 token 更容易被采到；T → 0 时退化为贪心。它不改变 token 之间的排序，只改变分布的“尖锐程度”。
- **Top-k**：只保留概率最高的 k 个 token。缺点是 k 固定：模型很确定时 k 个里混进了不该选的，模型不确定时又可能截掉合理的选择。
- **Top-p（nucleus）**：按概率从高到低累加，保留累计概率刚达到 p 的最小集合。候选数量随模型的确定程度**自适应**变化。
- **Min-p**：只保留概率不低于 `min_p × 最高概率` 的 token，同样是按模型的置信度动态截断，在较高温度下更不容易跑偏。
- **执行顺序**：常见实现中是“惩罚 → 温度 → top-k → top-p → 重新归一化 → 采样”，但不同框架的顺序和默认值可能不同，以所用框架的文档为准。

**束搜索（beam search）**：每一步保留累计对数概率最高的 B 条候选序列，最后选最优的一条。适合翻译、语音识别等“答案相对确定”的任务；在开放式对话中容易产生平淡、重复的文本，很少使用。

## 关键细节与变体

- **重复控制**：
  - `repetition_penalty`（源自 CTRL 论文，在 Hugging Face 等框架中常见）：对已经出现过的 token 按比例降低 logits。
  - `frequency_penalty` / `presence_penalty`（常见于商用 API）：前者按出现次数扣分，后者只要出现过就扣固定分。
  - 惩罚过强会伤害本来就需要重复的内容，比如代码中的变量名和 JSON 的键名。
- **停止条件**：EOS token、自定义停止序列（stop sequences）、`max_tokens`。因为 `max_tokens` 被截断的输出通常可以从返回的结束原因（如 finish reason）中识别出来。
- **约束解码**：在每一步把不符合语法或 JSON Schema 的 token 的 logits 设为 −∞，保证输出格式合法，这是结构化输出的底层机制之一（见 `prompt.structured-output`）。`logit_bias` 是更简单的版本：手动提高或压低指定 token 的分数。
- **Logprobs**：很多接口可以返回每个 token 的对数概率，可用于估计置信度、做分类打分或检测幻觉风险。
- **Seed**：固定随机种子可以让采样过程可复现，但前提是模型、硬件、批处理等其他因素都完全相同。
- **投机解码（speculative decoding）**：用小模型起草、大模型验证，属于加速手段；按标准算法实现时不改变输出分布（见 `llm.inference-optimization`）。
- **推理模型**：截至 2026 年，部分推理模型的 API 对 temperature 等采样参数有限制或固定取值，以厂商文档为准（见 `llm.reasoning-models`）。

## 工程实践与权衡

| 场景 | 常见设置思路 |
|---|---|
| 信息抽取、分类、代码、工具调用参数 | 低温度或贪心，配合结构化输出约束；追求稳定和正确 |
| 一般问答、客服 | 较低到中等温度；保留一定自然度，同时避免跑题 |
| 创意写作、头脑风暴、生成多样化数据 | 较高温度配合 top-p 或 min-p；必要时多次采样再筛选 |
| 自洽性投票（self-consistency）、多候选再排序 | 必须有随机性（T > 0），否则多次采样结果相同，投票没有意义 |

- **一次只调一个参数**：temperature 和 top-p 都在控制多样性，一些厂商文档建议一般只调其中一个，便于归因。
- **temperature = 0 并不保证完全可复现**：GPU 上的浮点加法不满足结合律，并行归约的顺序可能随批大小、并发负载、内核实现而变化，导致 logits 出现微小差异；当前两名 token 分数非常接近时，argmax 就可能翻转，之后的生成随之分叉。对于 API，服务端的模型或部署更新也会造成差异。工程上不应依赖“逐字相同”，而是缓存结果、对关键输出做校验，评测时多次运行取统计结果；自建推理时可以研究批不变（batch-invariant）的内核实现。
- **重复、循环输出**：先检查提示词和停止序列，再适当提高温度或加入较轻的频率/重复惩罚；小模型在贪心解码下更容易陷入循环。
- **参数不是能力开关**：调参只改变“从同一分布中怎么选”，不能让模型知道它不知道的东西。

## 常见误区

- **“temperature = 0 就是完全确定的”**：见上文，数值和部署层面都可能引入差异。
- **“温度越高越有创意、越聪明”**：温度高只是随机性更大，同时错误和幻觉也会增多。
- **“设置了 top-p 就不用管 temperature”**：两者共同作用于分布；在贪心模式下 top-k、top-p 不起作用。
- **“束搜索总比采样好”**：在开放式生成中，束搜索往往更平淡、更重复。
- **“调解码参数能修复事实错误”**：事实错误来自模型知识或上下文，应该用 RAG、工具或更好的模型解决。

## 面试视角

- 高频问法：“temperature、top-k、top-p 分别是什么？它们是怎么作用在 logits 上的？”（→ `q.llm.0003`）
- 高频问法：“temperature 设成 0 为什么结果还会不一样？不同场景怎么设置解码参数？”（→ `q.llm.0004`）
- 回答框架：**logits → softmax 得到分布 → 选择方式（贪心 / 束搜索 / 采样）→ 每个参数如何改变分布（公式或直观解释）→ 按场景给出设置 → 可复现性和重复问题的工程处理**。

## 动手

暂无实验。最小练习：取一个小型开源模型，固定同一个提示词，分别用贪心、T=0.3、T=1.2、T=1.2 加 top-p=0.9 各生成 5 次，比较多样性和连贯性；再打印某一步概率最高的前 10 个 token，看温度如何改变分布形状。

## 参考来源

- [The Curious Case of Neural Text Degeneration](https://arxiv.org/abs/1904.09751) — `src.paper-nucleus-sampling`（文本退化现象与 top-p 采样）
- [How to generate text](https://huggingface.co/blog/how-to-generate) — `src.hf-blog-how-to-generate`（贪心、束搜索、top-k、top-p 的直观对比）
- [Min-p Sampling](https://arxiv.org/abs/2407.01082) — `src.paper-min-p`（按最高概率动态截断）
- [CTRL](https://arxiv.org/abs/1909.05858) — `src.paper-ctrl`（重复惩罚的常见出处）
- [Defeating Nondeterminism in LLM Inference](https://thinkingmachines.ai/blog/defeating-nondeterminism-in-llm-inference/) — `src.thinking-machines-nondeterminism`（温度为 0 时仍不可复现的原因与批不变内核）
