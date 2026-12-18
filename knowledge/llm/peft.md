---
id: llm.peft
title: 参数高效微调（LoRA 等）
level: L2
prerequisites: [llm.sft]
tags: [peft, lora, qlora, adapter, prefix-tuning, prompt-tuning, fine-tuning, gpu-memory]
interview_weight: high
sources:
  - id: src.paper-lora
  - id: src.paper-qlora
  - id: src.paper-lora-learns-less
  - id: src.paper-adapters
  - id: src.paper-prefix-tuning
  - id: src.paper-prompt-tuning
  - id: src.paper-dora
  - id: src.paper-zero
  - id: src.hf-peft
related_questions: [q.llm.0007, q.llm.0008, q.llm.0012]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

参数高效微调（Parameter-Efficient Fine-Tuning，PEFT）**冻结预训练模型的绝大部分参数**，只训练少量新增或选定的参数，从而大幅降低训练显存和每个任务的存储成本。最常用的是 **LoRA**：给权重矩阵加一个低秩增量 ΔW = B·A，只训练 A 和 B；推理前可以把增量合并回原权重，不增加推理延迟。**QLoRA** 进一步把冻结的基座量化到 4 bit，让单卡微调更大的模型成为可能。

## 为什么需要它

全参微调的显存开销远不止模型权重本身。按 ZeRO 论文的估算，混合精度训练配合 Adam 优化器时，每个参数大约需要 16 字节：16 位权重 2 字节、16 位梯度 2 字节，加上 32 位主权重和 Adam 的两个状态共 12 字节。7B 模型仅这部分就约 112 GB，还没算激活值。此外，每个任务都要保存一份完整的模型副本，多任务、多客户时存储和部署成本很高。

PEFT 只为少量参数保存梯度和优化器状态，显存需求大幅下降；每个任务只需存一个很小的适配器文件，可以共享同一个基座模型。

## 核心原理

**LoRA（Low-Rank Adaptation）**：对一个冻结的权重矩阵 W₀（d × k），学习一个低秩增量：

`h = W₀·x + (α / r) · B·A·x`，其中 B 是 d × r，A 是 r × k，r 远小于 d 和 k。

- **背后的假设**：适配下游任务时，权重的变化量具有较低的“内在秩”，用低秩矩阵就能较好地近似。
- **初始化**：A 随机初始化，B 初始化为 0，所以训练开始时 ΔW = 0，模型行为与原模型完全一致。此时 A 的梯度正比于 Bᵀ，为 0，B 的梯度正比于 A·x，不为 0，所以第一步只有 B 被更新，之后 A 才开始变化；如果 A、B 都初始化为 0，两者的梯度恒为 0，LoRA 永远学不动。
- **缩放系数 α / r**：控制增量的幅度，使调整 r 时不必大幅重调学习率。
- **参数量**：每个矩阵从 d·k 降到 r·(d + k)。例如 d = k = 4096、r = 8 时，可训练参数为 65,536，约为原矩阵 16,777,216 个参数的 0.4%。
- **合并**：训练完成后可以计算 W = W₀ + (α / r)·B·A 并替换原权重，推理计算量与原模型相同；也可以不合并，在线切换多个适配器。

```mermaid
flowchart LR
  X["输入 x"] --> W0["W₀（冻结）"]
  X --> A["A：r × k（训练）"] --> B["B：d × r（训练，初始为 0）"] --> S["× α/r"]
  W0 --> ADD(("+"))
  S --> ADD
  ADD --> H["输出 h"]
```

```python
class LoRALinear(nn.Module):
    def __init__(self, base: nn.Linear, r=8, alpha=16):
        super().__init__()
        self.base = base.requires_grad_(False)             # 冻结原权重
        self.A = nn.Parameter(torch.randn(r, base.in_features) * 0.01)
        self.B = nn.Parameter(torch.zeros(base.out_features, r))
        self.scale = alpha / r

    def forward(self, x):
        return self.base(x) + (x @ self.A.T @ self.B.T) * self.scale
```

**加在哪些层**：LoRA 原论文主要在注意力的投影矩阵上实验；QLoRA 论文发现，要接近全参微调的效果，需要把 LoRA 加到 Transformer Block 中的所有线性层（包括 FFN），这也是现在常见的默认做法。

## 关键细节与变体

- **QLoRA**：把冻结的基座权重量化为 4 位 NormalFloat（NF4），再对量化常数做二次量化，并用分页优化器应对显存峰值；前向计算时把权重反量化参与计算，梯度经过冻结的量化模型传到高精度的 LoRA 参数上。代价是训练速度通常慢于 16 位 LoRA，并引入量化误差（见 `infra.quantization`）。
- **其他 PEFT 方法**：
  - **Adapter**：在每层中串行插入一个小的瓶颈网络（降维 → 激活 → 升维）。因为是串行结构且无法合并，推理会增加少量延迟。
  - **Prefix-Tuning**：在每一层注意力的 K、V 前面拼接一段可训练的连续向量。
  - **Prompt Tuning**：只在输入嵌入前加一段可训练的“软提示”；论文发现模型规模越大，它与全参微调的差距越小。
  - **DoRA**：把权重分解为幅度和方向两部分，用 LoRA 更新方向部分，是 LoRA 的改进变体之一。
- **主要超参数**：秩 r、缩放系数 α、目标层（target modules）、LoRA dropout、学习率。r 常取个位数到几十；LoRA 的学习率一般比全参微调高。具体取值要在验证集上调，不存在通用最优值。
- **显存仍然有的部分**：PEFT 节省的是梯度和优化器状态；冻结的权重仍要放在显存中，激活值也照样需要（可用梯度检查点 gradient checkpointing 以计算换显存）。

