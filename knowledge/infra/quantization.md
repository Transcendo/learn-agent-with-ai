---
id: infra.quantization
title: 量化
level: L3
prerequisites: [basics.neural-networks]
tags: [quantization, ptq, qat, int8, int4, fp8, gptq, awq, smoothquant, kv-cache-quantization, outliers]
interview_weight: high
sources:
  - id: src.paper-llm-int8
  - id: src.paper-gptq
  - id: src.paper-awq
  - id: src.paper-smoothquant
  - id: src.paper-fp8-formats
  - id: src.paper-kivi
  - id: src.paper-llm-qat
  - id: src.paper-qlora
  - id: src.hf-transformers-quantization
  - id: src.lilianweng-inference-optimization
related_questions: [q.infra.0013, q.infra.0014, q.infra.0015]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

量化（quantization）是用更少的比特表示模型的权重、激活或 KV Cache（如从 16 位降到 8 位或 4 位），以**减少显存占用和数据搬运**，并在硬件支持时**用低精度算力加速计算**。代价是引入数值误差，可能降低模型质量。工程上的关键问题是：量化**什么**（只量化权重，还是连激活一起）、**怎么**量化（训练后量化 PTQ 还是量化感知训练 QAT）、以及**如何证明质量没有明显下降**。

## 为什么需要它

- **放得下**：权重显存约等于“参数量 × 每参数字节数”。16 位降到 4 位，权重占用约降为四分之一（还要加上缩放因子等少量开销），原本需要多卡的模型可能单卡就能放下。
- **跑得快**：解码阶段受显存带宽限制（见 `llm.inference-optimization`），权重字节数减少，每步要读的数据就少。
- **并发更高**：省下的显存可以留给 KV Cache；KV Cache 本身也可以量化，直接提升并发和可用上下文长度。

## 核心原理

### 1. 基本映射

把一组浮点数映射到低比特整数：

```text
量化：  q = clamp(round(x / s) + z, q_min, q_max)
反量化：x̂ = s × (q − z)
s：缩放因子（scale）    z：零点（zero-point）；对称量化时 z = 0
```

- **对称 vs 非对称**：对称量化围绕 0 均匀分布，简单高效；非对称多一个零点，适合分布偏向一侧的数据。
- **粒度**：一个张量共用一个 scale（per-tensor）误差最大；每个输出通道一个（per-channel）；或每一小组权重一个（per-group，例如每 64 或 128 个一组），精度更好但要额外存更多 scale。激活常用 per-token 粒度。
- **误差来源**：舍入误差和截断误差。数值范围被少数极大值（离群值，outlier）撑开时，其余大部分值只能挤在很少的几个量化级别里，误差会变大。

### 2. 量化什么

| 方案 | 示例写法 | 节省 | 加速机制 | 典型场景 |
|---|---|---|---|---|
| 仅权重（weight-only） | W4A16、W8A16 | 权重显存 | 解码时少读字节；计算前反量化回 16 位 | 低并发、显存紧张、解码受带宽限制 |
| 权重 + 激活 | W8A8（INT8 或 FP8） | 权重和激活 | 直接用低精度矩阵乘单元 | 高并发、预填充或大 batch 等算力受限场景 |
| KV Cache | KV8、更低位宽 | KV 显存 | 少读 KV，容纳更多并发和更长上下文 | 长上下文、高并发 |

仅权重量化在大 batch 或预填充时收益有限：此时瓶颈是算力，而计算仍然在 16 位进行，反量化反而是额外开销。

### 3. PTQ 与 QAT

```mermaid
flowchart LR
  M["训练好的模型"] --> P{"量化方式"}
  P -->|"PTQ"| C["少量校准数据<br/>统计范围 / 逐层求解"] --> Q1["量化模型"]
  P -->|"QAT"| T["训练中插入伪量化<br/>（前向量化，反向直通估计）"] --> Q2["量化模型"]
  Q1 --> E["质量与性能评测"]
  Q2 --> E
```

- **训练后量化（PTQ）**：不重新训练，只用少量校准数据。成本低，是 LLM 部署的主流。
- **量化感知训练（QAT）**：训练时在前向中模拟量化，让模型适应误差；舍入不可导，反向传播常用直通估计（straight-through estimator）。精度通常更好，但需要训练资源和数据。LLM-QAT 研究了用模型自己生成的数据做 QAT，以减少对原始训练数据的依赖。

## 关键细节与变体

**离群值问题**：LLM.int8() 发现，模型规模变大后，激活中会出现少数数值很大的特征维度，直接做 INT8 会严重损伤精度。它的做法是把这些离群维度拆出来用 16 位计算，其余用 INT8。这一观察也是后续很多方法的出发点。

**GPTQ（仅权重）**：逐层处理，目标是让量化后这一层的输出尽量接近原输出。它利用校准数据算出的近似二阶信息，一次量化一部分权重，并把产生的误差补偿到尚未量化的权重上。适合 3–4 位的权重量化。

**AWQ（仅权重）**：观察到少量权重通道对输出特别重要，而重要性可以从对应**激活**的幅度判断。它不保留混合精度，而是对这些通道做缩放后再量化，等价地降低它们的相对误差。不需要反向传播，对校准集的依赖较小。

**SmoothQuant（权重 + 激活）**：激活有离群值难量化，权重相对平滑好量化。它对每个输入通道引入缩放 s，把难度从激活“搬”到权重上，数学上等价：

