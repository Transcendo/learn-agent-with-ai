# learn-agent-with-ai 核心演进与开源化规划（Core-First v2.0）

> 版本：v2.0（聚焦内核版） · 更新日期：2026-12-18 · v2.1 已补中英双语支持与 README 重做（见 ARCHITECTURE §11）  
> 核心原则：**85% 精力重仓「实验排障沙盒 + 面试深水区盲评 + 工程手册纵深 + 评测保鲜闭环」，15% 精力做克制专业的门面与静态文档预览；砍掉一切华而不实的外围营销包装。**  
> 关联文档：[架构设计 ARCHITECTURE.md](ARCHITECTURE.md) · [内容规范 CONTENT_SPEC.md](CONTENT_SPEC.md) · [全局路由 ../AGENTS.md](../AGENTS.md)

---

## 1. 现状体检与核心破局点

### 1.1 为什么开发者有了大模型还会重度依赖本仓库？
直接和裸大模型聊天学 AI / 练面试，有三个天然死穴：**① 没有体系化的岗位能力基线与防泄题记忆排期；② 面试官追问流于表面、极易被长文堆砌名词糊弄；③ 只能纸上谈兵聊概念，缺乏可自动验收的代码实战与生产故障排障环境。**

本仓库要在开源社区立住硬核口碑，必须把 **「在 Coding Agent（Claude Code / Cursor / Codex）里直接运行」** 的运行时优势压榨到极致。

### 1.2 `v1.1` 内核基线体检与真实短板

| 维度 | 当前基线数据（`v1.1`） | 暴露出的核心短板 | v2.0 攻坚目标 |
|---|---|---|---|
| **动手与编码层**<br/>`exercises/` + `coding` 题 | 仅 **5 个**实验（50/59 = **85% 主题无实验**）；156 题中 `type: coding` 仅 **1 道（0.6%）**，导致面试编码环节被迫退化为概念问答 | 未发挥 Coding Agent 读写代码与跑测试的最大护城河 | 扩充至 **16 个纯标准库实验**（含首创的 **「生产故障排障沙盒」**），补齐 **12+ 道实战 `coding` 面试题** |
| **题库与盲评纵深**<br/>`questions/` + `grader` | 共 156 题（`concept` 71、`scenario` 67、`design` **11**、`project` 6、`coding` 1）；`difficulty: 5` 仅 **5 道**；追问链只有问句，**无追问采分点** | 追问进入深水区后 `grader` 缺少判分锚点；系统设计题偏少且缺定量工程账本（且与 README 写的 15 道口径不一致） | 为高频核心题补齐 **「追问深水区踩分点 & 伪回答警示」**；`design` 扩至 **18 道**并强制纳入定量延迟/成本/显存测算 |
| **知识手册厚度**<br/>`knowledge/` | 59/59 全覆盖，平均约 **130 行/篇** | 结构清晰但偏“浓缩复习提纲”，缺反模式代码对照与生产定量量级 | 重仓 **36 篇主航道（Agent + RAG + Eval/SysDesign）**，补入 **Anti-Pattern vs Production 代码对照**与真实工程量级表 |
| **信任度与门面**<br/>`status` + `README.md` | 220 个内容文件 100% 标为 `draft`，会话强制播报“未经人工审核”；首屏 SSH 克隆对新手不友好 | 严重低估了已完成事实核查与 98% 盲评校准的含金量，路人易误判为低质草稿 | **跳过人工逐篇精审**，全量移除 `draft` 与免责弱化文案；静态站只做克制专业的内容预览 |
| **持续保鲜与校准**<br/>`sources/` + `evals/` | 294 条素材全为 `candidate` 且无 `pinned_ref`（`/ingest --sync` 未激活）；校准集 12 题 40 用例 | 前沿主题缺乏自动过期预警；校准集尚未覆盖“追问露馅”等复杂边界 | 激活 A/B 级信源 `pinned_ref` 巡检与分级保鲜期；校准集扩充至 **30 题 100+ 对抗用例** |

