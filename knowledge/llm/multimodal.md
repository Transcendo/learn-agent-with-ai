---
id: llm.multimodal
title: 多模态模型
level: L2
prerequisites: [basics.transformer, basics.embeddings]
tags: [multimodal, vlm, vision-encoder, vit, clip, siglip, projector, q-former, cross-attention, early-fusion, hallucination]
interview_weight: medium
sources:
  - id: src.paper-vit
  - id: src.paper-clip
  - id: src.paper-siglip
  - id: src.paper-llava
  - id: src.paper-llava-15
  - id: src.paper-blip2
  - id: src.paper-flamingo
  - id: src.paper-chameleon
  - id: src.paper-vqvae
  - id: src.paper-qwen2-vl
  - id: src.paper-pope
related_questions: [q.llm.0033, q.llm.0034, q.llm.0035, q.sysdesign.0015]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

多模态大模型（这里主要指视觉-语言模型，Vision-Language Model，VLM）的主流做法是：用**视觉编码器**（常为 CLIP/SigLIP 预训练的 ViT）把图像变成一串向量，经**连接器（projector / connector）**映射到语言模型的嵌入空间，当作“视觉 token”与文本一起送进 LLM。训练通常分为“模态对齐”和“视觉指令微调”两个阶段。主要短板之一是**多模态幻觉**：描述图中并不存在的物体或细节。

## 为什么需要它

文本 LLM 已经具备强大的语言理解、推理和对话能力，但大量真实任务的输入是截图、文档扫描件、图表、照片和视频。与其从零训练一个多模态模型，更经济的路线是**复用**已经训练好的视觉编码器和语言模型，只学一个“翻译层”把两者接起来，再用少量多模态数据教会模型按指令看图回答。

## 核心原理

```mermaid
flowchart LR
  I["图像"] --> P["切成 patch<br/>（如 14×14 像素）"] --> V["视觉编码器 ViT<br/>（CLIP / SigLIP 预训练）"]
  V --> C["连接器<br/>线性层 / MLP / Q-Former / 重采样器"]
  C --> T["视觉 token 序列"]
  Q["文本提示"] --> E["文本 token 嵌入"]
  T --> L["LLM（Decoder-only）"]
  E --> L
  L --> O["文本回答"]
```

### 1. 视觉编码器与图像 token 化

- **ViT**：把图像切成固定大小的 patch，每个 patch 展平后线性投影成向量，加上位置嵌入，送入 Transformer 编码器。一张图因此变成一串 patch 向量。
- **token 数量**：patch 数 = (分辨率 / patch 大小)²。例如 336×336 的图、14 像素的 patch，得到 24×24 = 576 个视觉 token。分辨率越高、细节越清楚，但 token 越多，计算越贵。
- **高分辨率与动态分辨率**：把大图切成多个子图分别编码，或让编码器直接接受不同尺寸的输入（如 Qwen2-VL 的动态分辨率），再合并相邻 patch 以减少 token 数。
- **离散 token 化**：另一条路线用 VQ-VAE 一类的图像分词器把图像变成离散码本 ID，与文本 token 放在同一个词表里（早期融合，如 Chameleon），这样模型也能生成图像 token。

### 2. CLIP 式对比预训练

视觉编码器为什么“懂语义”？因为它是和文本一起训练出来的。CLIP 在大规模网络图文对上训练一个图像编码器和一个文本编码器：

```python
img = normalize(image_encoder(images))      # [B, d]
txt = normalize(text_encoder(texts))        # [B, d]
logits = img @ txt.T / temperature          # [B, B]，对角线是配对样本
labels = arange(B)
loss = (cross_entropy(logits, labels) + cross_entropy(logits.T, labels)) / 2
```

同一批次中，配对的图文互为正例，其余 B−1 个都是负例（InfoNCE 式对比损失）。训练后，图像和文本落在同一个语义空间，可以直接做零样本分类（把类别名写成“a photo of a {类别}”算相似度）和图文检索。**SigLIP** 把 softmax 换成对每一对图文独立做二分类的 sigmoid 损失，不再需要整批归一化，对批大小更友好。

### 3. 连接器设计

| 设计 | 做法 | 例子 | 特点 |
|---|---|---|---|
| 线性 / MLP 投影 | 每个视觉 token 直接投影到 LLM 嵌入维度 | LLaVA（线性）、LLaVA-1.5（两层 MLP） | 简单、信息保留完整；token 数等于 patch 数 |
| Q-Former / 可学习查询 | 一组可学习的查询向量通过交叉注意力“读”图像特征，输出固定数量的 token | BLIP-2 | 压缩 token 数；训练更复杂 |
| 重采样器 + 交叉注意力层 | 把视觉特征重采样为固定数量，再通过插入 LLM 各层的门控交叉注意力注入 | Flamingo | 不占用 LLM 输入序列长度；需要改动 LLM 结构 |
| 早期融合 | 图像离散化为 token，与文本共用一个 Transformer 从头训练 | Chameleon | 统一理解与生成；训练成本高、稳定性挑战大 |

### 4. 典型训练阶段（以 LLaVA 系列为例）

