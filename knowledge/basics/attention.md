---
id: basics.attention
title: 注意力机制
level: L2
prerequisites: [basics.neural-networks, basics.embeddings]
tags: [attention, self-attention, cross-attention, qkv, multi-head, causal-mask, kv-cache, flash-attention]
interview_weight: high
sources:
  - id: src.paper-transformer
  - id: src.paper-bahdanau-attention
  - id: src.illustrated-transformer
  - id: src.llms-from-scratch
    path: ch03
  - id: src.paper-mqa
  - id: src.paper-gqa
  - id: src.paper-flashattention
  - id: src.paper-pagedattention
  - id: src.paper-lost-in-the-middle
related_questions: [q.basics.0008, q.basics.0009, q.basics.0011]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

注意力（attention）是一种“按相关性加权汇总信息”的机制：每个位置用自己的**查询（Query）**去和所有位置的**键（Key）**比较，得到一组权重，再用这组权重对**值（Value）**加权求和。它让模型在处理每个 token 时，动态决定从上下文的哪些位置取信息。注意力是 Transformer 的核心，也直接决定了长上下文的代价：计算量随序列长度平方增长，KV Cache 随长度线性增长。

## 为什么需要它

早期的 RNN 编码器-解码器做翻译时，要把整句话压缩成一个固定长度的向量，再交给解码器生成，句子越长信息损失越多。Bahdanau 等人（2014）让解码器在生成每个词时，对编码器所有位置的隐藏状态计算一组“对齐”权重并加权求和，模型可以按需回看源句的不同部分，长句翻译效果明显改善。

Transformer（2017）更进一步：完全去掉循环结构，用**自注意力**作为序列内部唯一的信息交互方式，任意两个位置之间一步可达，并且可以写成大矩阵乘法在 GPU 上并行计算（整体结构见 `basics.transformer`）。

对应用工程师来说，很多日常现象都可以追溯到注意力：上下文越长越贵、越慢；KV Cache 限制了并发；前缀缓存（prompt caching）要求前缀完全一致；模型对长上下文中间部分的信息利用较差。

## 核心原理

### 1. 直觉：可微的“软查找”

可以把注意力类比为查字典，但不是精确匹配一个键，而是：

- 用查询 q 和每个键 k 计算相似度；
- 用 softmax 把相似度变成和为 1 的权重；
- 按权重把对应的值 v 混合起来作为输出。

因为每一步都可微，模型可以通过训练学会“该看哪里”。

### 2. Q、K、V 从哪里来

对每个位置的输入向量 x_i，用三个可学习的矩阵分别做线性投影：`q_i = x_i·W_Q`，`k_i = x_i·W_K`，`v_i = x_i·W_V`。

- **自注意力（self-attention）**：Q、K、V 来自同一个序列，序列中的每个位置相互“看”。
- **交叉注意力（cross-attention）**：Q 来自一个序列（如解码器），K、V 来自另一个序列（如编码器的输出），用于让一个序列读取另一个序列的信息。

### 3. 缩放点积注意力

`Attention(Q, K, V) = softmax(Q·Kᵀ / √d_k + M) · V`

设查询有 n 个、键值有 m 个：Q 为 n×d_k，K 为 m×d_k，V 为 m×d_v。

1. **打分**：`Q·Kᵀ` 得到 n×m 的分数矩阵，第 i 行是第 i 个查询对所有键的相似度。
2. **缩放**：除以 √d_k。
3. **掩码**：加上掩码矩阵 M，不允许看的位置填 −∞。
4. **归一化**：对每一行做 softmax，每行权重之和为 1，被掩码的位置权重为 0。
5. **加权求和**：权重矩阵乘以 V，得到 n×d_v 的输出，每个查询得到一个融合了上下文的新向量。

### 4. 为什么除以 √d_k

假设 q 和 k 的各个分量相互独立、均值为 0、方差为 1，那么点积 `q·k = Σ q_j·k_j` 的均值为 0、方差为 d_k，标准差随 √d_k 增长。d_k 较大时，分数的绝对值很大，softmax 会被推到饱和区，输出接近 one-hot，除最大值以外的位置梯度几乎为 0，训练变得困难。除以 √d_k 把分数的方差拉回 1 附近。原论文也提到，不做缩放时，在较大的 d_k 下点积注意力的效果不如加性注意力，作者认为原因正是 softmax 饱和。

### 5. 掩码

| 掩码 | 解决的问题 | 做法 |
|---|---|---|
| **因果掩码（causal mask）** | 训练时一次性计算所有位置，但第 i 个位置不能看到后面的 token，否则“预测下一个 token”就成了抄答案 | 分数矩阵的上三角（j > i）填 −∞ |
| **填充掩码（padding mask）** | 一个 batch 中的序列长度不同，短序列会被补齐，真实 token 不应关注填充位置 | 把填充位置对应的“键”列填 −∞ |

