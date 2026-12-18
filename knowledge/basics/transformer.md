---
id: basics.transformer
title: Transformer 架构
level: L2
prerequisites: [basics.attention]
tags: [transformer, self-attention, decoder-only, positional-encoding, layernorm, ffn]
interview_weight: high
sources:
  - id: src.paper-transformer
  - id: src.illustrated-transformer
  - id: src.nanogpt
    path: model.py
  - id: src.paper-pre-ln
  - id: src.paper-rope
  - id: src.paper-gqa
  - id: src.paper-bert
  - id: src.paper-scaling-laws
related_questions: [q.basics.0004, q.basics.0005, q.basics.0012]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

Transformer 是一种以**自注意力（self-attention）**为核心的神经网络架构：每一层由“多头注意力 + 前馈网络（FFN）”组成，配合残差连接和归一化层堆叠而成。它让序列中任意两个位置直接交互，训练时所有位置可以并行计算，因此能扩展到很大规模。今天的主流 LLM 基本都是它的 **Decoder-only** 变体。

## 为什么需要它

在 Transformer 之前，序列建模主要靠 RNN / LSTM：

- **难以并行**：第 t 步依赖第 t−1 步的隐藏状态，训练时只能按时间步串行，GPU 利用率低。
- **长距离依赖弱**：相距 n 个位置的两个词，信息要经过 n 步传递，梯度容易衰减。

Transformer 用注意力取代循环：任意两个位置之间的“路径长度”是常数，整段序列的计算可以写成大矩阵乘法，非常适合 GPU。这使得“更多数据 + 更大模型”成为可行路线，也是后来大模型出现的基础。

## 核心原理

以 Decoder-only 模型为例，一次前向计算的流程是：

1. **输入嵌入**：token ID 查嵌入矩阵得到 `d_model` 维向量（见 `basics.embeddings`），并注入位置信息。
2. **N 个相同结构的 Block 堆叠**，每个 Block 包含两个子层：
   - **掩码多头自注意力**：每个位置根据与其他位置的相关性，从上下文中“取信息”。
   - **前馈网络 FFN**：对每个位置独立做非线性变换，大部分参数在这里。
   - 每个子层外面包一层**残差连接**和**归一化**（LayerNorm 或 RMSNorm）。
3. **输出层**：最后一层的向量经归一化后乘以输出矩阵（GPT-2 等模型与嵌入矩阵共享权重，也有不少模型不共享），得到词表上的 logits，再经 softmax 变成下一个 token 的概率（见 `llm.decoding`）。

**缩放点积注意力**：对输入 X 做三次线性投影得到 Q、K、V，然后

`Attention(Q, K, V) = softmax(Q·Kᵀ / √d_k + M) · V`

- Q·Kᵀ 计算每对位置的相关性分数；除以 √d_k 是因为维度越大点积的方差越大，softmax 会饱和到接近 one-hot，梯度变得很小。
- **M 是因果掩码（causal mask）**：上三角位置填 −∞，保证第 i 个位置只能看到自己和之前的位置，这样才能做“预测下一个 token”的训练。
- **多头（multi-head）**：把 d_model 拆成 h 个头，各自在不同子空间计算注意力，再拼接后经 W_O 投影回去，让模型同时关注不同类型的关系。

```mermaid
flowchart TB
  X["输入 x（每个位置一个向量）"] --> LN1["Norm"]
  LN1 --> ATT["掩码多头自注意力"]
  ATT --> ADD1(("+"))
  X --> ADD1
  ADD1 --> LN2["Norm"]
  LN2 --> FFN["FFN（升维 → 激活 → 降维）"]
  FFN --> ADD2(("+"))
  ADD1 --> ADD2
  ADD2 --> OUT["输出到下一个 Block"]
```

```python
def block(x):                          # x: [seq_len, d_model]
    x = x + causal_self_attention(norm1(x))   # Pre-Norm：先归一化再进子层
    x = x + ffn(norm2(x))
    return x

def causal_self_attention(x):
    q, k, v = x @ W_q, x @ W_k, x @ W_v       # 实际实现中会拆成 h 个头分别计算
    scores = q @ k.T / sqrt(d_k)
    scores = scores.masked_fill(future_mask, -inf)   # 看不到未来位置
    return softmax(scores, dim=-1) @ v @ W_o
```

## 关键细节与变体

- **三种结构**：
  - **Encoder-only**（如 BERT）：双向注意力，每个位置能看到全文，适合分类、抽取、生成句向量。
  - **Encoder-Decoder**（原始 Transformer、T5）：编码器读输入，解码器通过**交叉注意力（cross-attention）**读取编码结果，适合翻译、摘要等输入输出分明的任务。
  - **Decoder-only**（GPT 系列与大多数现代 LLM）：只有因果自注意力，统一用“预测下一个 token”训练，结构简单、易扩展（见 `llm.architecture`）。
- **位置编码**：自注意力本身不区分位置顺序（打乱输入顺序，输出只是跟着打乱）。因此需要位置信息：
  - 原始论文使用固定的正弦/余弦**绝对位置编码**，加在输入嵌入上；GPT-2、BERT 使用**可学习的绝对位置嵌入**。
  - **RoPE（旋转位置编码）**：在每层对 Q、K 按位置做旋转，使点积只与相对位置有关，是目前开源 LLM 的常见选择，也是很多长上下文扩展方法的基础（见 `llm.long-context`）。