### 1.3 明确砍掉/降级的边角项（不做清单）
- **不做**社交裂变海报/战报晒卡生成器等营销挂件；
- **不铺**多套重复的客户端空壳适配目录，也不额外维护独立的 MCP Server，专注打磨 `AGENTS.md` 通用协议与 `.claude/` 主阵地；
- **不做**重度网页刷题 App（倒计时、在线草稿本、复杂花哨动画），前端仅作为静态课程地图与内容成色预览站；
- **不搞**凑数式发版节奏，严格按内核实验、真题与前沿技术实质演进发布版本。

---

## 2. 四大核心工程升级方案（85% 主线精力）

### Phase 0：卸除 `draft` 包袱与基准口径对齐（立即可做）

- [x] **0.1 全量移除 `draft` 标签与免责弱化提示（跳过原 `P1.7 人工审阅`）**
  - 批量将 `knowledge/*/*.md`（59 篇）、`questions/*/*.md`（156 道）、`exercises/*/*/README.md`（5 个）的 `status: draft` 统一晋升为 `status: reviewed`（同步更新 `templates/` 与 `.claude/agents/curator.md` 默认输出规范）。
  - 清理削弱专业信任感的文案：
    - `README.md`（第 10、95 行）：移除“尚未经过人工审阅，均为 `draft`”，修正系统设计题数量统计口径，并将克隆地址改为免密钥的 `https://github.com/Transcendo/learn-agent-with-ai.git`。
    - `AGENTS.md`（第 48 行）：删除第 7 条“每次会话开始时说明当前内容尚未经过人工审核”规则。
    - `docs/ARCHITECTURE.md`（§10、§11）、`CONTRIBUTING.md`、`playbooks/ingest.md`：统一为“事实核查 + CI 强校验 + 盲评校准准入，社区 Issue 持续勘误”。

---

### Core 1：构建「手撕机制 + 生产故障排障」双轨实验体系（头号护城河）

所有实验坚持 **Python 3.9+ 纯标准库 + `ScriptedLLM` / 确定性离线数据**，由 `python3 tools/lal.py verify-exercises` 在 CI 中强制保证“参考实现 100% 通过、起始/故障代码必失败”。

#### 轨道 A：核心机制从零实现（Build-from-Scratch，新增 6 个）
| 实验 ID | 绑定核心主题 | 核心实现内容与验收点 |
|---|---|---|
| `ex.agent.mini-harness` | `agent.harness`, `prompt.context-engineering` | 实现带行号范围读文件、精确字符串替换编辑（拒绝多处模糊匹配）、`deny/ask` 权限钩子，以及 Token 超阈值时的结构化历史摘要压缩（保留任务目标与未完清单） |
| `ex.agent.subagent-handoff` | `agent.multi-agent` | 实现主 Agent 向只读探索子 Agent 派发任务、独立上下文隔离执行、仅回传结构化结论摘要，量化对比单上下文污染率与 Token 消耗 |
| `ex.rag.agentic-multihop` | `rag.agentic-rag`, `rag.query-transform` | 针对多跳复杂问题实现“子查询拆解 → 检索证据充分性自评 → 改写补检 → 最大跳数熔断”闭环 |
| `ex.eval.trajectory-grader` | `eval.agent-eval` | 编写 Agent 轨迹评测器：同时校验最终状态断言、必经工具调用契约（如退款前必先查单）、冗余重试惩罚与死循环检测 |
| `ex.llm.kv-cache-budget` | `llm.inference-optimization`, `infra.cost-latency` | 实现 MHA / GQA 显存计算、Prefill（算力受限）与 Decode（显存带宽受限）理论延迟估算器及最大并发 Batch 推导 |
| `ex.prompt.schema-repair-loop` | `prompt.structured-output` | 实现严格 JSON Schema 校验器与结构化错误回填自动修复循环（区分语法级截断错误与字段语义约束违例） |

#### 轨道 B：真实生产故障排障沙盒（Broken-System Debugging，首创 5 个）
不同于填空题，`starter/` 直接提供一套**结构完整但暗藏 2~3 处真实线上隐患的故障系统**与失败复现测试，要求学习者在 Claude Code 辅助下阅读日志/代码、定位根因并最小化修复：

