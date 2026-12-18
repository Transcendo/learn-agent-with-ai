---
id: basics.neural-networks
title: 神经网络与反向传播
level: L1
prerequisites: [basics.ml-fundamentals]
tags: [neural-network, activation, loss-function, gradient-descent, backpropagation, overfitting, regularization]
interview_weight: medium
sources:
  - id: src.d2l-zh
  - id: src.micrograd
  - id: src.llms-from-scratch
    path: appendix-A
  - id: src.paper-adam
  - id: src.paper-dropout
  - id: src.paper-zero
related_questions: [q.basics.0006, q.basics.0007, q.basics.0010]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

神经网络（neural network）是由很多层“线性变换 + 非线性激活”堆叠而成的可微函数。训练时先做**前向传播**算出预测，用**损失函数**衡量预测和答案的差距，再用**反向传播（backpropagation）**算出每个参数的梯度，最后用**梯度下降**更新参数。LLM、Embedding 模型、重排模型都是它的特例，预训练、微调、LoRA 也都建立在这套机制上。

## 为什么需要它

传统机器学习往往需要人工设计特征，神经网络则可以直接从原始数据中学到有用的表示（representation learning），而且模型越大、数据越多，效果通常越好，这是大模型路线的基础。

AI 应用工程师一般不需要推导公式，但经常要用到这些概念：

- **看懂训练过程**：微调时的学习率、epoch、batch size 是什么意思，损失曲线说明了什么。
- **判断训练是否出了问题**：过拟合、发散（loss 变成 NaN）、不收敛分别怎么识别、怎么处理。
- **估算资源**：训练为什么比推理占用多得多的显存，LoRA 为什么能省显存（见 `llm.peft`）。
- **理解上层概念**：Embedding 是网络中间层的输出（见 `basics.embeddings`），LLM 的训练目标就是交叉熵损失（见 `llm.pretraining`、`llm.sft`）。

## 核心原理

### 1. 神经元与层

一层全连接层（linear / dense layer）对输入向量 x 做 `h = f(W·x + b)`：W 是权重矩阵，b 是偏置，f 是激活函数。W 和 b 就是要学习的**参数**；学习率、层数、batch size 等由人设定的量叫**超参数**。多层堆叠就是多层感知机（MLP），Transformer 中的 FFN 也是这种结构（见 `basics.transformer`）。

### 2. 激活函数

如果没有非线性激活，多层线性变换相乘后仍然是一个线性变换，堆多少层都只相当于一层。激活函数让网络能表达复杂的非线性关系。

| 激活函数 | 特点 | 常见位置 |
|---|---|---|
| sigmoid / tanh | 输出有界；输入绝对值较大时导数接近 0（饱和），深层网络中容易梯度消失 | 门控结构、二分类输出 |
| ReLU | `max(0, x)`，计算简单，正区间不饱和 | 早期深度网络的默认选择 |
| GELU、SiLU 等 | 平滑版的 ReLU 类函数 | Transformer 的 FFN；SwiGLU 是基于 SiLU 的门控变体 |
| softmax | 把一组分数（logits）变成和为 1 的概率分布 | 分类输出层、注意力权重 |

### 3. 损失函数

损失函数把“预测得有多差”变成一个数，训练的目标就是让它变小：

- **回归**：均方误差（MSE）。
- **分类**：交叉熵（cross-entropy），即 `−log p(正确类别)`。模型给正确答案的概率越高，损失越小；对错误答案越自信，惩罚越重。softmax 与交叉熵组合后，损失对 logits 的梯度就是 `p − y`（预测概率减去 one-hot 标签），形式简单，这也是框架把两者合并实现（输入 logits 而不是概率）的原因之一。
- **语言模型**：在每个位置上对“下一个 token”做分类，所以预训练和 SFT 的损失都是交叉熵。困惑度（perplexity）等于平均交叉熵取指数。

### 4. 反向传播

反向传播是**计算梯度的方法**，不是更新参数的方法。它利用链式法则（chain rule），从损失开始逐层往回算出每个参数的偏导数，并复用前向传播时保存的中间结果，因此一次反向传播就能得到所有参数的梯度。