两种掩码可以叠加使用。实现时要注意：如果某一行被全部掩码（例如一个完全由填充组成的查询位置），softmax 会出现 0/0 得到 NaN，实际代码通常会单独处理这些行，或者在计算损失时忽略它们。

### 6. 多头注意力

把 d_model 拆成 h 个头，每个头有自己的 W_Q、W_K、W_V，在 d_k = d_model / h 的子空间中独立计算注意力，最后把各头输出拼接，再经过 W_O 投影回 d_model。

- **动机**：单个头的 softmax 只能产生一组权重分布；多个头可以同时关注不同类型的关系（例如相邻词、指代对象、语法结构）。不过，各个头具体学到了什么不宜过度解读。
- **代价**：每个头的维度变小了，所以总计算量与一个全维度的单头注意力相近，并不是乘以 h。

```python
import math
import torch

def multi_head_attention(x, W_q, W_k, W_v, W_o, n_heads, causal=True, pad_mask=None):
    B, T, D = x.shape                                  # batch、序列长度、d_model
    d_k = D // n_heads

    def split(t):                                      # [B, T, D] -> [B, h, T, d_k]
        return t.view(B, T, n_heads, d_k).transpose(1, 2)

    q, k, v = split(x @ W_q), split(x @ W_k), split(x @ W_v)
    scores = q @ k.transpose(-2, -1) / math.sqrt(d_k)  # [B, h, T, T]
    if causal:                                         # 上三角为 True：未来位置
        future = torch.triu(torch.ones(T, T, dtype=torch.bool), diagonal=1)
        scores = scores.masked_fill(future, float("-inf"))
    if pad_mask is not None:                           # [B, T]，True 表示填充位置
        scores = scores.masked_fill(pad_mask[:, None, None, :], float("-inf"))
    weights = torch.softmax(scores, dim=-1)            # 每行之和为 1
    out = weights @ v                                  # [B, h, T, d_k]
    out = out.transpose(1, 2).reshape(B, T, D)         # 拼接各头
    return out @ W_o
```

## 关键细节与变体

### 自注意力与交叉注意力

| | Q 来自 | K、V 来自 | 掩码 | 典型位置 |
|---|---|---|---|---|
| 双向自注意力 | 本序列 | 本序列 | 只有填充掩码 | Encoder（如 BERT），用于理解、向量化 |
| 因果自注意力 | 本序列 | 本序列（当前及之前的位置） | 因果 + 填充 | Decoder-only LLM |
| 交叉注意力 | 解码器 | 编码器输出 | 编码器侧的填充掩码 | Encoder-Decoder（翻译、摘要）；部分多模态模型用它读取图像特征 |

交叉注意力的输出长度跟随 Q 一侧，K、V 一侧的长度可以不同。

### 复杂度：为什么是 O(n²)

- **训练和 prefill**：长度为 n 的序列，每层每个头都要计算 n×n 的分数矩阵，计算量约为 O(n²·d)；朴素实现还要在显存中存下这个 n×n 矩阵。序列越长，注意力在总计算中的占比越大。
- **逐 token 生成（decode）**：使用 KV Cache 后，每生成一个新 token，只需用它的查询和缓存中全部 n 个键计算一次，每层是 O(n·d)；但整个生成过程累计下来仍随长度平方增长，而且每一步都要从显存读取整个 KV Cache，长上下文下生成速度会受显存带宽限制。
- **KV Cache 大小**：约为 `2 × 层数 × KV 头数 × 头维度 × 序列长度 × batch × 每元素字节数`，随上下文长度和并发数线性增长。

### 围绕成本的主要变体

| 方法 | 改变了什么 | 解决什么问题 |
|---|---|---|
| **MQA / GQA** | 多个查询头共享同一组（MQA）或若干组（GQA）K、V 头 | KV Cache 按“查询头数 / KV 头数”的比例缩小，减少 decode 时的显存占用和带宽压力；GQA 在质量上更接近标准多头注意力 |
| **FlashAttention** | 分块计算并在片上做在线 softmax，不在显存中写出完整的 n×n 矩阵 | 结果是**精确**的注意力；减少显存读写，注意力部分的显存占用随长度线性增长；计算量仍是平方级 |
| **PagedAttention** | 像操作系统的分页一样，把 KV Cache 分成固定大小的块管理 | 减少显存碎片和浪费，支持请求之间共享相同前缀的 KV，提高推理服务的并发 |
| **滑动窗口 / 稀疏注意力** | 每个位置只关注部分位置（如最近 w 个） | 复杂度降到约 O(n·w)，代价是远距离信息只能通过多层间接传递 |

### 位置信息

注意力本身不区分顺序：把输入打乱，输出只是跟着打乱。因此需要位置编码，现代 LLM 常用 RoPE 在每层对 Q、K 做旋转（见 `basics.transformer`）。

## 工程实践与权衡

