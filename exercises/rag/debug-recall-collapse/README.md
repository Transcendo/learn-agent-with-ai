---
id: ex.rag.debug-recall-collapse
title: 生产排障沙盒：排查 RAG 升级后 Recall@5 从 0.85 暴跌至 0.42
topics: [rag.chunking, rag.retrieval, rag.query-transform]
difficulty: 3
time_min: 60
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

这是一个**故障系统排障沙盒（Broken-System Debugging Sandbox）**，不是填空题。`starter/` 提供一套**完整可运行**的离线混合检索（Hybrid Retrieval）RAG 管道，模拟 CloudMesh 内部技术文档检索服务从 `v2.3` 升级到 `v2.4` 后发生的 P1 事故：**离线与线上抽样 Recall@5 从 0.85 暴跌至 0.42，而常规单轮正文查询的 CI 冒烟测试却全部通过**。

你将像真实值班工程师一样阅读事故简报（`incident_report.txt`）、运行诊断脚本（`demo.py -v`）观察逐阶段 trace，并在 `pipeline.py` 中定位并修复 **3 处相互叠加的生产缺陷**：

1. **文档切分缺陷（`rag.chunking`）**：固定字符窗口硬切导致 Markdown 表格表头与数据行断裂、围栏代码块被腰斩、章节标题上下文丢失。
2. **排名融合缺陷（`rag.retrieval`）**：倒数排名融合（Reciprocal Rank Fusion, RRF）名次偏移与分数覆写错误，导致 BM25 与稠密检索双路命中的候选反被压出 Top-5。
3. **多轮查询改写缺陷（`rag.query-transform`）**：盲目拼接上一轮助手回复，既丢失多轮指代/省略场景下的原实体，又污染显式切换话题的独立查询。

完成后，Recall@5 将从 **0.42** 恢复至 **>= 0.85**（参考修复可达 **1.00**），且全部 16 条自动化测试通过。

## 背景

### 事故全景与故障链路

`v2.4` 升级合并了 3 个“看似合理”的改动（PR #418 / #421 / #425）。由于 CI 冒烟集只测了单轮正文问答与纯错误码直查，升级顺利上线，随后 4 类评测查询的表现出现明显分化：

```mermaid
flowchart LR
  U["用户查询 + 对话历史"] --> RW["rewrite_query\n[Bug 3] 盲拼助手回复\n丢失 user 实体 / 污染新话题"]
  D["8 篇 Markdown 文档"] --> CK["chunk_markdown\n[Bug 1] 180 字硬切\n切断表格与代码块 / 丢标题"]
  CK --> BM["BM25Index\n(稀疏精确匹配)"]
  CK --> DN["DenseIndex\n(字符 n-gram TF-IDF 近似稠密)"]
  RW --> BM
  RW --> DN
  BM --> F["rrf_fuse\n[Bug 2] 0-based + 覆写(=)\n后一路覆盖前一路高排名"]
  DN --> F
  F --> EV["Top-5 证据 Recall@5\n0.85 -> 0.42 (P1 告警)"]
```

**为什么必须同时修齐 3 处缺陷？** 在本沙盒的 12 条回归评测集上，3 处缺陷对应 3 组相互正交的失败模式：

| 故障状态 | `baseline_prose` | `table_and_code` | `hybrid_exact_code` | `multi_turn_coref` | Overall Recall@5 |
|---|---:|---:|---:|---:|---:|
| `starter`（3 处缺陷并存） | 3/3 (1.00) | 0/3 (0.00) | 1/3 (0.33) | 1/3 (0.33) | **0.42 (5/12)** |
| 仅修复 1 处（任意） | 3/3 | — | — | — | 0.58 – 0.67 |
| 仅修复 2 处（任意组合） | 3/3 | — | — | — | 0.67 – 0.83（仍 `< 0.85`） |
| **修复全部 3 处** | **3/3 (1.00)** | **3/3 (1.00)** | **3/3 (1.00)** | **3/3 (1.00)** | **1.00 (12/12)** |

### 为什么评测用“原文证据锚点”而不是 `chunk_id`？