一个最小例子：`y = w·x`，`L = (y − t)²`，则 `∂L/∂w = ∂L/∂y · ∂y/∂w = 2(y − t) · x`。深层网络只是把这条链拉长。PyTorch 等框架会在前向时记录计算图，调用 `loss.backward()` 时自动完成这一过程（自动微分，autograd）。

### 5. 梯度下降

梯度指向损失增大最快的方向，所以参数沿负梯度方向走一小步：`θ ← θ − η · ∇L`，η 是**学习率**。

- **小批量（mini-batch）**：每次用一小批样本估计梯度，比用全部数据便宜，带来的噪声也有一定正则化作用。
- **优化器**：SGD 加动量（momentum）；Adam 为每个参数维护梯度的一阶和二阶矩估计，自适应地调整步长；大模型训练常用 AdamW（把权重衰减从梯度更新中解耦的 Adam 变体）。
- **学习率调度**：开始时预热（warmup），之后逐步衰减（如余弦衰减）。

```mermaid
flowchart LR
  D["一批数据 (x, y)"] --> F["前向传播<br/>得到预测"]
  F --> L["损失函数<br/>计算差距"]
  L --> B["反向传播<br/>计算每个参数的梯度"]
  B --> U["优化器<br/>更新参数"]
  U -->|"下一批"| D
```

```python
model = MLP()
opt = torch.optim.AdamW(model.parameters(), lr=1e-3)
for epoch in range(num_epochs):               # 一个 epoch = 完整遍历一次训练集
    model.train()                             # 训练模式：dropout 生效
    for x, y in train_loader:                 # 小批量
        logits = model(x)                     # 前向传播
        loss = F.cross_entropy(logits, y)     # 损失
        opt.zero_grad()                       # 清空上一步的梯度（否则会累加）
        loss.backward()                       # 反向传播：计算梯度
        opt.step()                            # 梯度下降：更新参数
    model.eval()                              # 评估模式：关闭 dropout
    with torch.no_grad():                     # 推理不需要梯度
        val_loss = evaluate(model, val_loader)   # 每轮看验证集，判断是否过拟合
```

### 6. 泛化：过拟合与正则化

训练的真正目标是在**没见过的数据**上表现好，所以要把数据分成训练集、验证集（调超参、选检查点）和测试集（最终报告）。

- **欠拟合**：训练损失和验证损失都高，模型没学到规律。
- **过拟合（overfitting）**：训练损失持续下降，验证损失却开始上升，模型在“背”训练数据。
- **常用正则化手段**：早停（early stopping，选验证集上最好的检查点）、权重衰减（weight decay）、Dropout（训练时随机将部分神经元的输出置零，并把保留的输出按比例放大以保持期望不变；推理时关闭）、数据增强、增加数据量、减少可训练参数（如冻结部分层或使用 LoRA）。

## 关键细节与变体

- **梯度消失与梯度爆炸**：链式法则是连乘，层数一深，梯度可能越乘越小或越乘越大。缓解手段包括 ReLU 类激活、残差连接、归一化层（LayerNorm / RMSNorm）、合理的参数初始化，以及梯度裁剪（gradient clipping）。这也是 Transformer 每个子层都有“残差 + 归一化”的原因。
- **batch size 与梯度累积**：batch 越大，梯度估计越稳定、硬件利用率越高，但占用显存更多。显存不够时可以用梯度累积（gradient accumulation）：多跑几个小 batch，把梯度累加起来再更新一次。
- **混合精度**：用 bf16 / fp16 计算以节省显存和时间。fp16 的数值范围较小，容易溢出，通常需要损失缩放（loss scaling）；bf16 的范围更大，更不容易溢出。
- **训练与推理的区别**：推理只做前向传播，不需要保存反向传播用的中间激活，也不需要梯度和优化器状态，参数是固定的。
- **训练显存的组成**：参数 + 梯度 + 优化器状态 + 激活值。使用 Adam 时，每个参数还要额外保存两个状态量；ZeRO 论文估算，混合精度加 Adam 训练时，每个参数约需 16 字节（不含激活值）。这正是 LoRA、QLoRA 节省显存的出发点。

## 工程实践与权衡