- **归一化位置**：原始论文是 Post-LN（子层之后归一化）；后续研究表明 Pre-LN（子层之前归一化）训练更稳定、对学习率预热（warm-up）不那么敏感，现代 LLM 多采用 Pre-LN，并常用更轻量的 RMSNorm。
- **FFN 变体**：原始 FFN 是“线性 → ReLU → 线性”，中间维度为 d_model 的 4 倍；现代模型常用带门控的 SwiGLU 等变体。SwiGLU 有三个权重矩阵，中间维度常取约 8/3·d_model（再按硬件友好的倍数取整），使参数量与经典 FFN 大致相当。
- **注意力的 KV 头共享**：MQA / GQA 让多个查询头共享同一组 K、V，主要为了减小推理时的 KV Cache（见 `llm.inference-optimization`）。
- **参数量粗估**：经典结构每层约 12·d_model² 个参数（注意力 4·d²，FFN 8·d²），不含嵌入、偏置和归一化。可以看出 FFN 约占每层参数的三分之二。
- **计算量粗估**：设非嵌入参数量为 N，前向每个 token 约 2N 次浮点运算（每个参数一次乘加），训练（前向 + 反向）约 6N；注意力分数相关的计算每 token 约 2·层数·上下文长度·d_model，上下文长度明显小于 12·d_model 时可以忽略（Kaplan 等人的估算）。

## 工程实践与权衡

| 问题 | 原因 | 对应用工程的影响 |
|---|---|---|
| 长序列代价高 | 注意力分数矩阵是 n×n，计算量随序列长度平方增长 | 长上下文更贵更慢；FlashAttention 等实现可减少显存读写，但计算量仍是平方级 |
| 生成是串行的 | 训练时用因果掩码一次算完所有位置；推理时每步只能生成一个 token | 输出越长延迟越高；首 token 延迟主要由输入长度（prefill）决定 |
| KV Cache 占显存 | 推理时缓存历史 token 的 K、V 避免重复计算，大小约为 `2 × 层数 × KV 头数 × 头维度 × 序列长度 × batch × 每元素字节数` | 并发数和上下文长度受显存限制，是 GQA、量化、分页管理等优化的出发点 |
| 结构选型 | Encoder 模型小而快，Decoder 模型能生成 | 分类、向量化、重排序常用 Encoder 类小模型；生成任务用 Decoder-only |

## 常见误区

- **“Transformer 推理也是并行的”**：只有训练和 prefill 阶段能并行处理所有位置，逐 token 生成本质上是串行的。
- **“除以 √d_k 是为了让概率归一化”**：归一化由 softmax 完成；缩放是为了控制点积的方差，避免 softmax 饱和。
- **“参数主要在注意力里”**：经典结构中 FFN 参数约是注意力的两倍。
- **“注意力权重就是模型的解释”**：注意力权重只反映信息混合的比例，不能直接当作模型决策依据的可靠解释。
- **“位置编码都是加在输入上的”**：RoPE 作用在每一层的 Q、K 上，而不是只在输入层相加。

## 面试视角

- 高频问法：“讲一下 Transformer 的结构 / 一个 Decoder-only Block 里有什么？”（→ `q.basics.0004`）
- 高频问法：“Transformer 为什么能取代 RNN？它的代价是什么？”（→ `q.basics.0005`）
- 算法岗常见：“给定配置，估算模型的参数量和每 token 计算量，长上下文时哪部分成为主要开销？”（→ `q.basics.0012`）
- 回答框架：**一句话定位 → 输入（嵌入 + 位置）→ Block 两个子层（注意力公式、因果掩码、多头；FFN）→ 残差与归一化 → 输出 logits → 三种结构的区别 → 复杂度与推理特性（串行生成、KV Cache）**。应用岗不必推导公式，但要能把结构和“上下文长度、延迟、成本”联系起来。

## 动手

暂无实验。建议对照 nanoGPT 的 `model.py` 阅读：找到注意力里的因果掩码、Block 中残差与归一化的位置、输出层与嵌入层的权重共享，并按上面的公式手算一个小模型的参数量。

## 参考来源

- [Attention Is All You Need](https://arxiv.org/abs/1706.03762) — `src.paper-transformer`（原始架构、缩放点积注意力、正弦位置编码）
- [The Illustrated Transformer](https://jalammar.github.io/illustrated-transformer/) — `src.illustrated-transformer`（图解 Q/K/V 与多头注意力）
- [nanoGPT](https://github.com/karpathy/nanoGPT) — `src.nanogpt`（Decoder-only 的最小实现，`model.py`）
- [On Layer Normalization in the Transformer Architecture](https://arxiv.org/abs/2002.04745) — `src.paper-pre-ln`（Pre-LN 与 Post-LN）
- [RoFormer: Rotary Position Embedding](https://arxiv.org/abs/2104.09864) — `src.paper-rope`（RoPE）
- [GQA](https://arxiv.org/abs/2305.13245) — `src.paper-gqa`（分组查询注意力）
- [BERT](https://arxiv.org/abs/1810.04805) — `src.paper-bert`（Encoder-only 结构的代表）
- [Scaling Laws for Neural Language Models](https://arxiv.org/abs/2001.08361) — `src.paper-scaling-laws`（每 token 约 2N / 6N 的计算量估算）
