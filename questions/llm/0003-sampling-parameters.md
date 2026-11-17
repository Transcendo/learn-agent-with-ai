---
id: q.llm.0003
title: temperature、top-k、top-p 的原理与区别
topics: [llm.decoding]
type: concept
difficulty: 2
roles: [role.agent-engineer, role.ai-infra-engineer, role.llm-algo-engineer, role.llm-app-engineer]
interview_weight: high
time_min: 5
sources:
  - id: src.paper-nucleus-sampling
  - id: src.hf-blog-how-to-generate
status: draft
updated: 2026-11-17
---

## 题目

调用大模型时经常会设置 temperature、top-k、top-p 这些参数。请讲一下它们分别是怎么作用在模型输出上的？贪心解码和束搜索又是什么，为什么聊天场景一般不用束搜索？

## 考察意图

考察候选人是否理解解码的基本机制：模型每一步输出的是词表上的分布，各参数如何改变这个分布或候选集合；能否讲清 top-k 与 top-p 的区别，以及确定性解码在开放式生成中的问题。

## 参考答案要点

1. **基本机制**：模型每一步输出词表上每个 token 的 logits，经 softmax 得到概率分布；解码策略决定从中选哪个 token，选出后追加到序列中继续下一步，直到遇到结束 token、停止序列或达到最大长度。
2. **Temperature**：softmax 前把 logits 除以 T。T < 1 分布更尖锐，更保守；T > 1 分布更平坦，更随机；T → 0 等价于贪心。它不改变 token 之间的排序。
3. **Top-k**：只保留概率最高的 k 个 token，再重新归一化后采样；k 固定，不随模型的确定程度变化。
4. **Top-p（nucleus）**：按概率从高到低累加，保留累计概率达到 p 的最小集合；候选数量随分布自适应变化，模型很确定时候选少，不确定时候选多。
5. **贪心与束搜索**：贪心每步取概率最大的 token；束搜索同时保留 B 条累计概率最高的候选序列。它们适合答案相对确定的任务（如翻译），但在开放式生成中容易产生重复、平淡的文本，而直接从完整分布采样又可能采到长尾里不合适的 token，因此聊天场景多用“温度 + 截断采样”。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 说清 logits → softmax → 选 token → 追加的自回归过程 | 2 |
| 2 | 正确解释 temperature 对分布形状的影响（含 T→0 等价于贪心） | 3 |
| 3 | 正确区分 top-k（固定数量）与 top-p（累计概率、自适应） | 3 |
| 4 | 说明贪心/束搜索的含义及其在开放式生成中的问题 | 2 |

## 追问链

1. temperature、top-k、top-p 同时设置时，执行顺序一般是怎样的？顺序会影响结果吗？
2. 如果 top-p 设为 0.9，但某一步概率最高的 token 本身就有 0.95，会发生什么？
3. 除了这三个参数，还有哪些手段可以减少输出中的重复？
4. 你听说过 min-p 吗？它想解决 top-p 的什么问题？

## 常见错误 / 减分项

- 认为 temperature 会改变 token 的排序，或说反了温度高低的效果
- 把 top-p 解释成“只保留概率大于 p 的 token”
- 认为温度越高模型越“聪明”或越有创造力而没有代价
- 认为束搜索在所有场景下都优于采样
