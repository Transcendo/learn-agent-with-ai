---
id: rag.evaluation
title: RAG 评测
level: L2
prerequisites: [rag.retrieval]
tags: [rag-eval, recall-at-k, mrr, ndcg, faithfulness, groundedness, ragas, llm-as-judge, eval-set]
interview_weight: high
sources:
  - id: src.paper-ragas
  - id: src.paper-ares
  - id: src.claude-cookbooks
    path: capabilities/retrieval_augmented_generation/guide.ipynb
  - id: src.openai-cookbook
    path: examples/evaluation/Evaluate_RAG_with_LlamaIndex.ipynb
  - id: src.paper-rag-survey
related_questions: [q.rag.0015, q.rag.0016, q.rag.0017]
related_exercises: [ex.rag.naive-to-hybrid, ex.rag.debug-recall-collapse]
status: reviewed
updated: 2026-12-18
---

## TL;DR

RAG 评测要把**检索**和**生成**拆开来看。检索看相关资料有没有被找回来、排得靠不靠前（recall@k、MRR、nDCG）；生成看答案是否忠实于检索内容（faithfulness）、是否回答了问题（answer relevance）、是否正确（correctness）。分层评测才能定位问题出在哪一环。再配合一个固定、版本化的评测集，每次改动都用数据说话。

## 为什么需要它

- **端到端的对错无法定位问题**：答错了，可能是没召回、排序靠后、模型没有用上资料，也可能是知识库里本来就没有。
- **可调的参数很多**：切分、embedding、k 值、混合检索权重、rerank、提示词、模型……没有评测，调参就只能靠感觉。
- **防止回归**：修好一个 bad case，可能让另一类问题变差。
- **上线后的监控**：数据在更新，用户问题的分布也在变化，质量需要持续追踪。

## 核心原理

**评测对象之间的关系**：Q = 问题，C = 检索到的上下文，A = 答案，G = 参考答案或参考证据。

| 维度 | 比较对象 | 回答的问题 |
|---|---|---|
| 上下文召回（context recall） | C ↔ G 证据 | 需要的资料找回来了吗？ |
| 上下文相关性 / 精度（context relevance / precision） | Q ↔ C | 找回来的内容有多少是相关的？相关的是否排在前面？ |
| 忠实度（faithfulness / groundedness） | A ↔ C | 答案中的每个陈述都有资料支撑吗？ |
| 答案相关性（answer relevance） | A ↔ Q | 是否切题，有没有答非所问或回避问题？ |
| 正确性（correctness） | A ↔ G | 和参考答案一致吗？ |

**检索指标**（需要为每个问题标注相关证据）：

```text
Recall@k    = |相关 ∩ 前k个| / |相关|            —— 需要的资料找全了多少
Precision@k = |相关 ∩ 前k个| / k                 —— 前 k 个中有多少噪声
Hit@k       = 前 k 个中至少有一个相关结果的问题占比
MRR         = mean( 1 / 第一个相关结果的名次 )    —— 第一个相关结果排得有多靠前；没有命中的问题记 0
nDCG@k      = DCG@k / IDCG@k,  DCG@k = Σ_{i=1..k} rel_i / log2(i + 1)   —— 支持分级相关性，越靠前权重越高
              IDCG@k 是把相关文档按理想顺序排列时的 DCG@k，所以 nDCG 在 0 到 1 之间
              另一种常见写法把增益换成 (2^rel_i − 1)，更强调高相关等级；比较时要统一口径
```

```python
def recall_at_k(retrieved, relevant, k):
    if not relevant:                             # 无答案问题没有相关证据，recall 无定义，应单独统计
        raise ValueError("relevant is empty")
    return len(set(retrieved[:k]) & relevant) / len(relevant)

def mrr(runs):                                   # runs: [(retrieved_ids, relevant_set), ...]
    total = 0.0
    for retrieved, relevant in runs:
        rank = next((i for i, d in enumerate(retrieved, 1) if d in relevant), None)
        total += 1.0 / rank if rank else 0.0
    return total / len(runs)
```

**生成指标**通常需要用 LLM 当评委（LLM-as-a-Judge，见 `eval.llm-as-judge`）：

- **忠实度**：把答案拆成原子陈述，逐条判断能否从上下文推出，得分 = 被支持的陈述数 ÷ 总陈述数（RAGAS 的思路）。
- **答案相关性**：RAGAS 论文的做法是根据答案反向生成若干个问题，计算这些问题与原问题的相似度。也可以直接让评委打分。
- **正确性**：与参考答案或要点比对，可以用评委判断，也可以对事实型答案做规则匹配。
- **引用准确性**：答案中标注的每个引用，是否真的支持对应的那句话。

**两类自动化评测框架**：