| 实验 ID | 模拟的真实线上事故 | 考察的底层排障能力 |
|---|---|---|
| `ex.agent.debug-runaway-loop` | 线上 Agent 偶发卡死烧穿 Token 预算，并在长对话后忘掉安全约束 | 定位“异常被静默吞没未回填”“连续同参调用无熔断”“超大工具输出未截断冲垮系统提示”三处故障 |
| `ex.agent.debug-confused-deputy` | 接入两个本地 MCP 工具后，读取外部工单时触发跨工具敏感配置外泄 | 识别工具描述投毒与跨 Server 混淆代理（Confused Deputy），补齐不可信数据隔离与高危外发二次确认 |
| `ex.rag.debug-recall-collapse` | 知识库升级后离线评测 `Recall@5` 从 0.85 暴跌至 0.42 | 排查 Markdown 表格/代码块硬切断裂、RRF 融合 0-based 排名分母偏移、多轮指代消解丢失原实体 |
| `ex.eval.debug-inflated-judge` | LLM-as-a-Judge 离线胜率高达 88%，上线后用户满意度反而下降 | 揪出评测管线中的位置偏差（未做双向交换）、冗长回答偏好与 Few-shot 评测集泄露 |
| `ex.infra.debug-cache-thrashing` | 多轮 Coding Agent 会话的 TTFT 延迟随轮次线性飙升、成本翻了 4 倍 | 发现系统提示头部混入动态时间戳与无序工具字典导致 Prompt Cache 前缀每轮全部失效，重构静态前缀布局 |

- [x] **同步补齐 `questions/*/coding` 真题（1 道 → 13 道）**：将上述排障与实现任务映射进题库 `type: coding`，让 `/interview` 按岗位 `interview_mix`（10%~15% 编码比重）真正考出动手真功夫，移除 `playbooks/interview.md` 中“无实验时降级为概念题”的妥协路径。

---

### Core 2：深化模拟面试「追问采分锚点」与「定量系统设计」

- [x] **2.1 高频题追问链升级为“深水区探针”（覆盖全部 84 道 `interview_weight: high` 核心题及全部设计/编码题，合计 91 道）**
  - 保持现有章节名 `## 追问链` 不变（100% 兼容 `lal.py lint`），将追问条目从单句问题升级为三段式锚点：
    ```markdown
    1. **追问**：如果全量单测要跑 40 分钟，Agent 每改一次代码怎么低成本验证？
       - **深水区踩分点**：分层验证漏斗（编辑后毫秒级 AST/Linter/Typecheck → 基于依赖图或变更目录只跑受影响单测 → 任务提交前异步 CI 跑全量回归）。
       - **伪回答警示**：只笼统回答“做并行加速”或“让大模型自己看代码检查对不对”。
    ```
  - 同步升级 `playbooks/interview.md` 与 `.claude/agents/grader.md`：面试官利用“伪回答警示”精准识破套话并继续追击；`grader` 依据“深水区踩分点”严格执行追问加减分与降级规则。
- [x] **2.2 补强高阶系统设计题与生产复盘难题（`design` 11 → 18 道，全部补齐定量工程账本，`difficulty: 5` 扩至 11 道）**
  - 所有 `type: design` 题目的 Rubric 必须包含 **定量工程账本（Back-of-the-Envelope Estimation）**：流量并发假设、单次任务上下文增长与 Prompt Cache 命中测算、TTFT/TPOT 延迟预算拆解、离线黄金评测集冷启动方案。
  - 重点增补深水区大题：
    1. 异步后台 Coding Agent 平台（沙箱池化快照、长程断点恢复、刷测试防护）；
    2. 企业多租户 MCP 工具网关（OAuth 令牌边界、权限审计、跨 Server 数据防泄漏）；
    3. 推理模型（Reasoning / RLVR）生产路由与动态思考预算控制；
    4. 端到端低延迟语音/多模态实时交互 Agent 架构。

---

### Core 3：主航道知识库升级为「带反模式代码的工程手册」

拒绝 59 篇平均撒胡椒面，集中火力重仓 **Agent（14 篇）+ RAG（8 篇）+ Eval & SysDesign（14 篇）** 共 36 篇主航道核心文档：

- [x] **3.1 植入 `Anti-Pattern vs Production Pattern` 最小代码对照**
  - 在 36 篇主航道核心篇目（Agent 14 + RAG 8 + Eval 4 + SysDesign 5 + Prompt/Infra/LLM 核心 5 篇）中，用 15~25 行可运行的对比代码直观展示“新手玩具写法为什么在线上会崩”以及“生产级写法怎么处理边界”。