微调或训练小模型时，先学会读损失曲线：

| 现象 | 常见原因 | 处理思路 |
|---|---|---|
| 训练损失降，验证损失升 | 过拟合：轮数太多、数据太少或重复、模型可训练参数太多 | 选验证集最佳检查点、减少 epoch、增加或去重数据、权重衰减、改用 LoRA |
| 损失突然变成 NaN 或剧烈尖刺 | 学习率过大、fp16 溢出、异常样本 | 降低学习率并加预热、梯度裁剪、改用 bf16、定位出问题的 batch |
| 训练损失几乎不降 | 学习率不合适；代码或数据 bug（标签错位、参数被冻结、忘记 `zero_grad` 或 `step`） | 先在一小批数据上验证模型能否把它“背下来”；检查梯度是否为 0 |
| 训练、验证损失都高 | 欠拟合：模型容量不足或训练不够 | 训练更久、换更大的模型、检查数据质量 |

几条通用习惯：一次只改一个变量；固定随机种子；记录每一步的损失、学习率和梯度范数；除了损失，还要在验证集上看任务指标（准确率、F1、人工抽检），因为损失和业务效果不总是同步。

## 常见误区

- **“反向传播就是梯度下降”**：反向传播只负责算梯度，用梯度更新参数的是优化器。
- **“激活函数可有可无”**：没有非线性，多层网络退化成一个线性变换。
- **“训练损失越低越好”**：训练损失低可能只是过拟合，要看验证集。
- **“推理时 dropout 也要开着”**：dropout 只在训练时使用，推理前要切换到评估模式。
- **“模型在对话中会边用边学”**：推理时参数不变。上下文学习（in-context learning）利用的是输入中的示例，不会修改权重。
- **“层数越多、参数越多一定越好”**：更大的模型需要更多数据和算力，数据不足时更容易过拟合（规模与数据的关系见 `llm.pretraining`）。

## 面试视角

- 高频问法：“神经网络是怎么学习的？反向传播和梯度下降分别做什么？为什么需要激活函数？”（→ `q.basics.0006`）
- 高频问法：“给你一组训练和验证损失曲线，你怎么判断出了什么问题、怎么调？”（→ `q.basics.0007`）
- 算法岗常见：“推导 softmax + 交叉熵对 logits 的梯度，并解释为什么损失函数要接收 logits。”（→ `q.basics.0010`）
- 回答框架：**结构（线性 + 激活，逐层堆叠）→ 前向与损失 → 反向传播求梯度（链式法则）→ 优化器更新 → 泛化（验证集、过拟合、正则化）**。应用岗更看重能否把这些概念和微调实践（学习率、epoch、显存、损失曲线）联系起来，而不是推导公式。

## 动手

暂无实验。推荐两个练习：

- 阅读 micrograd 的源码：用很少的代码实现了标量自动微分和一个小型神经网络，能直观看到计算图和链式法则如何工作。
- 跟着 *Build a Large Language Model From Scratch* 的附录 A（`appendix-A`，PyTorch 入门）写一个完整的训练循环，然后故意把学习率调大或调小，观察损失曲线的变化。

## 参考来源

- [《动手学深度学习》](https://zh.d2l.ai/) — `src.d2l-zh`（多层感知机、激活函数、反向传播、权重衰减与 Dropout、优化算法）
- [micrograd](https://github.com/karpathy/micrograd) — `src.micrograd`（最小的自动微分与反向传播实现）
- [Build a Large Language Model From Scratch](https://github.com/rasbt/LLMs-from-scratch) — `src.llms-from-scratch`（附录 A：PyTorch 张量、自动微分与训练循环）
- [Adam: A Method for Stochastic Optimization](https://arxiv.org/abs/1412.6980) — `src.paper-adam`（Adam 优化器）
- [Dropout: A Simple Way to Prevent Neural Networks from Overfitting](https://jmlr.org/papers/v15/srivastava14a.html) — `src.paper-dropout`（Dropout 正则化）
- [ZeRO: Memory Optimizations Toward Training Trillion Parameter Models](https://arxiv.org/abs/1910.02054) — `src.paper-zero`（训练显存的组成与估算）
