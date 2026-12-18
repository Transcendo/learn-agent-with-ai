---
id: rag.rerank
title: 重排序
level: L2
prerequisites: [rag.retrieval]
tags: [rerank, cross-encoder, bi-encoder, colbert, late-interaction, llm-reranker, two-stage-retrieval]
interview_weight: high
sources:
  - id: src.paper-monobert
  - id: src.paper-colbert
  - id: src.paper-rankgpt
  - id: src.paper-beir
  - id: src.paper-lost-in-the-middle
  - id: src.openai-cookbook
    path: examples/Search_reranking_with_cross-encoders.ipynb
  - id: src.claude-cookbooks
    path: capabilities/retrieval_augmented_generation/guide.ipynb
related_questions: [q.rag.0010, q.rag.0011, q.rag.0012]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

重排序（reranking）是检索的第二阶段。第一阶段用便宜的方法从全库召回几十到几百个候选；第二阶段用更精确、也更贵的模型（通常是交叉编码器 cross-encoder 或 LLM）逐个评估查询与候选的相关性，重新排序，只把最靠前的少数结果交给生成模型。它的本质是一个**漏斗**：召回阶段追求“全”，精排阶段追求“准”，两者分工来平衡效果和成本。

## 为什么需要它

- **双编码器的交互太晚**：bi-encoder 分别编码查询和文档，两者只在最后一次点积时“见面”。否定、条件、数字比较、多个约束同时成立这类细粒度相关性，很难压缩进一个向量。
- **交叉编码器无法用于全库检索**：它把查询和文档拼在一起送入 Transformer，每一层都有 token 级交互，判断更准；但文档表示无法预先计算，每个候选都需要单独做一次前向推理。
- **生成阶段的名额很少**：上下文里只能放少量块，而且模型对中间位置信息的利用较差（Lost in the Middle），所以前几名的排序质量直接影响答案。
- **公开基准的证据**：BEIR 的结论是，重排序和延迟交互模型在零样本场景下的平均效果最好，但计算成本也更高。

## 核心原理

```mermaid
flowchart LR
  A[("全库：百万级 chunk")] -->|"双编码器 / BM25 / 混合检索（便宜）"| B["召回 top-N（几十到几百）"]
  B -->|"cross-encoder / LLM 逐个打分（贵）"| C["精排 top-k（个位数）"]
  C --> D["LLM 生成"]
```

**三类相关性模型**：

| 模型 | 交互方式 | 文档能否预计算 | 每次查询的成本 | 典型用途 |
|---|---|---|---|---|
| Bi-encoder | 各自编码后算一次相似度 | 能 | 一次查询编码 + ANN | 第一阶段召回 |
| 延迟交互（ColBERT） | 每个 token 一个向量，按 MaxSim 求和 | 能（但存储大） | 中等 | 召回或精排 |
| Cross-encoder | 拼接后联合编码 | 不能 | N 次前向推理 | 第二阶段精排 |

ColBERT 的打分方式：对查询中的每个 token，找出它与文档中所有 token 向量的最大相似度，再把这些最大值加起来：

```text
score(q, d) = Σ_{i ∈ q}  max_{j ∈ d}  E_q[i] · E_d[j]
```

两阶段检索的骨架：

```python
def retrieve_and_rerank(query, n_recall=100, k_final=5, min_score=None):
    cands = hybrid_search(query, top_n=n_recall)                # 第一阶段：追求高召回
    scores = cross_encoder.predict([(query, c.text) for c in cands], batch_size=32)
    ranked = sorted(zip(cands, scores), key=lambda x: -x[1])    # 第二阶段：逐对精排
    if min_score is not None:                                   # 可选：都低于阈值时视为“无相关资料”
        ranked = [(c, s) for c, s in ranked if s >= min_score]
    return [c for c, _ in ranked[:k_final]]
```

## 关键细节与变体

- **基于 BERT 的 cross-encoder**：monoBERT（Nogueira & Cho, 2019）把查询和段落拼接后输入 BERT，输出相关性分数，是这一路线的代表工作。
- **LLM 重排**：
  - pointwise：对每个候选单独判断是否相关，或给出相关性等级。
  - pairwise：两两比较哪个候选更相关。
  - listwise：一次给出多个带编号的候选，让模型输出排序结果。候选太多时用滑动窗口分批处理，RankGPT 就是这样做的。
  - 优点是零样本可用，能理解复杂的业务规则（例如“优先选最新版本的文档”）。
  - 缺点是延迟和成本高、存在位置偏差、输出可能漏编号或重复编号。RankGPT 还提出可以把 LLM 的排序能力蒸馏到小模型。