1. **模态对齐预训练**：冻结视觉编码器和 LLM，只训练连接器，数据是大量图像-描述对。目标是让视觉特征“说 LLM 的语言”。
2. **视觉指令微调**：解冻 LLM（和连接器），在多模态指令/对话数据上训练，学会按指令看图回答。LLaVA 的指令数据由纯文本 GPT-4 根据图像描述和标注框生成。
3. **可选后续阶段**：解冻视觉编码器以提升细粒度能力、加入图文交错数据、做偏好对齐以减少幻觉等。各模型的具体配方差别很大，以技术报告为准。

## 关键细节与变体

- **视频**：通常按帧采样后逐帧编码，再在时间维度上压缩 token；也有专门的时空位置编码。
- **文档与 OCR**：对分辨率极其敏感，常用切图或动态分辨率；纯文本 OCR 结果 + LLM 有时是更便宜的替代方案。
- **位置信息**：视觉 token 在 LLM 中的位置编码可以是一维顺序，也可以扩展到二维/三维（如 Qwen2-VL 的 M-RoPE）。
- **语言能力退化**：多模态训练可能削弱原有的纯文本能力，常见做法是混入纯文本指令数据。

## 工程实践与权衡

- **成本主要来自视觉 token**：一张高分辨率图可能占用上千 token。按任务选择分辨率，能缩小图片就缩小，批量场景考虑 token 压缩类连接器。
- **多模态幻觉**：表现为描述不存在的物体、数错数量、读错文字、属性张冠李戴。成因包括：语言先验过强（看到“餐桌”就“联想”出“叉子”）、分辨率不足、训练数据中的描述本身有噪声、指令数据中几乎没有“图里没有”的负例。POPE 用“图中有没有 X？”的是/否问题评测物体幻觉，并按随机、高频、共现三种方式采样负例；论文发现在视觉指令数据中高频出现或常与图中物体共现的物体更容易被幻觉。
- **缓解手段**：提高分辨率或裁剪关键区域；在数据中加入负例和“无法确定”的回答；要求模型先定位（给出框或引用区域）再回答；针对幻觉做偏好优化；业务侧对关键字段用 OCR、检测模型做交叉校验。
- **评测**：除通用基准外，要在自己的业务图片上建立评测集，单独统计幻觉率，而不是只看总体准确率。

## 常见误区

- **“多模态模型就是把图片直接喂给 LLM”**：LLM 只接收向量序列，图像要先经过编码器和连接器转换。
- **“CLIP 是生成模型”**：CLIP 是对比学习得到的双塔编码器，用于匹配和检索，本身不生成文本。
- **“视觉编码器越大、分辨率越高越好”**：token 数和延迟随之上涨，要按任务权衡。
- **“模型说得很具体就说明看清楚了”**：具体的细节也可能是语言先验编出来的，需要专门评测幻觉。
- **“只训练连接器就够了”**：第一阶段只解决对齐，指令遵循能力主要来自第二阶段的指令微调。

## 面试视角

- 高频问法：“一个典型的视觉-语言模型由哪几部分组成？连接器有哪些设计？训练分几个阶段，每阶段冻结什么？”（→ `q.llm.0033`）
- 高频问法：“CLIP 是怎么训练的？损失函数怎么写？为什么能零样本分类？”（→ `q.llm.0034`）
- 场景题：“商品图问答上线后，模型经常说出图里没有的配件，怎么分析和解决？”（→ `q.llm.0035`）
- 回答框架：**结构三件套（编码器、连接器、LLM）→ 图像如何变成 token 及其数量 → 连接器设计的权衡 → 训练阶段与冻结策略 → 幻觉的成因、评测与缓解**。模型名只作为例子，重点讲设计取舍。

## 动手

暂无实验。可以用开源 CLIP 模型对一组自己的图片做零样本分类，换几种提示模板（如“a photo of a …”）观察准确率变化；再用一个开源 VLM 对同一批图片问“图中有没有 X”，统计误答“有”的比例。

## 参考来源

- [An Image is Worth 16x16 Words (ViT)](https://arxiv.org/abs/2010.11929) — `src.paper-vit`
- [Learning Transferable Visual Models From Natural Language Supervision (CLIP)](https://arxiv.org/abs/2103.00020) — `src.paper-clip`
- [Sigmoid Loss for Language Image Pre-Training (SigLIP)](https://arxiv.org/abs/2303.15343) — `src.paper-siglip`
- [Visual Instruction Tuning (LLaVA)](https://arxiv.org/abs/2304.08485) — `src.paper-llava`（两阶段训练、GPT-4 生成指令数据）
- [Improved Baselines with Visual Instruction Tuning (LLaVA-1.5)](https://arxiv.org/abs/2310.03744) — `src.paper-llava-15`（MLP 连接器、更高分辨率）
- [BLIP-2](https://arxiv.org/abs/2301.12597) — `src.paper-blip2`（Q-Former）
- [Flamingo](https://arxiv.org/abs/2204.14198) — `src.paper-flamingo`（重采样器与门控交叉注意力）
- [Chameleon](https://arxiv.org/abs/2405.09818) — `src.paper-chameleon`（早期融合、离散图像 token）
- [Neural Discrete Representation Learning (VQ-VAE)](https://arxiv.org/abs/1711.00937) — `src.paper-vqvae`
- [Qwen2-VL](https://arxiv.org/abs/2409.12191) — `src.paper-qwen2-vl`（动态分辨率、M-RoPE）
- [Evaluating Object Hallucination in Large Vision-Language Models (POPE)](https://arxiv.org/abs/2305.10355) — `src.paper-pope`