- **RAGAS**：主打**无需人工标注参考答案**的评测，覆盖上下文相关性、忠实度、答案相关性等维度。开源库中的指标名称和实现会随版本变化，使用前要看清当前定义。
- **ARES**：用合成数据微调轻量的评委模型，再用少量人工标注，通过预测驱动推断（prediction-powered inference，PPI）校正评委误差，给出置信区间。

## 关键细节与变体

**评测集的构建**：

- 来源：真实用户问题（日志、工单、FAQ）最有代表性；领域专家出题可以覆盖关键场景；用 LLM 根据文档合成问题速度快，但问题往往偏抽取式，措辞也贴近原文，**必须人工审核和改写**。
- 每条样本包含：问题、参考答案或要点、支撑证据、类别标签。证据最好用“文档 ID + 原文片段或页码”标注，而不是 chunk ID，否则重新切分后标注就失效了。
- 覆盖面：单跳、多跳、对比、表格或数值、时效性、**无答案**（知识库中没有的问题）、越权和对抗性问题。
- 管理：开发集和留出测试集分开，评测集要版本化，持续把线上 bad case 加进来。

**线上评估**：用户反馈（点赞或点踩、追问率）、拒答率、引用点击、人工抽检，同时监控延迟和成本。还可以对线上流量抽样，用离线评委打分，持续追踪质量。

## 工程实践与权衡

- **先校准评委，再信任评委**：抽样做人工标注，计算评委与人工的一致率；分析不一致的样本，据此修改评判提示词。固定评委模型、提示词版本和温度，并记录在评测结果中。
- **关注评委的已知偏差**：位置偏差、偏好更长的答案、偏好与自己风格相近的输出。可以构造扰动样本（故意插入无依据的陈述），检验评委能否发现。
- **成本分层**：每次提交只跑小规模的快速回归集；发布前跑完整评测集；线上持续抽样评估。
- **对比要看显著性**：评测集较小时，两个方案的差异可能只是噪声。可以用 bootstrap 置信区间或配对比较来判断，并且要分类别查看结果，因为平均分会掩盖某一类问题的失败。
- **组件指标和端到端指标都要看**：检索指标提升不一定带来端到端提升，反过来也一样。
- **trace 是评测的基础设施**：每个样本都要能回放查询、改写结果、召回内容、提示词和答案（→ `infra.observability`）。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：绑定脆性 chunk_id + 只算混合总均值 + 把无答案题塞进 Recall（或崩溃）
def eval_rag_bad(pipeline, gold_cases):
    hits = []
    for c in gold_cases:
        top5_ids = [x.chunk_id for x in pipeline.retrieve(c.query)[:5]]  # 隐患1：一改切分，标注全废
        hits.append(len(set(top5_ids) & set(c.gold_chunk_ids)) / len(c.gold_chunk_ids))  # 隐患2：无答案题 ZeroDivisionError
    return {"overall_recall": sum(hits) / len(hits)}                     # 隐患3：总均值掩盖表格/多轮切片崩塌

# Production Pattern：原文证据锚点防切分失效 + 分切片统计 + 无答案拒答单独建账 + 门禁阻断
def eval_rag_prod(pipeline, gold_cases, min_overall=0.85, min_slice=0.75):
    by_slice, abstain_ok, abstain_n = defaultdict(list), 0, 0
    for c in gold_cases:
        out = pipeline.run(c.query, c.history)
        if not c.evidence_specs:                                         # 无答案题单独算拒答准确率
            abstain_n += 1; abstain_ok += int(out.abstained); continue
        matched = sum(                                                   # 同一块命中 doc_id 且含全部原文锚点
            any(h.doc_id == sp.doc_id and all(a in h.text for a in sp.must_contain) for h in out.top5)
            for sp in c.evidence_specs
        ) / len(c.evidence_specs)
        by_slice[c.slice].append(matched)
    slice_scores = {k: sum(v) / len(v) for k, v in by_slice.items()}
    overall = sum(sum(v) for v in by_slice.values()) / sum(len(v) for v in by_slice.values())
    gate_pass = overall >= min_overall and all(s >= min_slice for s in slice_scores.values())
    return {"gate_pass": gate_pass, "overall_recall5": overall, "slices": slice_scores,
            "abstention_acc": abstain_ok / abstain_n if abstain_n else None}
