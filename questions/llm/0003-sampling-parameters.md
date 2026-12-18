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
status: reviewed
updated: 2026-12-18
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

1. **追问**：temperature、top-k、top-p 同时设置时，推理框架里的执行顺序通常是怎样的？如果颠倒顺序（例如先 top-p 再除 temperature），采样结果会改变吗？
   - **深水区踩分点**：主流实现（如 Hugging Face Transformers / vLLM 默认管线）通常是“重复惩罚等 logits processor → 除以 temperature → top-k 截断 → top-p 截断 → 重新归一化采样”；顺序会实质改变候选集合：temperature 改变 softmax 分布的陡峭程度，先除 `T > 1` 会拉平分布，使达到累计概率 `p` 所需的候选 token 数显著增加，而先做 top-p 再除 `T` 则先按原分布锁定了较小的候选集，升温只在小集合内拉平权重；同理，先 top-k 再重归一化做 top-p 与先 top-p 再 top-k，在截断位置与累计阈值交错时会留下不同集合。
   - **伪回答警示**：想当然回答“乘法和截断顺序不影响结果”，或只背诵某框架默认顺序却讲不清 temperature 改变分布陡峭度进而移动 top-p 截断边界的数学原因。
2. **追问**：如果 top-p 设为 0.9，但某一步概率最高的单个 token 本身概率就达到 0.95，采样器会怎么处理？如果自己写采样代码，边界条件写错会出什么 bug？
   - **深水区踩分点**：按 nucleus 采样定义，需保留累计概率**首次达到或超过 `p`** 的最小集合，因此这一步只会保留这 1 个概率 0.95 的 token，重归一化后以 100% 概率选中它（退化为确定性选择）。工程实现必须检查“**前一位**的累计概率是否 `< p`”（将累计和右移一位再比较，或强制 `min_tokens_to_keep >= 1`）；若粗暴写成 `cumsum(probs) <= p` 来保留候选，会把唯一的高概率 token 一并掩掉，导致全 `-inf` 经 softmax 产生 `NaN` 崩溃。
   - **伪回答警示**：误以为“0.95 超过了 0.9 所以这个 token 会被截掉”，或认为“为了保证随机性系统至少会保留前两个 token”，暴露出对最小覆盖集定义与掩码边界实现的不理解。
3. **追问**：除了调 temperature、top-k、top-p，解码期还有哪些手段抑制输出重复？它们在实现细节和工程副作用上需要注意什么？
   - **深水区踩分点**：常见三类机制：① `repetition_penalty`（CTRL 做法）对已出现 token 按系数 `θ > 1` 缩放 logits——关键实现细节是**正 logit 除以 `θ`、负 logit 必须乘以 `θ`**，否则会把负分抬高反而鼓励重复；② `frequency_penalty`（按出现次数线性扣分，擅长打断循环复读）与 `presence_penalty`（只要出现过即扣固定分，鼓励引入新话题）；③ `no_repeat_ngram_size` 硬禁止重复 n-gram。副作用必须指出：惩罚过重会破坏天然需要重复的结构化/代码内容（JSON 键名、变量名、表格分隔符、专有名词），极端时甚至逼出乱码或切语种。
   - **伪回答警示**：只报参数名“加 repetition penalty 调大就行”，分不清 `frequency` 与 `presence` 的机制区别，不知道负 logit 缩放方向要反转，也忽视对代码与 JSON 键名的误伤。
4. **追问**：为什么在较高温度下只用 top-p 仍然容易采出胡言乱语？min-p 是怎么定义的，它解决了 top-p 的什么缺陷？
   - **深水区踩分点**：当 `T > 1` 拉平分布且模型本身不确定时，top-p 为了凑齐累计 0.9 会把成百上千个极低概率的长尾噪声 token 纳入候选，导致频繁跑偏；`min-p` 定义相对最高概率的动态下限 `threshold = min_p × p_max`，仅保留 `p_i >= min_p × p_max` 的 token。模型自信（`p_max` 高）时阈值自动抬高、严厉剔除长尾噪声；模型不确定（`p_max` 低、多个合理词分数接近）时阈值自动下调、保留合理竞争项，因此在高温度创意生成下比 top-p 更稳健地平衡多样性与连贯性。
   - **伪回答警示**：把 `min-p` 误解为固定绝对概率下限（如 `p_i >= 0.05`）或说成“`1 - top_p`”，未指出其阈值随当前步 `p_max` 动态缩放的核心机制。

## 常见错误 / 减分项

- 认为 temperature 会改变 token 的排序，或说反了温度高低的效果
- 把 top-p 解释成“只保留概率大于 p 的 token”
- 认为温度越高模型越“聪明”或越有创造力而没有代价
- 认为束搜索在所有场景下都优于采样
