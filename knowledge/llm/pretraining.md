---
id: llm.pretraining
title: 预训练与 Scaling Law
level: L2
prerequisites: [basics.transformer, llm.tokenization]
tags: [pretraining, next-token-prediction, scaling-law, chinchilla, data]
interview_weight: medium
sources:
  - id: src.paper-gpt3
  - id: src.paper-scaling-laws
  - id: src.paper-chinchilla
  - id: src.paper-dedup-training-data
  - id: src.paper-fineweb
  - id: src.paper-long-tail-knowledge
  - id: src.llms-from-scratch
related_questions: [q.llm.0009, q.llm.0010, q.llm.0011]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

预训练（pretraining）是在海量无标注文本上，用“预测下一个 token”的目标训练模型，让它学到语言规律和大量世界知识，得到**基座模型（base model）**。后续的指令微调、对齐都建立在它之上。Scaling Law 描述了模型效果如何随参数量、数据量和计算量变化，是决定“训多大的模型、喂多少数据”的依据。

## 为什么需要它

有标注的数据又贵又少，而互联网文本几乎取之不尽。“预测下一个 token”不需要人工标注，却迫使模型掌握语法、事实、推理模式，甚至代码。对应用工程师来说，理解预训练的意义在于：**模型知道什么、不知道什么，主要由预训练决定**。这直接影响该用 RAG 还是微调、为什么模型对冷门知识容易出错。

## 核心原理

**训练目标**：给定 token 序列 x₁…x_t，最大化下一个 token 的概率，即最小化交叉熵损失：

```text
L = − Σ_t log P(x_t | x_1, …, x_{t-1})
```

Decoder-only Transformer 配合因果掩码，可以在一次前向计算中同时对序列中每个位置做预测，训练效率很高。

**数据流水线**（往往比模型结构更影响效果）：

```mermaid
flowchart LR
  A["原始语料<br/>网页 · 书籍 · 代码 · 论文"] --> B["清洗<br/>去 HTML、语言识别"]
  B --> C["质量过滤<br/>规则 + 分类器"]
  C --> D["去重<br/>精确 + 近似"]
  D --> E["安全与隐私过滤"]
  E --> F["数据配比<br/>各来源的混合比例"]
  F --> G["分词后打包成定长序列"]
```

- **去重**：重复数据会浪费算力、增加模型背诵原文的倾向，还可能让评测集泄漏进训练集。
- **质量过滤**：同样的算力下，高质量数据能训出更好的模型。
- **配比**：代码、数学、多语言数据的比例会明显影响对应能力。

**Scaling Law 的直觉**：
- 在其他条件不受限时，损失随参数量 N、数据量 D、计算量 C 的增加，大致按幂律平稳下降。
- **算力的粗估**：训练计算量约为 `C ≈ 6·N·D` 次浮点运算（N 为参数量，D 为训练 token 数；前向约 2N、反向约 4N 每 token）。
- **计算最优（compute-optimal）**：固定算力预算时，参数和数据应该一起增长。Kaplan 等人早期的拟合建议算力增加时主要加大参数量；Chinchilla 修正为参数量和数据量大致按相同比例增长，按其拟合结果，计算最优时每个参数约对应 20 个训练 token。Chinchilla 也指出，此前不少大模型“参数多、数据少”，训练不充分，用同样的算力训练更小的模型、喂更多数据，效果反而更好。
- 实践中，为了**降低推理成本**，常常有意让小模型训练远超“计算最优”的数据量，因为模型训练一次，却要推理无数次。

## 关键细节与变体

- **基座模型 vs 指令模型**：基座模型擅长续写，不擅长遵循指令。要经过 SFT 和偏好对齐才变成对话助手（见 `llm.sft`）。
- **继续预训练（continued pretraining）**：在领域语料上接着做预训练，用来注入大量领域知识或新语言。成本远高于 SFT，并且有遗忘通用能力的风险。
- **知识的长尾**：模型对训练数据中出现次数少的事实掌握得差。这是“冷门问题更容易幻觉”的重要原因，也是 RAG 的价值所在。
- **涌现能力**：部分能力在规模较小时几乎看不到，规模变大后明显出现。是否真的“突变”，与评测指标的选择有关，存在争议。

## 工程实践与权衡

| 应用层问题 | 与预训练的关系 |
|---|---|
| 需要最新或私有知识 | 预训练数据有截止时间，也不含私有数据，所以优先用 RAG |
| 冷门领域问答幻觉多 | 长尾知识在预训练中出现得少，补检索比靠微调灌知识更可靠 |
| 选择模型规模 | 规模越大，知识越多、推理越强，但延迟和成本更高，要用评测集权衡 |
| 评测分数虚高 | 公开评测集可能已被训练数据覆盖，要用自建的私有评测集 |

## 常见误区

- **“微调可以高效地给模型灌新知识”**：通过 SFT 注入大量新事实效果有限，还可能增加幻觉。知识注入通常优先考虑 RAG 或继续预训练。
- **“参数越多一定越好”**：在固定算力下，数据不足的大模型可能不如数据充足的小模型。
- **“预训练只是把文本背下来”**：下一个 token 预测迫使模型学到可泛化的模式，并不只是记忆，但它确实也会记住部分原文。

## 面试视角

- 高频问法：“大模型预训练的目标是什么？Scaling Law 讲了什么？”（→ `q.llm.0009`）；“为什么不直接微调来让模型掌握公司知识？”（→ `q.llm.0010`）
- 算法岗常见：“给你一笔算力预算，模型训多大、喂多少数据？推理量很大时怎么调整？”（→ `q.llm.0011`）
- 回答框架：**训练目标 → 数据流水线（去重、过滤、配比）→ Scaling Law 与计算最优 → 和应用层选型的关系（RAG / 微调）**

## 动手

可以按 `src.llms-from-scratch` 的预训练章节，或 nanoGPT（`src.nanogpt`）在小数据集上训练一个字符级模型，观察训练损失和验证损失随步数的变化。

## 参考来源

- [Language Models are Few-Shot Learners（GPT-3）](https://arxiv.org/abs/2005.14165) — `src.paper-gpt3`
- [Scaling Laws for Neural Language Models](https://arxiv.org/abs/2001.08361) — `src.paper-scaling-laws`
- [Training Compute-Optimal Large Language Models（Chinchilla）](https://arxiv.org/abs/2203.15556) — `src.paper-chinchilla`
- [Deduplicating Training Data Makes Language Models Better](https://arxiv.org/abs/2107.06499) — `src.paper-dedup-training-data`
- [The FineWeb Datasets](https://arxiv.org/abs/2406.17557) — `src.paper-fineweb`
- [Large Language Models Struggle to Learn Long-Tail Knowledge](https://arxiv.org/abs/2211.08411) — `src.paper-long-tail-knowledge`
- [Build a Large Language Model From Scratch](https://github.com/rasbt/LLMs-from-scratch) — `src.llms-from-scratch`
