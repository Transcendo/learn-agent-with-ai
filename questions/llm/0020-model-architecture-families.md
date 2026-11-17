---
id: q.llm.0020
title: 三种 Transformer 结构的区别与 Decoder-only 的流行
topics: [llm.architecture, basics.transformer]
type: concept
difficulty: 2
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: high
time_min: 6
sources:
  - id: src.paper-bert
  - id: src.paper-t5
  - id: src.paper-transformer
status: draft
updated: 2026-11-18
---

## 题目

Encoder-only、Encoder-Decoder、Decoder-only 三种 Transformer 结构有什么区别？各自适合什么任务？为什么现在的大语言模型几乎都是 Decoder-only？

## 考察意图

考察候选人能否从注意力掩码、训练目标、推理方式三个层面区分三种结构，并对“Decoder-only 成为主流”给出有依据、不绝对化的解释。

## 参考答案要点

1. **Encoder-only**（如 BERT）：双向注意力，掩码语言模型目标；每个位置看到全文，适合分类、抽取、句向量、重排序；不适合自回归生成。
2. **Encoder-Decoder**（原始 Transformer、T5）：编码器双向读输入，解码器因果自注意力 + 交叉注意力读取编码结果；适合输入输出分明的序列到序列任务（翻译、摘要）。
3. **Decoder-only**（GPT 系列等）：只有因果自注意力，统一用下一个 token 预测训练；所有任务都可以表达为“给前缀、续写后文”。
4. **Decoder-only 流行的常见解释**：目标函数统一，任何文本都能直接用于训练；结构只有一种 Block，便于扩展和工程优化；推理时 KV Cache 复用简单，多轮对话可以直接接着生成；通过提示就能完成理解和生成两类任务。T5 等工作的对比实验也表明结构优劣与目标、算力口径有关，并没有绝对结论。
5. **现实选型**：生成类任务用 Decoder-only；向量化、分类、重排序常用 Encoder 类小模型，成本和延迟更低。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 从注意力掩码（双向/因果/交叉注意力）区分三种结构 | 3 |
| 2 | 说清各自的训练目标与典型任务 | 3 |
| 3 | 给出 Decoder-only 流行的至少两条合理理由 | 3 |
| 4 | 提到 Encoder 类模型在检索、分类等场景仍有价值，或说明结论非绝对 | 1 |

## 追问链

1. 前缀语言模型（prefix LM）是什么？它和 Encoder-Decoder 有什么联系？
2. 为什么 Encoder-only 模型不方便做生成？强行用它生成会遇到什么问题？
3. RAG 系统里的向量模型和重排序模型为什么多用 Encoder 结构？

## 常见错误 / 减分项

- 把 BERT 的掩码语言模型和 GPT 的因果掩码混为一谈
- 断言“Decoder-only 在所有任务上都优于 Encoder-Decoder”
- 说 Encoder-Decoder 没有交叉注意力，或说不清交叉注意力的 Q、K、V 来自哪里