```text
Y = X · W = (X · diag(s)⁻¹) · (diag(s) · W)
```

缩放后两边都比较好量化，从而支持 W8A8，且缩放可以离线合并进前一层，不增加推理开销。

**FP8**：8 位浮点，常见 E4M3（精度更高）和 E5M2（范围更大）两种编码。与 INT8 相比，浮点格式对分布不均匀的数值更友好。需要较新的 GPU 架构提供 FP8 矩阵乘支持，旧硬件上没有加速意义。

**KV Cache 量化**：把缓存的 K、V 存成 8 位或更低位宽。KIVI 发现 K 和 V 的分布特点不同，适合分别按通道和按 token 量化，从而做到很低的位宽。KV 量化与权重量化相互独立，可以叠加；但长上下文任务对 KV 误差可能更敏感，需要单独评测。

**与微调的关系**：QLoRA 把冻结的基座量化到 4 位来省训练显存，属于“为了训练而量化”（见 `llm.peft`）。部署 LoRA 时，基座的量化方式要与评测时一致。

## 工程实践与权衡

1. **先确定瓶颈**：显存放不下 → 先考虑仅权重量化；高并发算力受限 → W8A8 / FP8；并发或上下文受 KV 限制 → KV 量化。
2. **看硬件和引擎支持**：某种格式在你的 GPU 和推理引擎上有没有高效 kernel，决定了“理论加速”能否兑现。有些组合只省显存不加速，甚至变慢。
3. **校准数据要像线上数据**：用与业务相近的文本（语言、领域、长度）做校准，避免只用通用英文语料。
4. **质量评测要分任务**：
   - 困惑度只能做初筛，不能代表下游任务；
   - 用自己的业务评测集，并覆盖对数值误差可能更敏感的能力（多步推理、代码、长上下文、结构化输出的格式遵循）；
   - 与未量化的基线在**相同的解码参数和提示**下对比，必要时多次采样看方差；
   - 关注尾部：整体分数相近，个别切片可能明显退化（见 `eval.llm-eval`）。
5. **性能评测要用真实负载**：分别看不同并发下的 TTFT、TPOT 和吞吐，不要只看单请求的速度。
6. **可回滚**：量化模型作为一个新版本灰度上线，保留未量化版本作为回退。

## 常见误区

- **“量化一定加速”**：仅权重量化在算力受限场景可能没有加速；硬件不支持的格式只能省显存。
- **“困惑度差不多就没问题”**：下游任务，尤其是推理和长上下文，可能退化得更明显。
- **“4 位就是把每个数四舍五入到 16 个级别”**：实际效果高度依赖分组粒度、缩放和误差补偿方法。
- **“PTQ 和 QAT 只是快慢区别”**：QAT 需要训练流程和数据，成本完全不同。
- **“KV Cache 量化等于权重量化”**：两者对象、误差特性和影响的指标都不同。
- **引用别人的量化精度损失数字当结论**：不同模型、任务和实现差别很大，必须自己测。

## 面试视角

- 高频问法：“PTQ 和 QAT 有什么区别？仅权重量化和 W8A8 分别适合什么场景、为什么？”（→ `q.infra.0013`）
- 高频问法：“GPTQ、AWQ、SmoothQuant 各自解决什么问题？离群值为什么让量化变难？”（→ `q.infra.0014`）
- 高频问法：“要把线上模型换成 4 位量化版本，你怎么评估能不能上线？”（→ `q.infra.0015`）
- 回答框架：**量化公式与粒度 → 量化对象（权重 / 激活 / KV）与对应的瓶颈 → PTQ / QAT → 代表方法的核心思想 → 硬件与引擎支持 → 质量与性能评测方案**。

## 动手

暂无实验。可以按 Hugging Face Transformers 量化文档加载同一个小模型的 16 位和 4 位版本，比较显存占用、单请求生成速度，并在一个小型业务评测集上对比输出质量。

## 参考来源

- [LLM.int8()](https://arxiv.org/abs/2208.07339) — `src.paper-llm-int8`（离群特征与混合精度分解）
- [GPTQ](https://arxiv.org/abs/2210.17323) — `src.paper-gptq`（基于二阶信息的逐层权重量化）
- [AWQ](https://arxiv.org/abs/2306.00978) — `src.paper-awq`（激活感知的权重量化）
- [SmoothQuant](https://arxiv.org/abs/2211.10438) — `src.paper-smoothquant`（把激活量化难度迁移到权重）
- [FP8 Formats for Deep Learning](https://arxiv.org/abs/2209.05433) — `src.paper-fp8-formats`（E4M3 / E5M2）
- [KIVI](https://arxiv.org/abs/2402.02750) — `src.paper-kivi`（KV Cache 量化）
- [LLM-QAT](https://arxiv.org/abs/2305.17888) — `src.paper-llm-qat`（量化感知训练）
- [QLoRA](https://arxiv.org/abs/2305.14314) — `src.paper-qlora`（4 位 NF4 与微调）
- [Quantization overview（Hugging Face Transformers 文档）](https://huggingface.co/docs/transformers/main/en/quantization/overview) — `src.hf-transformers-quantization`
- [Large Transformer Model Inference Optimization](https://lilianweng.github.io/posts/2023-01-10-inference-optimization/) — `src.lilianweng-inference-optimization`（量化章节）
