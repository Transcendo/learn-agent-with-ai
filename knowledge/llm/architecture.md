---
id: llm.architecture
title: 主流模型架构（Decoder-only、MoE）
level: L2
prerequisites: [basics.transformer]
tags: [decoder-only, encoder-decoder, rmsnorm, pre-norm, swiglu, rope, gqa, mqa, moe, router, load-balancing]
interview_weight: high
sources:
  - id: src.paper-transformer
  - id: src.paper-bert
  - id: src.paper-t5
  - id: src.paper-llama
  - id: src.paper-pre-ln
  - id: src.paper-rmsnorm
  - id: src.paper-glu-variants
  - id: src.paper-rope
  - id: src.paper-mqa
  - id: src.paper-gqa
  - id: src.paper-sparsely-gated-moe
  - id: src.paper-switch-transformer
  - id: src.paper-st-moe
  - id: src.paper-mixtral
  - id: src.paper-deepseek-v3
  - id: src.hf-blog-moe
  - id: src.raschka-llm-architecture-comparison
related_questions: [q.llm.0020, q.llm.0021, q.llm.0022]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

今天的主流大模型几乎都是 **Decoder-only Transformer**，并在原始结构上做了一组相对稳定的改进：**Pre-Norm + RMSNorm、SwiGLU 前馈层、RoPE 位置编码、GQA/MQA 共享 KV 头**。在此基础上，**混合专家（Mixture of Experts，MoE）** 把前馈层换成多个“专家”，每个 token 只激活其中少数几个，用较低的单 token 计算量换取更大的总参数量。

## 为什么需要它

`basics.transformer` 讲的是 2017 年的原始结构。真正训练千亿级模型时，工程师关心三件事：

- **训练稳定**：层数一深，Post-Norm 容易发散，需要更稳的归一化方式。
- **推理便宜**：生成阶段受 KV Cache 显存和带宽限制，注意力头的设计直接决定并发和成本。
- **扩大容量但不线性增加算力**：稠密模型的参数量和每 token 计算量成正比，MoE 打破这一绑定。

理解这些改动“为什么这样做”，是算法岗读论文、做选型和排查训练问题的基础，也是推理/Infra 岗估算显存与吞吐的前提。

## 核心原理

### 三种结构

| 结构 | 注意力 | 训练目标 | 代表 | 典型用途 |
|---|---|---|---|---|
| Encoder-only | 双向 | 掩码语言模型（MLM） | BERT | 分类、抽取、向量化、重排 |
| Encoder-Decoder | 编码器双向 + 解码器因果 + 交叉注意力 | 序列到序列（如 T5 的 span corruption） | 原始 Transformer、T5 | 翻译、摘要 |
| Decoder-only | 因果 | 下一个 token 预测 | GPT 系列、Llama 等 | 通用生成、对话、Agent |

Decoder-only 成为主流的常见解释（属于经验总结，而非严格定论）：目标函数统一，所有数据都能直接当作“续写”训练；结构只有一种 Block，容易扩展和优化；推理时 KV Cache 复用简单；一个模型通过提示就能覆盖理解和生成任务。T5 论文对多种结构和目标做过系统对比，可作为“没有绝对最优，取决于目标与算力口径”的依据。

### 一个“现代”Decoder Block

```mermaid
flowchart TB
  X["x"] --> N1["RMSNorm"] --> A["因果自注意力<br/>Q/K 施加 RoPE · GQA 共享 KV 头"] --> P1(("+"))
  X --> P1
  P1 --> N2["RMSNorm"] --> F["SwiGLU FFN<br/>（或 MoE 层）"] --> P2(("+"))
  P1 --> P2
  P2 --> Y["下一层"]
```

- **Pre-Norm**：归一化放在子层之前，残差主干保持“恒等通路”，深层训练更稳定、对学习率预热不那么敏感。
- **RMSNorm**：只用均方根做缩放，不减均值、通常不带偏置：`y = x / sqrt(mean(x²) + ε) · g`。比 LayerNorm 少一步计算，效果在实践中相当。
- **SwiGLU**：`FFN(x) = (Swish(x·W₁) ⊙ (x·V)) · W₂`。门控结构多出一个矩阵，为保持参数量与原 FFN 相当，中间维度常从 `4d` 缩到约 `(2/3)·4d`（GLU Variants 论文的做法，Llama 沿用）。
- **RoPE**：对每层的 Q、K 按位置旋转，使注意力分数只依赖相对位置；它也是长上下文扩展方法的基础（见 `llm.long-context`）。
- **MQA / GQA**：MHA 中每个查询头都有自己的 K、V；MQA 让所有查询头共享一组 K、V；GQA 折中，把查询头分成 g 组，每组共享一组 K、V。KV Cache 大小与 KV 头数成正比，因此 GQA 能显著降低推理显存和带宽，质量通常接近 MHA。