与真实生产评测最佳实践一致（见 `rag.chunking`），修改切分策略会让全部 `chunk_id` 发生变化。因此 `eval_queries.py` 采用 `EvidenceSpec(doc_id, must_contain)` 定义标准答案：只要 Top-5 中**同一个检索块**同时属于目标 `doc_id` 且包含全部必需原文锚点（例如表头列名 + 目标数据行，或完整函数签名 + 核心逻辑），才算有效命中。这样既不绑定脆性的块编号，又能如实暴露“表头和数据行被切散”带来的生成上下文缺失。

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `pipeline.py` | 完整离线混合检索管道（含 3 处生产缺陷，均位于 `chunk_markdown`、`rrf_fuse`、`rewrite_query`） | **要** |
| `incident_report.txt` | 事故简报 `INC-2026-1142`：升级前后遥测快照与 3 条线上坏例 trace | 不用，排障起点 |
| `corpus.py` | 8 篇 CloudMesh 内部 Markdown 技术文档与服务实体表 `SERVICE_ENTITIES` | 不要改 |
| `eval_queries.py` | 12 条覆盖 4 类场景的离线回归评测用例 `EVAL_CASES` | 不要改 |
| `demo.py` | 诊断脚本：输出分维度 Recall@5 与逐题检索 trace（支持 `-v`） | 不用，随时运行 |
| `tests/test_recall_collapse.py` | 16 条单元测试与端到端回归测试 | 不用 |

### 接口约定

不要修改 `pipeline.py` 中已有函数名、参数签名与数据结构（`Chunk`、`EvidenceSpec`、`EvalCase`、`RAGPipeline`、`BM25Index`、`DenseIndex`、`evaluate_pipeline`）。你需要修复的 3 个函数契约如下：

| 函数 | 预期行为 |
|---|---|
| `chunk_markdown(doc_id, text, max_chars=480) -> List[Chunk]` | 按 Markdown 结构切分：① 维护 `#` / `##` / `###` 标题栈并填充 `heading_path`，将章节标题路径作为前缀注入 `chunk.text`；② 围栏代码块（`` ```...``` ``）原子保留，不在代码中间切断；③ Markdown 表格在小表时整表作为一块，超过 `max_chars` 时仅在数据行边界拆分，且**每个子块都重复表头与分隔行**；④ 普通正文按段落/自然边界打包。 |
| `rrf_fuse(rankings, k=60) -> List[Tuple[str, float]]` | 名次从 **1** 开始（`1 / (k + rank)`）；跨路**累加**（`+=`）而非覆写；单路内若出现重复 ID 只计其最高名次；按分数降序排列，同分按 `chunk_id` 升序。 |
| `rewrite_query(query, history, known_entities=None) -> str` | ① `history` 为空时返回 `query.strip()`；② 当前查询已显式提及主体实体且不含未消解指代时（独立问题 / 话题切换），原样返回不混入历史噪声；③ 含指代词（如“它”“该服务”“这个网关”）或省略主语的追问时，逆序从对话历史提取最近活跃实体（**优先扫描 `user` 轮次**，避免被助手旁引实体劫持），补全到查询中且不拼接无关助手套话。 |

## 步骤

1. **复现事故**：阅读 `incident_report.txt`，然后在工作目录下运行：
   ```bash
   python3 demo.py -v
   ```
   确认当前 `Overall Recall@5 = 0.42 (5/12)`，并观察 `Q04`、`Q09`、`Q10`、`Q12` 的诊断 trace。
2. **确认基线测试与失败测试**：运行完整测试套件：
   ```bash
   python3 -m unittest discover -s tests -t .
   ```
   你会看到 `TestBaselineHealth` 的 2 条基线测试已经通过，其余 14 条测试精准暴露了 3 个模块的缺陷。
3. **修复 Bug 1（`chunk_markdown`）**：实现结构感知 Markdown 切分，用以下命令单独验证：
   ```bash
   python3 -m unittest tests.test_recall_collapse.TestStructureAwareChunking
   ```
   再跑一次 `python3 demo.py`，观察 `table_and_code` 从 `0.00` 跃升至 `1.00`，Overall Recall@5 升至 `0.67`。