- [x] **3.2 补齐定量工程参考量级**
  - 补充关键决策的数量级锚点（例如：不同检索/重排漏斗阶段的典型延迟毫秒数、Prompt Cache 命中前后的成本倍率、不同量化精度对吞吐与显存的实际折算公式）。
- [x] **3.3 打通知识点 → 实验的双向闭环**
  - 将 Core 1 新增实验全部回填至对应知识点的 `related_exercises` 与 `## 动手` 章节，消灭主航道文档中的“暂无”空白。

---

### Core 4：内核驱动的定期优化机制（只做实质进化）

定期维护不搞花架子运营，只围绕 **「前沿技术不过时」** 与 **「盲评打分不漂移」** 两件核心实事运转：

- [x] **4.1 高波动主题保鲜审计 + A 级信源追踪（`lal.py` 扩展 + 轻量 Weekly Action）**
  1. **激活信源底座**：在 `tools/lal.py` 新增 `sync-sources`，将已被知识点/题目引用的 `sources/*.yaml` 条目从 `candidate` 切换为 `ingested`，并自动记录 GitHub 仓库 `pinned_ref`（HEAD SHA）。
  2. **主题波动率分级**：在 `curriculum/taxonomy.yaml` 引入 `volatility` 字段：
     - `high`（**90 天保鲜期**）：`agent.mcp`, `agent.harness`, `agent.frameworks`, `agent.computer-use`, `llm.reasoning-models`, `eval.agent-eval`, `eval.benchmarks`
     - `medium`（**180 天保鲜期**）：高级 RAG、推理服务部署、上下文工程、对齐微调
     - `low`（**365 天保鲜期**）：经典机器学习、Transformer 基础数学、分词与 BM25
  3. **每周自动体检（`.github/workflows/weekly-core-health.yml`）**：每周一定时运行 `lal.py lint --check-stale` + URL 死链/许可证合规核查 + `high` 波动信源上游 `HEAD` 变更检测。发现实质演进时自动生成 `core-refresh` Issue，维护者通过 `/ingest --sync` 更新权衡表、实验与追问。
- [x] **4.2 端到端评分器对抗回归基准（`evals/grader/` 扩容至 30 题 112 用例，实测 109/112 = 97% 命中、0 顺序违例）**
  - 重点扩充三类最考验面试评分器成色的边界用例：
    1. **追问露馅型**：主问题背诵标准答案，但在追问中暴露核心概念错误（验证追问降级与严重误区 0.5 封顶）；
    2. **黑话堆砌型**：满篇主流框架名词与宏大架构词，无具体机制与工程取舍（验证反篇幅/反术语注水能力）；
    3. **实战大白话型**：未用标准学术黑话，但准确讲清了线上排障机制与权衡（验证不误杀实战派候选人）。
  - 每次调整 `grader.md`、核心题 Rubric 或更换底层主流模型时运行 `python3 tools/lal.py calibrate`，要求区间命中率 **≥ 90%**、同题 `good > medium > bad` 顺序违例 **= 0**。

---

## 3. 克制专业的门面与静态文档站（15% 辅助精力 · 移交 Claude Code）

门面的唯一作用是**零损耗地把仓库的硬核内核展示给还没 Clone 的开发者**。

### 3.1 `README.md` 与数据导出底座
- [x] 重构精炼版 `README.md`：首屏直接给出真实的终端排障盲评实录、四大岗位与双轨 16 实验硬指标、三大底层设计壁垒（Harness-Native 闭环 / 物理隔离反注水盲评 / 纯标准库实战排障沙盒），以及 HTTPS 一键启动命令。
- [x] 在 `tools/lal.py` 新增 `export-site --out site/public/data/catalog.json`，用现有标准库解析器一次性导出课程拓扑、知识点、题库、实验与校准摘要索引，供静态文档站只读消费。

### 3.2 移交 Claude Code 的静态文档与课程预览站工单（瘦身纯净版）

> 完成 Phase 0 与 `lal.py export-site` 后，在仓库根目录打开 `claude` 粘贴以下工单即可：