- **分数阈值**：reranker 分数可以用来拒答或截断结果，但分数需要在自己的数据上标定，不同模型之间不可比，也不能直接当作概率使用。
- **输入长度**：reranker 也有最大输入长度，长块会被截断。可以只送入块的关键部分，或对块分段打分后取最大值。
- **业务信号融合**：把相关性分数与时间新鲜度、文档权威性、用户反馈等信号加权组合。
- **最终顺序**：精排之后，把最相关的块放在上下文的开头或结尾，并合并相邻或重复的块。

## 工程实践与权衡

- **先确认召回上限**：rerank 只能对已召回的候选重新排序。如果 recall@N 本身就很低，再好的 reranker 也救不回来。
- **N 和 k 是关键参数**：
  - 先画出 recall@N 曲线，再看 rerank 后 nDCG@k 和端到端质量随 N 的变化，找到收益不再明显增加的拐点。
  - k 受上下文预算约束。
- **延迟优化**：
  - 减小 N，截断送入 reranker 的文本长度。
  - 在 GPU 上批处理，使用更小或蒸馏过的模型。
  - 缓存高频查询的结果。
  - 设置条件触发：第一阶段的结果已经很确定时跳过 rerank。
- **什么时候可以不用 rerank**：候选本来就很少、第一阶段已经足够准、延迟极其敏感。是否需要，要用评测数据回答。
- **领域适配**：领域差异大时，可以用领域数据和难负例微调 reranker。它是否比换用更大的通用模型更划算，要靠评测来验证。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：200 条逐条串行推理 + 硬编码未标定阈值 + 无超时降级 + 原样塞入噪声块
def rerank_bad(query, cands, model):
    scored = [(c, model.predict([(query, c.text)])[0]) for c in cands[:200]]  # 隐患1：无批处理，延迟爆炸
    return [c for c, s in sorted(scored, key=lambda x: -x[1]) if s > 0.5][:5] # 隐患2：logits 当概率用，且超时无回退

# Production Pattern：候选上限 + 文本预算截断 + 批处理与超时回退 + 标定阈值 + 首尾重排抗中间遗忘
def rerank_prod(query, cands, model, top_n=50, k_final=5, min_calibrated=-1.5, timeout_ms=200):
    pool = dedupe_chunks(cands)[:top_n]
    pairs = [(query, c.text[:1600]) for c in pool]          # 控制 token 长度防越界与长尾耗时
    try:
        scores = call_with_timeout(model.predict, pairs, batch_size=32, timeout_ms=timeout_ms)
    except TimeoutError:                                    # 超时优雅降级回 Stage-1 混合检索序
        return pool[:k_final]
    kept = [(c, s) for c, s in sorted(zip(pool, scores), key=lambda x: -x[1]) if s >= min_calibrated]
    top = [c for c, _ in kept[:k_final]]
    if not top:
        return []                                           # 全部低于标定阈值 → 交由上游触发拒答
    # Lost in the Middle 缓解：最高相关放开头与结尾，次相关放中间（[0, 2, 4, ..., 3, 1]）
    return top[0::2] + top[1::2][::-1]