### 混合专家 MoE

把 FFN 换成 E 个专家（每个是一个 FFN）加一个**路由器（router / gate）**：

```python
def moe_layer(x):                       # x: [tokens, d]
    logits = x @ W_router               # [tokens, E]
    weights, idx = topk(softmax(logits), k)   # 每个 token 选 k 个专家
    out = zeros_like(x)
    for e in range(E):
        sel = tokens_routed_to(idx, e)  # 被分到专家 e 的 token
        out[sel] += weights[sel, e] * expert[e](x[sel])
    return out
```

- **总参数 vs 激活参数**：总参数决定模型容量和显存占用；激活参数（每个 token 实际参与计算的参数）决定每 token 的计算量。以 Mixtral 8x7B 为例，论文给出的口径是总参数约 47B、每个 token 激活约 13B——不是 8×7=56B，因为注意力等非专家部分是共享的。
- **负载均衡**：路由器容易“偏爱”少数专家，导致其他专家训练不足、并行时部分设备过载。经典做法是加**辅助负载均衡损失（auxiliary load-balancing loss）**，鼓励 token 在专家间均匀分布（Switch Transformer）；训练中还会设置**容量因子（capacity factor）**，超出容量的 token 被丢弃或走残差。ST-MoE 提出 router z-loss 抑制路由 logits 过大以改善稳定性。DeepSeek-V3 报告了一种不依赖辅助损失的做法：给每个专家的路由分数加一个可动态调整的偏置来平衡负载。
- **路由粒度**：top-1（Switch）、top-2（Mixtral）等；也有把专家切得更细并设置始终激活的**共享专家（shared experts）**的设计（DeepSeek 系列）。

## 关键细节与变体

- **参数量粗估**：经典 Block 每层约 `12·d²`；换成 SwiGLU 后若按 2/3 缩放中间维度，FFN 参数量与原来大致相同。GQA 会减少 K、V 投影的参数，但主要收益在 KV Cache。
- **权重共享**：输入嵌入和输出层是否共享权重，各模型选择不同。
- **其他注意力变体**：滑动窗口注意力、局部/全局交替层、多头潜在注意力（MLA，DeepSeek-V2/V3 用于压缩 KV Cache）等，目标大多是降低长序列下的计算或 KV Cache。
- **MoE 的位置**：通常只替换 FFN，注意力仍是稠密的；也有模型只在部分层使用 MoE。
- **架构细节变化快**：各家模型在归一化位置（如额外的 QK-Norm）、位置编码、注意力类型上持续调整。以上是截至 2026 年相对稳定的“共识配置”，具体模型以其技术报告为准。

## 工程实践与权衡

| 选择 | 收益 | 代价 |
|---|---|---|
| GQA/MQA | KV Cache 按 KV 头数比例缩小，提升并发和长上下文能力 | 头数过少可能损失质量；MQA 比 GQA 更激进 |
| MoE | 同等训练/推理 FLOPs 下容量更大 | 显存要装下全部专家；需要专家并行与 all-to-all 通信；训练稳定性与负载均衡更难；小 batch 推理时访存不划算 |
| 稠密模型 | 部署简单，量化、微调生态成熟 | 扩大容量就要线性增加计算 |
| Encoder 小模型 | 分类、向量化、重排序快且便宜 | 不能生成 |

MoE 部署的几个坑：

- **显存按总参数算，计算按激活参数算**：不能只看激活参数就认为“和 13B 模型一样好部署”。
- **批大小敏感**：大 batch 时各专家都能分到足够 token，计算效率高；小 batch 或单请求时，每一步都要读取多个专家的权重，访存开销占比高。
- **微调**：MoE 微调可能遇到专家负载失衡或过拟合，常见做法是冻结路由器或保持辅助损失。

## 常见误区

