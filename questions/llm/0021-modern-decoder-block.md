---
id: q.llm.0021
title: 现代 Decoder Block 相对原始 Transformer 的改进
topics: [llm.architecture, basics.transformer]
type: concept
difficulty: 3
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: high
time_min: 8
sources:
  - id: src.paper-llama
  - id: src.paper-rmsnorm
  - id: src.paper-glu-variants
  - id: src.paper-rope
  - id: src.paper-gqa
  - id: src.paper-pre-ln
status: draft
updated: 2026-11-18
---

## 题目

以 Llama 一类开源模型为例，它们的 Decoder Block 相对 2017 年的原始 Transformer 做了哪些改动？请逐个说明每个改动解决了什么问题。

## 考察意图

考察候选人对现代 LLM “共识配置”的掌握，以及能否把每个设计和训练稳定性、推理效率联系起来，而不是背名词。

## 参考答案要点

1. **Pre-Norm**：归一化移到子层之前，残差主干保持恒等通路，深层训练更稳定、对学习率预热不敏感。
2. **RMSNorm**：只按均方根缩放，不减均值、通常无偏置；计算更省，效果在实践中与 LayerNorm 相当。
3. **SwiGLU FFN**：`(Swish(xW₁) ⊙ xV)W₂`，门控结构通常带来更好的效果；多了一个矩阵，为保持参数量把中间维度从 4d 缩到约 (2/3)·4d。
4. **RoPE**：替代绝对位置嵌入，在每层对 Q、K 旋转，使注意力分数只依赖相对位置；也是长上下文扩展方法的基础。
5. **GQA（或 MQA）**：多个查询头共享一组 K、V，KV Cache 按 KV 头数比例缩小，降低推理显存与带宽，质量接近 MHA。
6. **其他常见差异**：去掉线性层偏置、不使用 dropout 等（各模型不同），能说出属于加分项。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | Pre-Norm 与 RMSNorm：改了什么、为什么 | 2 |
| 2 | SwiGLU 的形式与中间维度缩放 | 2 |
| 3 | RoPE 的相对位置性质及与长上下文的关系 | 2 |
| 4 | GQA/MQA 的结构及其对 KV Cache 的影响 | 3 |
| 5 | 表述准确，能区分“训练稳定性收益”和“推理效率收益” | 1 |

## 追问链

1. 一个 32 个查询头、8 个 KV 头的 GQA 模型，KV Cache 是同规模 MHA 的几分之一？
2. Pre-Norm 有什么潜在缺点？为什么有些模型又加了额外的归一化（如对 Q、K 归一化）？
3. 如果把一个 MHA 模型改成 GQA，不重新预训练能做吗？

## 常见错误 / 减分项

- 认为 GQA 主要是为了提升训练效果或减少计算量，说不出它对 KV Cache 的作用
- 说 RoPE 是加在输入嵌入上的
- 把 RMSNorm 描述成 LayerNorm 的同义词