4. **修复 Bug 2（`rrf_fuse`）**：修正名次基数、跨路累加与单路去重，用以下命令单独验证：
   ```bash
   python3 -m unittest tests.test_recall_collapse.TestRRFFusion
   ```
   再跑 `python3 demo.py`，观察 `Q08`/`Q09` 在 BM25(#1) + Dense(#7–#8) 双路累加后重新进入 Top-5，Overall Recall@5 升至 `0.83`（仍低于 `0.85` 门槛！）。
5. **修复 Bug 3（`rewrite_query`）**：实现多轮实体抽取、指代/省略改写与话题切换隔离，用以下命令单独验证：
   ```bash
   python3 -m unittest tests.test_recall_collapse.TestMultiTurnQueryRewrite
   ```
6. **全量验收**：运行全部测试和诊断脚本：
   ```bash
   python3 -m unittest discover -s tests -t .
   python3 demo.py -v
   ```
   确认 16 条测试全部通过，Overall Recall@5 `>= 0.85`（达到 `1.00`）。

## 验收标准

- `tests/test_recall_collapse.py` 中的 **16 条测试全部通过**（含自定义表格/代码块、未知实体 `Zephyr`、多轮实体切换 `Orion -> Atlas` 以及 `Chronos` 代码块等防硬编码测试）
- `python3 demo.py` 输出 `Overall Recall@5 >= 0.85`（参考实现为 `1.00 (12/12)`），且 4 个分类无退化
- 能结合事故复盘口头回答以下问题：
  - 为什么升级前 CI 冒烟测试全部通过，线上 Recall@5 却直接腰斩？如何重构回归评测集防止同类事故再次溜进生产？
  - 为什么 `rrf_fuse` 把 `+=` 误写成 `=` 时，纯错误码直查 `Q07` 仍然排第 1，而带症状描述的 `Q08`/`Q09` 却掉出了 Top-5？
  - 在多轮对话改写中，为什么提取活跃实体要优先看 `user` 轮次而不是只看最后一条 `assistant` 回复？话题切换时做错改写会有什么后果？
  - 为什么离线评测集应当基于“文档 ID + 原文证据锚点”标注，而不是把测试集写死在 `chunk_id` 上？

## 提示（按需逐条给出）

1. **先看 `demo.py -v` 的 `Q08`/`Q09`**：对比 `bm25 top5`、`dense top5` 和 `fused top5`，你会发现 `helios_vector#c0` 在 BM25 排第 1，在 Dense 排第 9，结果在 `rrf_fuse` 中被第二路（Dense）的循环覆写了分数。
2. **`rrf_fuse` 的两处坑**：`enumerate(ranking)` 默认从 0 开始，需要改成 `enumerate(ranking, start=1)`；累加应写 `scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)`，并用一个 `seen` 集合避免单路内重复 ID 重复加分。
3. **`chunk_markdown` 状态机思路**：逐行扫描文档最清晰——遇到 `` ``` `` 进入代码块直到闭合围栏，整块输出；遇到 `#` 标题先 flush 正文再更新标题栈；遇到 `|` 行且下一行匹配 `|---|---|` 分隔行时，一次性收集表头、分隔行和所有连续数据行。
4. **大表按行拆分重复表头**：记 `table_header = f"{header_line}\n{sep_line}"`。逐行往当前 `batch` 追加，若 `len(prefix) + len(table_header) + len(rows) > max_chars` 且 `batch` 非空，就先把 `table_header + batch` 输出成一块，再以当前行开启新 `batch`。注意单行本身超长时不要丢弃。
5. **`rewrite_query` 区分三类多轮输入**：
   - 先从当前 `query` 抽实体，并检查是否包含指代词（`它`、`该服务`、`这个服务`、`这个网关` 等）。
   - 如果 `query` **已有实体且无指代词**（如 `Q12` 切换到 `Vega`），直接原样返回，千万不要碰它。
   - 如果含指代词，用历史活跃实体替换指代词；如果既无实体也无指代词（如 `Q11`“那内存超限触发 OOM 时怎么降级保活？”），把活跃实体拼到查询前即可。
6. **实体抽取泛化（防硬编码）**：除了匹配传入的 `known_entities`（不区分大小写且带词边界），没有命中时可以用正则兜底提取 TitleCase 服务名（如 `Zephyr`），注意避开 `OOM`、`HTTP`、`API` 这类全大写技术缩写。
7. **多轮实体切换**：逆序遍历 `history` 时，先找最近一条包含实体的 `user` 消息并取其中最后出现的实体；只有所有 `user` 消息都不含实体时，才退回到 `assistant` 消息。这样可以防止助手回复中顺带提到的其他服务（如“调度侧可由 Orion 触发”）劫持主语。

## 进阶（可选，适合面试追问）

- **检索粒度与生成粒度解耦**：表格拆分成多块后，检索命中子表时能否通过 `parent_id` 回溯整张表或整个章节送给 LLM（Parent-Child / Small-to-Big）？需要考虑什么上下文预算约束？
- **RRF 的局限与加权/精排**：如果业务中精确错误码查询权重远高于语义查询，可以给 RRF 加上路权重 `w_bm25 / (k + rank)`，或在 RRF Top-30 后接 Cross-Encoder Reranker。如何用离线评测确定权重与重排截断深度？
- **确定性改写 vs LLM 改写**：本实验用规则实现零延迟、确定性的指代消解；真实生产中遇到复杂隐喻、多实体对比或跨语言追问时，往往会引入小模型改写 + “始终保留原查询一路”做 RRF 兜底（见 `rag.query-transform`）。如何评估改写漂移（query drift）与 P99 延迟代价？
- **把排障沉淀为 CI 防线**：如果让你负责这次事故的复盘（Postmortem），你会如何把 `table_and_code`、`hybrid_exact_code`、`multi_turn_coref` 拆成可观测的分维度在线指标，以及如何在发布流水线里配置自动阻断门禁？
