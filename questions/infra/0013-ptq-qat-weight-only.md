---
id: q.infra.0013
title: PTQ 与 QAT、仅权重与权重加激活量化
topics: [infra.quantization, llm.inference-optimization]
type: concept
difficulty: 3
roles: [role.ai-infra-engineer]
interview_weight: high
time_min: 8
sources:
  - id: src.paper-llm-qat
  - id: src.paper-gptq
  - id: src.paper-smoothquant
  - id: src.paper-fp8-formats
status: draft
updated: 2026-11-18
---

## 题目

量化模型时常听到 PTQ、QAT、W4A16、W8A8 这些说法。请解释它们的含义，并说明：为什么仅权重的 4 位量化在低并发时能明显加快生成，在高并发或长输入的预填充阶段却未必有加速？

## 考察意图

考察候选人对量化基本分类的掌握，以及能否把量化收益和推理瓶颈（带宽受限 vs 算力受限）联系起来，而不是认为“位数越低越快”。

## 参考答案要点

1. **基本映射**：q = round(x / s) + z，反量化 x̂ = s × (q − z)；粒度有 per-tensor、per-channel、per-group，粒度越细精度越好、额外开销越多。
2. **PTQ**：训练后用少量校准数据确定量化参数，不重新训练，成本低，是 LLM 部署主流（GPTQ、AWQ、SmoothQuant 等）。
3. **QAT**：训练中插入伪量化让模型适应误差，反向传播用直通估计；精度通常更好，但需要训练资源和数据。
4. **W4A16（仅权重）**：权重 4 位存储，计算前反量化回 16 位计算；主要减少权重显存和读取量。
5. **W8A8（权重 + 激活）**：权重和激活都是 8 位（INT8 或 FP8），可以直接用低精度矩阵乘单元，提升算力受限场景的速度；难点是激活中的离群值。
6. **为什么收益不同**：低并发 decode 受显存带宽限制，读的权重字节减少就直接变快；高并发或 prefill 时受算力限制，W4A16 仍用 16 位计算，反量化还有额外开销，加速有限。此时 W8A8 / FP8 更合适（需要硬件支持）。
7. **其他收益**：省下的显存可以留给 KV Cache，提高并发。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 正确解释 PTQ 与 QAT 的区别和成本 | 2 |
| 2 | 正确解释 W4A16 与 W8A8 的含义，知道 W8A8 用低精度算力 | 2 |
| 3 | 用带宽受限 / 算力受限解释仅权重量化的收益差异 | 4 |
| 4 | 提到量化粒度、离群值、硬件支持或显存留给 KV 等细节之一 | 2 |

## 追问链

1. per-group 量化的组大小怎么影响精度和开销？
2. 为什么激活比权重更难量化？
3. 你的 GPU 不支持 FP8，想加速高并发场景，还有什么选择？

## 常见错误 / 减分项

- 认为位数越低一定越快
- 把 QAT 理解为“量化后再微调一下 LoRA”而说不出伪量化
- 不区分仅权重量化和权重 + 激活量化的计算方式
