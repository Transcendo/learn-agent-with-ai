---
id: q.basics.0011
title: 手写带掩码的多头自注意力，并排查批量推理的 NaN 与不一致
topics: [basics.attention, basics.transformer]
type: coding
difficulty: 3
roles: [role.ai-infra-engineer, role.llm-algo-engineer]
interview_weight: medium
time_min: 15
sources:
  - id: src.llms-from-scratch
    path: ch03
  - id: src.paper-transformer
  - id: src.thinking-machines-nondeterminism
status: reviewed
updated: 2026-11-18
---

## 题目

请用 PyTorch 手写一个多头自注意力的前向函数，不允许调用 `F.scaled_dot_product_attention` 或 `nn.MultiheadAttention`。输入 `x` 形状为 `[B, T, D]`，`pad_mask` 形状为 `[B, T]`（True 表示填充位置），需要同时支持因果掩码和填充掩码。

写完后再回答：同事用你的实现做 Decoder-only 模型的批量推理（左侧填充），发现两个问题：一是部分样本的输出出现 NaN；二是同一条 prompt 单独推理和放进 batch 推理，生成结果偶尔不一样。你会怎么分析和排查？

## 考察意图

考察候选人能否正确写出注意力的张量变换（拆头、缩放、掩码、softmax 维度、拼接），并理解掩码在边界情况下的数值行为；同时考察把实现细节和批量推理中的真实问题联系起来，以及区分“代码 bug”与“浮点数值差异”的能力。

## 参考答案要点

1. **实现主体**：
   ```python
   def mha(x, W_q, W_k, W_v, W_o, n_heads, pad_mask=None):
       B, T, D = x.shape
       d_k = D // n_heads
       def split(t):                                   # [B, T, D] -> [B, h, T, d_k]
           return t.view(B, T, n_heads, d_k).transpose(1, 2)
       q, k, v = split(x @ W_q), split(x @ W_k), split(x @ W_v)
       scores = q @ k.transpose(-2, -1) / math.sqrt(d_k)          # [B, h, T, T]
       causal = torch.triu(torch.ones(T, T, dtype=torch.bool, device=x.device), diagonal=1)
       scores = scores.masked_fill(causal, float("-inf"))
       if pad_mask is not None:                        # 在“键”维度上屏蔽填充位置
           scores = scores.masked_fill(pad_mask[:, None, None, :], float("-inf"))
       w = torch.softmax(scores, dim=-1)
       out = (w @ v).transpose(1, 2).reshape(B, T, D)  # 拼接各头
       return out @ W_o
   ```
   关键点：缩放用 √d_k（单头维度）而不是 √D；因果掩码是 `diagonal=1` 的上三角；填充掩码广播到 `[B, 1, 1, T]`，屏蔽的是键（列）而不是查询（行）；掩码在 softmax 之前施加；softmax 在最后一维；`transpose` 之后用 `reshape`（或 `contiguous().view`）。
2. **NaN 的原因**：左侧填充时，填充位置作为查询，按因果掩码只能看它之前的位置，而这些位置全是填充，整行都是 −∞，softmax 变成 0/0 = NaN。更严重的是 NaN 会扩散：下一层中这些位置的 V 是 NaN，即使真实 token 对它们的权重是 0，`0 × NaN` 仍然是 NaN，最终污染真实 token 的输出。
3. **NaN 的处理**：掩码用该数据类型能表示的最小有限值（如 `torch.finfo(dtype).min`）代替 −∞，让全掩码行退化为均匀分布而不是 NaN；或对全掩码行的输出显式置零；并确保这些位置不参与损失和采样。
4. **batch 与单条不一致中的 bug 类原因**：没传或传错了填充掩码；使用了右侧填充，新 token 接在填充之后；左侧填充时位置编号没有按真实 token 计算，使用绝对位置嵌入的模型会让真实 token 的位置整体偏移。这些会导致系统性的、较大的差异。
5. **数值类原因**：批大小和序列长度不同时，矩阵乘法和归约可能选用不同的内核和累加顺序，浮点结果有微小差异；当前两名 token 分数接近时，贪心解码也可能翻转并导致后续分叉。这种差异不是逻辑 bug，需要批不变（batch-invariant）的内核才能消除。
6. **排查方法**：对同一条输入，逐层对比单条与 batch 中真实 token 位置的隐藏状态或 logits。差异在 bf16 精度的量级（很小且随机）说明是数值问题；差异很大或在某一层突然出现，说明是掩码、填充或位置编号的 bug。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 实现正确：Q/K/V 投影、拆头与转置、按 √d_k 缩放、softmax 在最后一维、拼接后乘 W_o，形状始终正确 | 3 |
| 2 | 掩码正确：因果掩码为 `diagonal=1` 的上三角，填充掩码在键维度广播，均在 softmax 之前施加 | 2 |
| 3 | 解释 NaN 来自全掩码行的 0/0，并指出 NaN 会经 `0 × NaN` 扩散到真实 token；给出用有限最小值或置零的处理 | 2 |
| 4 | 列出 bug 类原因：填充掩码缺失或错误、填充方向、左侧填充时位置编号偏移 | 2 |
| 5 | 区分浮点与批形状带来的微小数值差异和系统性 bug，并给出逐层对比的定位方法 | 1 |

## 追问链

1. 加入 KV Cache 后，生成阶段每一步的 Q、K、V 形状分别是什么？因果掩码还需要吗？
2. 如果把这个实现改成 GQA（KV 头数少于查询头数），代码需要改哪些地方？
3. 掩码值用 `-1e9` 而不是 −∞，在 fp16 下可能出现什么问题？
4. 使用 RoPE 的模型，左侧填充时位置编号整体平移，会不会改变注意力分数？为什么？

## 常见错误 / 减分项

- 用 √D 而不是 √d_k 缩放，或在 softmax 之后才施加掩码
- 填充掩码屏蔽了查询（行）而不是键（列），或广播维度写错
- `transpose` 后直接 `view` 导致报错或数据错乱，且不知道原因
- 把所有不一致都归因于“随机性”，不区分 bug 和数值差异