- **“MoE 的专家分别擅长不同领域（数学专家、代码专家）”**：路由是在 token 级别学出来的，专家分工未必对应人类可理解的领域，不应这样预设。
- **“8x7B 就是 56B 参数”**：非专家部分共享，总参数小于简单相乘。
- **“激活参数少，部署成本就低”**：显存仍要装下所有专家，吞吐还受通信和 batch 影响。
- **“GQA 是为了提升训练效果”**：主要动机是降低推理时的 KV Cache 和访存。
- **“RMSNorm 只是 LayerNorm 换了个名字”**：它去掉了减均值和偏置，只保留缩放。

## 面试视角

- 高频问法：“Encoder-only、Encoder-Decoder、Decoder-only 有什么区别？为什么现在大模型几乎都是 Decoder-only？”（→ `q.llm.0020`）
- 高频问法：“和原始 Transformer 相比，Llama 一类模型的 Block 改了哪些地方？各自为什么？”（→ `q.llm.0021`）
- 高频问法：“MoE 怎么路由？负载均衡怎么做？总参数和激活参数分别影响什么？”（→ `q.llm.0022`）
- 回答框架：**结构定位 → 逐个改动讲“改了什么 + 解决什么问题” → 对训练与推理（显存、带宽、通信）的影响 → 权衡与适用场景**。Infra 方向要能把 GQA、MoE 落到显存和吞吐的估算上。

## 动手

暂无实验。建议对照 nanoGPT 的 `model.py`，把 LayerNorm 换成 RMSNorm、把 FFN 换成 SwiGLU（并按 2/3 缩放中间维度），再实现一个 top-2 路由的玩具 MoE 层，统计每个专家分到的 token 数，观察加不加负载均衡损失的差别。

## 参考来源

- [Attention Is All You Need](https://arxiv.org/abs/1706.03762) — `src.paper-transformer`（原始 Encoder-Decoder 结构）
- [BERT](https://arxiv.org/abs/1810.04805) — `src.paper-bert`（Encoder-only 代表）
- [T5: Exploring the Limits of Transfer Learning](https://arxiv.org/abs/1910.10683) — `src.paper-t5`（结构与预训练目标的系统对比）
- [LLaMA](https://arxiv.org/abs/2302.13971) — `src.paper-llama`（Pre-Norm/RMSNorm、SwiGLU、RoPE 组合）
- [On Layer Normalization in the Transformer Architecture](https://arxiv.org/abs/2002.04745) — `src.paper-pre-ln`（Pre-LN 与 Post-LN）
- [Root Mean Square Layer Normalization](https://arxiv.org/abs/1910.07467) — `src.paper-rmsnorm`
- [GLU Variants Improve Transformer](https://arxiv.org/abs/2002.05202) — `src.paper-glu-variants`（SwiGLU）
- [RoFormer](https://arxiv.org/abs/2104.09864) — `src.paper-rope`（RoPE）
- [Fast Transformer Decoding: One Write-Head is All You Need](https://arxiv.org/abs/1911.02150) — `src.paper-mqa`（MQA）
- [GQA](https://arxiv.org/abs/2305.13245) — `src.paper-gqa`（分组查询注意力）
- [Outrageously Large Neural Networks](https://arxiv.org/abs/1701.06538) — `src.paper-sparsely-gated-moe`（稀疏门控 MoE）
- [Switch Transformers](https://arxiv.org/abs/2101.03961) — `src.paper-switch-transformer`（top-1 路由、负载均衡损失、容量因子）
- [ST-MoE](https://arxiv.org/abs/2202.08906) — `src.paper-st-moe`（router z-loss 与训练稳定性）
- [Mixtral of Experts](https://arxiv.org/abs/2401.04088) — `src.paper-mixtral`（top-2 路由，总参数与激活参数口径）
- [DeepSeek-V3 Technical Report](https://arxiv.org/abs/2412.19437) — `src.paper-deepseek-v3`（共享专家、无辅助损失负载均衡、MLA）
- [Mixture of Experts Explained](https://huggingface.co/blog/moe) — `src.hf-blog-moe`（MoE 入门综述）
- [The Big LLM Architecture Comparison](https://magazine.sebastianraschka.com/p/the-big-llm-architecture-comparison) — `src.raschka-llm-architecture-comparison`（开源模型结构横向对比）