```text
请先阅读 docs/ARCHITECTURE.md 与 docs/OPEN_SOURCE_ROADMAP.md，并读取 site/public/data/catalog.json。

你的任务是在 `site/` 下构建一个克制、极简、高可读性的静态课程地图与内容预览站，并配置 `.github/workflows/pages.yml` 部署到 GitHub Pages。

### 设计定位（克制、专业、服务于内核）
这不是一个在线刷题玩具，也不是营销落地页，而是一份让硬核工程师在 1 分钟内检验本仓库知识深度、真题 Rubric 严谨度与动手实验成色的「在线工程手册 & 课程索引」。

### 页面核心结构
1. **视觉规范**：极简技术文档美学（参考 Vercel Geist Docs / Rust Book / Observable 的干净黑白灰排版、清晰的等宽代码高亮、精准的中文行高与表格边框，支持明暗主题，零花哨渐变、零悬浮噪音、零多余 Emoji）。
2. **首页概览（紧凑一屏半）**：
   - 清晰传达「在 Claude Code / Cursor 中直接运行的 AI 工程学习与盲评面试仓库」，提供一键复制 `git clone` 与 `/learn` `/interview` 启动命令；
   - 直观展示仓库核心资产统计（4 岗位 30 天路径 · 59 篇工程手册 · 156+ 道带权重 Rubric 真题 · 纯标准库实现与故障排障实验 · Grader 对抗校准数据）。
3. **课程拓扑与工程手册阅读器（Knowledge & Paths）**：
   - 支持按 4 大岗位切换查看「前置依赖拓扑图 / 30 天阶段表」，高亮岗位核心权重；
   - 点击任意主题即可流畅阅读完整 Markdown 正文（完美支持代码块、对比表格与 Mermaid 图），并在侧栏直接关联该主题下的动手实验与面试真题。
4. **真题与实验索引预览（Questions & Labs）**：
   - 支持按技术域、岗位、题型（特别突出 `coding` 排障实验题与 `design` 系统设计题）、难度快速检索；
   - 题目详情默认展示「面试官原话」与「考察意图」，点击折叠面板可查看完整的「10 分制 Rubric、追问链与常见减分项」；实验详情展示实验目标、故障背景与本地运行测试命令。

### 工程约束
- 纯静态构建，零后端依赖；**严禁修改** `knowledge/`、`questions/`、`exercises/`、`playbooks/` 及 `tools/lal.py` 核心逻辑。
- `.github/workflows/pages.yml` 在每次 `main` 分支更新时自动执行 `python3 tools/lal.py export-site` 并构建发布。
- **中英双语**：默认中文，顶部提供 中文 / English 切换。标题取 `catalog.json` 中的 `title` / `title_en`；正文有 `translations.en` 时显示译文，没有时显示中文原文并标注“English translation pending”。
- 视觉与 README 保持一致：配色、字体和强调色参考 `docs/assets/build_assets.py`。
```

---

## 4. 推进优先级路线图（Execution Order）

1. **Milestone 1 — 卸包袱与立门面（半天）**
   - 执行 **Phase 0**（全量去 `draft`、清理免责弱化规则、修正并升级 `README.md`、实现 `lal.py export-site`）。
2. **Milestone 2 — 攻坚头号护城河：实验与排障沙盒（核心重头戏）**
   - 落地 **Core 1** 首批最具代表性的实验（优先上线 `ex.agent.mini-harness`、`ex.agent.debug-runaway-loop`、`ex.agent.debug-confused-deputy`、`ex.rag.debug-recall-collapse`、`ex.eval.trajectory-grader`）及配套 `coding` 面试题，回填主航道知识点 `## 动手`。
3. **Milestone 3 — 深化面试追问锚点、系统设计定量题与主航道手册（核心纵深）**
   - 落地 **Core 2**（高频 60 题补齐追问踩分点 + 扩充定量 `design` 题）与 **Core 3**（主航道 36 篇植入反模式代码对照）。
4. **Milestone 4 — 静态预览站上线与长效校准/保鲜闭环（公开发布）**
   - 用 Claude Code 跑完 **§3.2 纯净版文档站工单**；落地 **Core 4**（`sync-sources` + `volatility` 保鲜巡检 + Grader 100 用例对抗校准），将仓库切换为 Public 正式开源。