## 工程实践与权衡

**7B 模型显存粗估**（只算权重、梯度、优化器状态，不含激活和框架开销）：

| 方式 | 主要显存构成 | 粗略量级 |
|---|---|---|
| 全参微调（混合精度 + Adam） | 约 16 字节/参数 | 约 112 GB，需要多卡加 ZeRO/FSDP 切分 |
| LoRA（16 位冻结基座） | 基座 2 字节/参数 + 少量 LoRA 参数及其状态 | 约 14 GB 起 |
| QLoRA（4 位冻结基座） | 基座约 0.5 字节/参数 + 量化常数 + LoRA | 约 4 GB 起 |

- **效果差距**：在格式、风格、特定任务的适配上，LoRA 通常可以接近全参微调。但有研究在编程和数学领域的对比中发现，常规低秩设置下 LoRA 明显不如全参微调，不过它更好地保留了目标领域之外的原有能力（“学得少，忘得也少”）。需要吸收大量新领域知识时，要评估是否改用全参微调或继续预训练。
- **多适配器部署**：一个基座模型加多个 LoRA 适配器，可以服务多个任务或客户。vLLM 等推理框架支持在同一批请求中使用不同的适配器，比为每个客户部署一个完整模型省得多。
- **合并与量化**：QLoRA 训练出的适配器通常合并到 16 位基座上；如果合并后再量化部署，需要重新评测效果。
- **绑定关系**：适配器与特定的基座模型（包括版本）和分词器绑定，不能直接迁移到其他模型上。
- **先确认 LoRA 真的挂上了**：`target_modules` 按模块名匹配，名称随模型结构而定；名字写错时可能没有任何层被替换，或者只挂到了少数层。训练前打印可训练参数量，是排查“损失不降”的第一步。
- **数据仍是关键**：PEFT 只降低训练成本，数据质量、评测和遗忘问题与 SFT 相同（见 `llm.sft`）。

## 常见误区

- **“LoRA 能降低推理成本”**：合并后与原模型的推理成本相同；不合并时还会多一点额外计算。它降低的是训练和存储成本。
- **“LoRA 让训练显存降到原来的零点几”**：被省掉的是梯度和优化器状态，冻结权重和激活值仍然占显存。
- **“r 越大效果越好”**：r 增大后参数和显存随之增加，效果不一定提升，可能还会过拟合。
- **“QLoRA 训练出的是一个 4 bit 模型”**：被量化的是冻结的基座，训练的 LoRA 参数是高精度的。
- **“LoRA 只能加在注意力层上”**：可以加在任意线性层上，实践中常加在所有线性层。

## 面试视角

- 高频问法：“LoRA 的原理是什么？为什么能省显存？r、α 怎么选？推理时怎么处理？”（→ `q.llm.0007`）
- 高频问法：“只有一张 24 GB 显卡，要在 7B 模型上做领域微调，以后还要给多个客户做定制版本，怎么设计？”（→ `q.llm.0008`）
- 算法岗常见：“LoRA 训练损失不降、上线后没效果、QLoRA 合并后掉点，分别怎么排查？”（→ `q.llm.0012`）
- 回答框架：**全参微调的显存账 → LoRA 公式与低秩假设 → 初始化与合并 → 加在哪些层、关键超参 → QLoRA 等变体 → 与全参微调的效果权衡 → 多适配器部署**。

## 动手

暂无实验。最小练习：用 Hugging Face PEFT 给一个小模型加上 LoRA，打印可训练参数占比，并对比不同 r 和目标层设置下的参数量。

```python
from peft import LoraConfig, get_peft_model
config = LoraConfig(r=8, lora_alpha=16, lora_dropout=0.05, task_type="CAUSAL_LM",
                    target_modules=["q_proj", "k_proj", "v_proj", "o_proj"])  # 名称随模型结构而定
model = get_peft_model(base_model, config)
model.print_trainable_parameters()
```

## 参考来源

- [LoRA: Low-Rank Adaptation of Large Language Models](https://arxiv.org/abs/2106.09685) — `src.paper-lora`（低秩增量、初始化、合并）
- [QLoRA: Efficient Finetuning of Quantized LLMs](https://arxiv.org/abs/2305.14314) — `src.paper-qlora`（NF4、二次量化、分页优化器、LoRA 加到所有线性层）
- [LoRA Learns Less and Forgets Less](https://arxiv.org/abs/2405.09673) — `src.paper-lora-learns-less`（LoRA 与全参微调的效果和遗忘对比）
- [Parameter-Efficient Transfer Learning for NLP](https://arxiv.org/abs/1902.00751) — `src.paper-adapters`（Adapter）
- [Prefix-Tuning](https://arxiv.org/abs/2101.00190) — `src.paper-prefix-tuning`
- [The Power of Scale for Parameter-Efficient Prompt Tuning](https://arxiv.org/abs/2104.08691) — `src.paper-prompt-tuning`
- [DoRA](https://arxiv.org/abs/2402.09353) — `src.paper-dora`
- [ZeRO](https://arxiv.org/abs/1910.02054) — `src.paper-zero`（混合精度 + Adam 每参数约 16 字节的显存估算）
- [Hugging Face PEFT](https://github.com/huggingface/peft) — `src.hf-peft`（LoRA 等方法的常用实现库）