```

### 工程参考量级

以下为 RAG 离线评测集分层体量、自动评委调用成本与典型生产门禁的参考量级与可推导公式（非特定论文跑分）：

| 评测层级 / 维度 | 典型工程量级 / 推导公式 | 工程解读 |
|---|---|---|
| **PR 快速冒烟集** | `30–50` 条（95% CI 半宽最保守约 `±14–18 pp`） | 仅作大事故拦网，**必须按核心切片配齐**（正文、表格/代码、精确码、多轮、无答案），切忌只测单轮正文 |
| **发版回归黄金集** | `150–300` 条（单切片 `≥ 30–50` 条；配对评测可分辨约 `7–10 pp`） | 每次重要切分/检索/提示词改动必跑，配合留出集防调参过拟合 |
| **大版本架构选型留出集** | `500–1,000` 条（95% CI 半宽约 `±3–4 pp`，含 `10%–20%` 无答案与越权对抗题） | 评估更换 Embedding、引入 Rerank 或 GraphRAG 的真实净增益 |
| **检索评测 vs 生成评委成本** | 检索指标（Recall/MRR/nDCG）：`0` LLM 调用、毫秒级；RAGAS 式多维评委：`3–5` 次 LLM 调用/样本 | `300` 条回归集跑一次完整生成评委需 `900–1,500` 次 LLM 调用（约 `2M–5M` tokens），因此 CI 中应**全量必跑检索指标、分层触发生成评委** |
| **常见生产质量门禁参考** | 送精排前 `Recall@50 ≥ 0.90–0.95`；送生成 `Recall@5 ≥ 0.80–0.90`；忠实度 `≥ 0.90`（高合规 `≥ 0.95–0.98`）；评委与人工校准 $\kappa \ge 0.75$ | 检索召回决定系统上限，先守住 `Recall@k` 切片不退化，再用校准过的评委把关忠实度与无答案拒答率 |

## 常见误区

- **只看端到端准确率，或只看检索指标**：前者无法定位问题，后者无法反映用户体验。
- **把忠实度当作正确性**：答案可能忠实于一份过时或错误的文档。
- **用 LLM 合成评测集后不审核，还用同一个模型当评委**：题目会偏简单，评判也可能带有系统性偏差。
- **反复在同一个评测集上调参**：结果会过拟合评测集，需要保留一个不参与调参的测试集。
- **评测集里没有无答案问题**：这样永远测不出系统会不会“编”。

## 面试视角

- 高频问法：
  - “怎么评估一个 RAG 系统？检索和生成分别看什么指标？”（→ `q.rag.0015`）
  - “没有标注数据，怎么从零构建评测集？”（→ `q.rag.0016`）
  - “用 LLM 评忠实度，怎么实现？怎么保证评委可信？”（→ `q.rag.0017`）
- 回答框架：**分层（检索、生成、端到端、线上） → 每层的指标及定义 → 评测集的来源与结构 → 自动评委的实现与校准 → 统计显著性与回归流程 → 用 bad case 闭环迭代**。

## 动手

- **检索指标基线实验 `ex.rag.naive-to-hybrid`**（`exercises/rag/naive-to-hybrid/`，约 60 分钟，纯 Python 标准库）：从零实现 `recall_at_k`（含空 `relevant` 保护），在 10 条带标注查询上对比 BM25、字符 n-gram 稠密检索与 RRF 混合检索，并用 `python3 compare.py -v` 逐题定位召回差异；可按进阶任务自行补齐 `MRR` 与 `nDCG@k`。
- **生产切片评测与防退化实验 `ex.rag.debug-recall-collapse`**（`exercises/rag/debug-recall-collapse/`，约 60 分钟）：亲历“CI 冒烟测试只测单轮正文全绿、线上 `Recall@5` 却从 `0.85` 暴跌至 `0.42`”的事故现场；学习其用 `EvidenceSpec(doc_id, must_contain)` 摆脱脆性 `chunk_id` 的标注设计，并运行 `python3 demo.py -v` 查看 4 个切片的分维度指标与逐阶段诊断 trace。
- **端到端与忠实度校准练习**：参考 Claude Cookbooks 的 RAG guide，为自己的知识库准备 20–30 条带原文证据标注的样本（含 3–5 条无答案题），先跑通 `Recall@5`、`MRR` 与无答案拒答率，再抽检 10–15 条答案做人工忠实度标注并核对 LLM 评委的一致率。

## 参考来源

- [Ragas: Automated Evaluation of Retrieval Augmented Generation](https://arxiv.org/abs/2309.15217) — `src.paper-ragas`（无需参考答案的忠实度、答案相关性、上下文相关性）
- [ARES: An Automated Evaluation Framework for RAG Systems](https://arxiv.org/abs/2311.09476) — `src.paper-ares`（轻量评委 + 少量人工标注的 PPI 校正）
- [Claude Cookbooks · Retrieval Augmented Generation](https://github.com/anthropics/claude-cookbooks/tree/main/capabilities/retrieval_augmented_generation) — `src.claude-cookbooks`（检索指标与端到端指标的实现）
- [OpenAI Cookbook · Evaluate RAG with LlamaIndex](https://github.com/openai/openai-cookbook/blob/main/examples/evaluation/Evaluate_RAG_with_LlamaIndex.ipynb) — `src.openai-cookbook`
- [Retrieval-Augmented Generation for Large Language Models: A Survey](https://arxiv.org/abs/2312.10997) — `src.paper-rag-survey`（RAG 评测维度综述）