```

### 工程参考量级

以下为常见重排架构的计算复杂度、批处理延迟与成本量级估算（典型生产量级与可推导关系，非特定论文跑分）：

| 方案 | 单次查询前向复杂度 / 调用数 | 典型 P95 延迟（`N=50`, 单块 ~400 tok） | 额外存储开销 | 工程适用边界 |
|---|---|---|---|---|
| **Bi-encoder（一阶段基线）** | `1` 次查询编码 + ANN | `5–25 ms` | 每块 `1` 个向量 | 千万–亿级全库召回；难以捕捉复杂否定与多条件约束 |
| **ColBERT（延迟交互）** | `1` 次查询编码 + MaxSim | `20–80 ms` | 未压缩 `15–50×`；2/4-bit 残差压缩约 `4–8×` | 中大规模高精召回或轻量精排，需权衡存储与内存 |
| **Cross-Encoder（GPU 批处理）** | `N` 对拼接推理（`batch_size=32`） | `N=20`: `25–60 ms`；`N=50`: `60–150 ms`；`N=100`: `120–300 ms` | `0`（不额外存索引） | 线上高性价比精排主力；纯 CPU 推理通常慢 `10–30×`（线上慎用） |
| **LLM Listwise（滑窗，W=20, S=10）** | $\lceil \frac{N-W}{S}\rceil + 1$ 次串行调用（`N=50` 需 `4` 次） | `2,000–6,000 ms`（输入累计约 `25K–40K` tokens） | `0` | 离线数据标注/蒸馏教师模型，或低 QPS 复杂规则排序 |

- **漏斗调参法则**：延迟随 `N` 近似线性增长，而 `Recall@N` 边际收益递减。先在同一评测集上测出 `Recall@20 / @50 / @100`，只有当扩大 `N` 带来的 `Recall@N` 增量能够显著转化为 `nDCG@5` 与端到端正确率提升时，才值得为线性增加的精排延迟买单。

## 常见误区

- **rerank 能弥补召回不足**：它不会去找新的文档，召回率仍然决定上限。
- **N 越大越好**：延迟会随 N 线性增长，收益却会递减。
- **把 reranker 分数当成通用的绝对阈值**：不同模型、不同查询类型的分数分布不同，必须标定。
- **LLM 重排适用于所有场景**：在高 QPS、低延迟的场景下成本过高，而且需要处理位置偏差和输出格式错误。
- **只看相关性**：忽略版本、时效、权限等业务约束，结果虽然相关，却已经过期。

## 面试视角

- 高频问法：
  - “为什么需要 reranker？bi-encoder 和 cross-encoder 有什么区别？”（→ `q.rag.0010`）
  - “加了 rerank 之后延迟超标怎么办？召回多少、保留多少怎么定？”（→ `q.rag.0011`）
  - “用 LLM 做重排有哪些方式和风险？”（→ `q.rag.0012`）
- 回答框架：**漏斗动机（召回求全，精排求准） → 三类模型的交互方式与成本 → 召回上限 → N 和 k 的确定方法 → 延迟优化 → LLM 重排的范式与风险**。

## 动手

- **20 分钟漏斗拐点实验**：在 `ex.rag.naive-to-hybrid`（`exercises/rag/naive-to-hybrid/`）产出的混合检索候选列表之上，接入一个轻量开源 Cross-Encoder（或用本地脚本模拟延迟与分数分布），分别设置 `N = 20, 50, 100`，统计重排前后的 `MRR`、`nDCG@5` 与 P95 耗时，亲手画出“效果增益 vs 精排延迟”拐点曲线，并按上文 `rerank_prod` 加上 `timeout_ms` 降级回退和首尾重排逻辑。
- **延伸阅读与辨析**：OpenAI Cookbook 的 `Search_reranking_with_cross-encoders.ipynb` 示例值得一看，但要注意它的“cross-encoder”其实是用 few-shot 提示加 Yes/No 对数概率实现的 LLM pointwise 重排，而不是专门训练的 BERT 类交叉编码器；可对比它与开源交叉编码器在延迟与成本上的量级差异。

## 参考来源

- [Passage Re-ranking with BERT](https://arxiv.org/abs/1901.04085) — `src.paper-monobert`（cross-encoder 重排的代表工作）
- [ColBERT: Efficient and Effective Passage Search via Contextualized Late Interaction over BERT](https://arxiv.org/abs/2004.12832) — `src.paper-colbert`（延迟交互与 MaxSim）
- [Is ChatGPT Good at Search? Investigating Large Language Models as Re-Ranking Agents](https://arxiv.org/abs/2304.09542) — `src.paper-rankgpt`（LLM listwise 重排与排序蒸馏）
- [BEIR](https://arxiv.org/abs/2104.08663) — `src.paper-beir`（重排序与延迟交互模型的零样本效果及成本）
- [Lost in the Middle](https://arxiv.org/abs/2307.03172) — `src.paper-lost-in-the-middle`（上下文位置效应）
- [OpenAI Cookbook · Search reranking with cross-encoders](https://github.com/openai/openai-cookbook/blob/main/examples/Search_reranking_with_cross-encoders.ipynb) — `src.openai-cookbook`（用 LLM 做 pointwise 相关性打分的重排示例）
- [Claude Cookbooks · Retrieval Augmented Generation](https://github.com/anthropics/claude-cookbooks/tree/main/capabilities/retrieval_augmented_generation) — `src.claude-cookbooks`（用 LLM 重排的示例与评测）
