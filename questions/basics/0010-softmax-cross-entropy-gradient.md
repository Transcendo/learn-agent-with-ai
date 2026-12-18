---
id: q.basics.0010
title: softmax + 交叉熵的梯度推导与“双重 softmax”排查
topics: [basics.neural-networks]
type: concept
difficulty: 3
roles: [role.llm-algo-engineer]
interview_weight: medium
time_min: 10
sources:
  - id: src.d2l-zh
status: reviewed
updated: 2026-11-18
---

## 题目

一个 C 分类模型最后输出 logits z，经过 softmax 得到概率 p，用交叉熵损失 `L = −log p_y` 训练（y 是正确类别）。

1. 请推导 L 对 logits z 的梯度。
2. 用这个结果解释：为什么分类任务一般用交叉熵，而不是“sigmoid / softmax 输出 + 均方误差”？为什么 PyTorch 的 `F.cross_entropy` 要求传入 logits 而不是概率？
3. 同事训练一个 10 分类模型，在网络最后加了一层 softmax，再把输出传给 `F.cross_entropy`。训练能跑，但损失从约 2.3 降到 1.4～1.5 左右就再也降不下去了。你觉得问题在哪？

## 考察意图

考察候选人能否手推最常用的损失梯度，并用推导结果解释损失函数的选择、数值稳定的实现方式，以及一个真实且常见的训练 bug。这是理解 LLM 训练（逐 token 的交叉熵）的基础。

## 参考答案要点

1. **推导**：`p_i = exp(z_i) / Σ_j exp(z_j)`，所以 `L = −z_y + log Σ_j exp(z_j)`。对 z_i 求导：`∂L/∂z_i = p_i − 1[i = y]`，即梯度为 `p − y`（y 为 one-hot 标签）。一个 batch 取平均时再除以批大小。
2. **梯度的性质**：误差信号就是“预测概率减标签”，每个分量在 [−1, 1] 内。模型对正确类别给的概率越低，梯度越大，不会因为输出饱和而学不动。
3. **对比 MSE**：如果用 sigmoid 输出加均方误差，梯度里会多出一个 `σ'(z)` 因子；模型错得很自信时，输出处于饱和区，`σ'(z)` 接近 0，梯度反而很小，学习很慢。交叉熵中的 log 正好抵消了 softmax 的指数，避免了这个问题。从概率角度看，交叉熵也就是最大似然估计。
4. **为什么传 logits**：先算 softmax 再取 log，概率极小时会下溢成 0，`log 0` 得到 −∞ 或 NaN。合并实现可以用 log-sum-exp 技巧：`log Σ exp(z_j) = m + log Σ exp(z_j − m)`，m 取最大的 logit，数值稳定。`F.cross_entropy` 内部就是 `log_softmax` 加负对数似然，所以输入应当是 logits。
5. **双重 softmax 的诊断**：网络输出已经是 [0, 1] 内的概率，`F.cross_entropy` 又把它当 logits 再做一次 softmax。输入之间最大只差 1，第二次 softmax 后正确类别的概率最多是 `e / (e + 9) ≈ 0.23`，损失下界约为 `−ln 0.23 ≈ 1.46`，和现象吻合。同时第一层 softmax 的雅可比矩阵会把梯度进一步缩小。修复：去掉模型最后的 softmax，需要概率时在推理阶段单独计算。
6. **初始损失检查**：随机初始化时输出接近均匀分布，初始损失应约为 `ln C`（10 分类约 2.3）。题中初始值正常，说明问题出在训练后期能达到的下界，而不是标签或初始化。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 推导正确，得到 `∂L/∂z = p − y`，过程中写出 `L = −z_y + log Σ exp(z_j)` 或等价的链式法则步骤 | 3 |
| 2 | 用梯度形式解释交叉熵优于 sigmoid/softmax + MSE：后者含饱和导数因子，错得越自信学得越慢 | 2 |
| 3 | 说明传 logits 的原因：合并实现可用 log-sum-exp 减去最大值保持数值稳定，避免 log(0) | 2 |
| 4 | 诊断出双重 softmax：输入被压到 [0, 1]，概率无法接近 1，损失存在下界（约 1.46）且梯度被缩小；给出去掉 softmax 的修复 | 2 |
| 5 | 提到初始损失约为 ln C 的检查方法，并据此判断问题类型 | 1 |

## 追问链

1. 如果使用标签平滑（label smoothing），梯度会变成什么形式？对模型输出的置信度有什么影响？
2. LLM 预训练的损失就是逐 token 的交叉熵。词表有 10 万以上时，最后一层 logits 的显存开销有多大？有哪些办法降低？
3. 二分类时用 `BCEWithLogitsLoss` 和先 sigmoid 再 `BCELoss`，有什么区别？
4. 交叉熵和 KL 散度是什么关系？知识蒸馏为什么常用 KL 散度？

## 常见错误 / 减分项

- 推导时漏掉 log-sum-exp 项对所有 logits 的贡献，只得到 `−1/p_y` 之类的不完整结果
- 只会说“交叉熵适合分类”，讲不出与 MSE 在梯度上的区别
- 认为损失卡住是学习率问题，反复调学习率而不检查模型输出层
- 不知道 `F.cross_entropy` 内部已经包含 softmax