| 现象或决策 | 与注意力的关系 | 工程上怎么做 |
|---|---|---|
| 长 prompt 的首 token 延迟高 | prefill 阶段要对整个输入计算注意力，长度越长越慢 | 只放必要的内容：用 RAG 取相关片段，对历史做摘要；能复用的前缀走缓存 |
| 并发上不去、显存不够 | 每个请求的 KV Cache 随上下文长度线性增长 | 限制最大上下文长度；选择 GQA 类模型；KV Cache 量化；使用分页管理的推理引擎；长短请求分池 |
| 前缀缓存命中率低 | 因果注意力中，第 i 个位置的 K、V 只依赖它自己及之前的 token，所以只有**完全相同的前缀**才能复用；前面改动一个 token，后面全部失效 | 稳定内容（系统提示、工具定义、长文档）放在最前面，变化的内容（时间、用户问题）放在后面 |
| 批量推理时输出异常 | 填充位置没有被正确掩码，或填充方向不对 | 检查注意力掩码；Decoder-only 模型做批量生成时通常使用左侧填充，让新生成的 token 紧接在真实内容之后；左侧填充时位置编号要按真实 token 计算，不能把填充位也算进去 |
| 长上下文还是 RAG | 窗口内的信息模型都“看得到”，但不一定“用得好” | 研究发现模型往往更善于利用开头和结尾的信息，中间的信息容易被忽略；用自己的任务对比长上下文和 RAG 的效果与成本 |

## 常见误区

- **“注意力是 O(n²)，所以生成每个 token 都是 O(n²)”**：有 KV Cache 时，每个新 token 的注意力是 O(n)，平方是对整个序列累计而言的。
- **“FlashAttention 是近似算法 / 把复杂度降到了线性”**：它计算的是精确注意力，节省的是显存读写和显存占用，计算量仍然是平方级。
- **“多头注意力的计算量是单头的 h 倍”**：每个头在 d_model / h 维的子空间计算，总计算量与单头相近。
- **“MQA / GQA 主要是减少计算量”**：它们主要缩小 KV Cache，缓解 decode 阶段的显存容量和带宽瓶颈。
- **“因果掩码只在训练时需要”**：逐 token 生成时，未来的 token 还不存在，所以天然满足因果性；但 prefill 一次性处理整个 prompt 时仍然需要因果掩码。
- **“上下文窗口里的内容模型都能同等利用”**：窗口大小只说明能放进去多少，不代表模型能可靠地用好每一部分。

## 面试视角

- 高频问法：“讲一下缩放点积注意力：Q、K、V 是什么？为什么除以 √d_k？两种掩码分别做什么？多头有什么用？”（→ `q.basics.0008`）
- 高频问法：“上下文从 8K 放大到 128K 之后，延迟、并发、成本都变差了，从注意力的角度解释并给出优化方案。”（→ `q.basics.0009`）
- 算法岗常见：“手写带因果和填充掩码的多头注意力，并排查批量推理中的 NaN 和结果不一致。”（→ `q.basics.0011`）
- 回答框架：**直觉（软查找）→ Q、K、V 的来源 → 公式与五个步骤 → 缩放的原因 → 掩码 → 多头 → 复杂度（训练与 prefill 平方、decode 线性、KV Cache）→ 工程影响（延迟、并发、前缀缓存、长上下文效果）**。应用岗要能从公式讲到成本和延迟，算法岗可能还会要求手写实现。

## 动手

暂无实验。建议：

- 跟着 *Build a Large Language Model From Scratch* 第 3 章（`ch03`）从单头自注意力一步步实现到因果多头注意力。
- 用上面的代码随机初始化一个小输入，打印 softmax 之前的分数在缩放前后的标准差，观察 d_k 变大时 softmax 输出如何趋近 one-hot。

## 参考来源

- [Attention Is All You Need](https://arxiv.org/abs/1706.03762) — `src.paper-transformer`（缩放点积注意力、缩放的原因、多头注意力）
- [Neural Machine Translation by Jointly Learning to Align and Translate](https://arxiv.org/abs/1409.0473) — `src.paper-bahdanau-attention`（最早在编码器-解码器中引入注意力）
- [The Illustrated Transformer](https://jalammar.github.io/illustrated-transformer/) — `src.illustrated-transformer`（Q、K、V 与多头注意力的图解）
- [Build a Large Language Model From Scratch](https://github.com/rasbt/LLMs-from-scratch) — `src.llms-from-scratch`（第 3 章：实现注意力机制）
- [Fast Transformer Decoding: One Write-Head is All You Need](https://arxiv.org/abs/1911.02150) — `src.paper-mqa`（多查询注意力 MQA）
- [GQA](https://arxiv.org/abs/2305.13245) — `src.paper-gqa`（分组查询注意力）
- [FlashAttention](https://arxiv.org/abs/2205.14135) — `src.paper-flashattention`（IO 感知的精确注意力）
- [Efficient Memory Management for LLM Serving with PagedAttention](https://arxiv.org/abs/2309.06180) — `src.paper-pagedattention`（KV Cache 的分页管理）
- [Lost in the Middle](https://arxiv.org/abs/2307.03172) — `src.paper-lost-in-the-middle`（长上下文中间信息利用较差）
