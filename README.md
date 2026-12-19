<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/header-zh-dark.png">
  <img alt="learn-agent-with-ai：和 AI 一起学 AI" src="docs/assets/header-zh-light.png" width="600">
</picture>

**简体中文** · [English](README.en.md)

在 Claude Code、Codex、Cursor 里运行的 AI 工程导师与面试官。<br>
对照岗位找差距，讲原理、写代码、修故障、模拟面试，再按遗忘曲线复习。

[![CI](https://img.shields.io/github/actions/workflow/status/Transcendo/learn-agent-with-ai/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/Transcendo/learn-agent-with-ai/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776ab?style=flat-square&logo=python&logoColor=white)](#快速开始)
[![零依赖](https://img.shields.io/badge/dependencies-0-2da44e?style=flat-square)](tools/lal.py)
[![License](https://img.shields.io/badge/license-MIT%20%2B%20CC%20BY--SA%204.0-6e56cf?style=flat-square)](#许可)

</div>

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-zh-dark.png">
  <img alt="一场编码面试：选题、故障说明、16/16 测试通过、命中率 0% 到 87%、追问，以及独立评分员按 rubric 给出 0.85 分" src="docs/assets/hero-zh-light.png" width="100%">
</picture>

## 为什么用它

直接问大模型，学到哪算哪，它也记不住你学过什么。这个仓库给它配上了教材、记录和考核：

- **有基线**：4 个岗位能力模型、4 条 30 天路径。每次作答都写进本地事件流，掌握度和复习排期由脚本计算，不靠模型记忆。
- **真面试**：面试官只提问、不打分。评分交给独立上下文的评分员，按 rubric 和追问判分点打分，专门识别背出来的答案和堆砌的术语。
- **能动手**：16 个实验，有的从零实现 Agent 循环、MCP 服务器、混合检索，有的修复埋了 3 处隐患的线上系统，全部自动验收。
- **零门槛**：不需要数据库、API Key 或第三方依赖，有 Python 3.9+ 就能跑。

## 快速开始

```bash
git clone https://github.com/Transcendo/learn-agent-with-ai.git
cd learn-agent-with-ai
claude
```

进入会话后输入命令：

```text
/learn                     继续学习路径；第一次会先建档，可选 5 题入学测评
/learn agent.harness       学指定主题，也可以写关键词，如 /learn Prompt Cache
/interview                 按目标岗位来一场 45–60 分钟的混合模拟面试
/interview type=coding     专练编码与线上排障，可加 focus=agent
/interview type=design     专练带定量估算的系统设计
/recall                    复习今天到期的题和错题
/progress                  岗位就绪度、薄弱主题、离面试日每天要投入多久
```

在 Codex、Cursor、Gemini CLI 里不用记命令，直接说“开始学习”或“来一场模拟面试”，它们会读取 [AGENTS.md](AGENTS.md)。想用英文学，直接用英文说话即可。

<details>
<summary>可选：每次打开会话时自动显示学习状态</summary>

<br>

在本地的 `.claude/settings.local.json`（已被 `.gitignore` 忽略）中加入：

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "python3 tools/lal.py status" } ] }
    ]
  }
}
```

</details>

## 怎么运作

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/loop-zh-dark.png">
  <img alt="诊断 → 学习 → 动手 → 面试 → 复习，薄弱点和到期题回流到学习" src="docs/assets/loop-zh-light.png" width="100%">
</picture>

- **剧本驱动**：每种模式的步骤写在 [`playbooks/`](playbooks) 里，入口是 [`AGENTS.md`](AGENTS.md)，不绑定某一个 Agent。
- **状态交给脚本**：[`tools/lal.py`](tools/lal.py) 记录作答、计算掌握度、选题防泄题、排复习，Agent 不手算任何分数。
- **评分隔离**：评分员只看到题目和你的回答，看不到面试过程中的寒暄和提示。
- **数据留在本地**：学习档案、作答记录和简历都在 `learner/`，已被 `.gitignore` 排除，不会被提交。

## 四个岗位

| 岗位 | 侧重 |
|---|---|
| [Agent 工程师](curriculum/paths/agent-engineer-30d.yaml) | 工具调用、规划、记忆、MCP、Harness、多智能体、安全 |
| [大模型应用工程师](curriculum/paths/llm-app-engineer-30d.yaml) | 提示词与上下文工程、RAG、结构化输出、评测 |
| [大模型算法工程师](curriculum/paths/llm-algo-engineer-30d.yaml) | Transformer、预训练、SFT、PEFT、对齐、推理模型 |
| [AI Infra 工程师](curriculum/paths/ai-infra-engineer-30d.yaml) | 推理优化、KV Cache、推理服务、量化、成本与延迟 |

每条路径 30 天、分 4 周，每周末有一次面试式检查点。已经会的主题，告诉导师“我已经会了”，答对一道验证题就能跳过。

## 动手实验

16 个实验只用 Python 标准库，用确定性的 `ScriptedLLM` 和离线数据代替真实模型。每个实验都有自动化测试（共 339 个），CI 会确认参考答案能通过、起始代码不能通过。完整清单见 [`exercises/`](exercises/README.md)。

**线上排障**：正常路径都能跑通，但各藏着 3 处会在线上出事的隐患，附事故日志。

| 事故 | 修复前 → 修复后 |
|---|---|
| **[Agent 失控循环](exercises/agent/debug-runaway-loop)**<br><sub>异常被静默吞掉 · 同参数调用死循环烧预算 · 超大工具输出挤掉系统提示</sub> | 12/16 测试失败 → 全部通过 |
| **[MCP 工具混淆](exercises/agent/debug-confused-deputy)**<br><sub>两个 MCP Server 同名工具互相覆盖 · 工具描述被投毒 · 跨服务泄露密钥</sub> | 12/15 测试失败 → 全部通过 |
| **[RAG 召回崩塌](exercises/rag/debug-recall-collapse)**<br><sub>固定窗口切断表格和代码块 · RRF 名次偏移、分数被覆盖 · 多轮改写丢失原实体</sub> | Recall@5 0.42 → 1.00 |
| **[LLM 评委虚高](exercises/eval/debug-inflated-judge)**<br><sub>位置偏差 · 偏爱长回答 · few-shot 示例泄露进评测集</sub> | 胜率 87.5%（放行）→ 37.5%（拦截） |
| **[Prompt Cache 抖动](exercises/infra/debug-cache-thrashing)**<br><sub>系统提示顶部带实时时间戳 · 工具列表按调用次数重排 · 检索片段插在历史之前</sub> | 命中率 0% → 87%，成本降 78% |

<details>
<summary><b>从零实现</b>：11 个核心机制</summary>

<br>

| 实验 | 你要实现的 |
|---|---|
| `ex.agent.mini-loop` | 最小 Agent 循环：工具调用、并行执行、错误回填、步数上限 |
| `ex.agent.mini-tool-server` | MCP 风格的 JSON-RPC 2.0 工具服务器：发现、参数校验、协议错误与工具错误分离 |
| `ex.agent.mini-harness` | Coding Agent 的 harness：按行号读文件、唯一匹配编辑、`deny / ask / allow` 权限钩子、不拆散工具调用对的历史压缩 |
| `ex.agent.subagent-handoff` | 主从 Agent 的上下文隔离派发：只读权限、有界 JSON 摘要回传、上下文污染率对比 |
| `ex.rag.naive-to-hybrid` | BM25、稠密检索与 RRF 融合，用 Recall@k 对比三种方案 |
| `ex.rag.agentic-multihop` | 多跳检索：子查询拆解、证据充分即停、重复查询熔断、证据不足时拒答 |
| `ex.prompt.injection-defense` | 邮件助手的三层防注入：分隔符、工具与域名策略、污点追踪，输出 7×5 攻防矩阵 |
| `ex.prompt.schema-repair-loop` | 严格的 JSON Schema 校验（注意 `bool` 不是 `int`）、失败分类与定向修复循环 |
| `ex.eval.judge-agreement` | 评委与人工的一致率、Cohen's kappa、位置偏差量化与交换顺序去偏 |
| `ex.eval.trajectory-grader` | Agent 轨迹评测：终态断言、工具调用顺序约束、来回震荡检测、无偏的 `pass@k` 与 `pass^k` |
| `ex.llm.kv-cache-budget` | MHA / GQA 的 KV Cache 显存、张量并行下的并发上限、Prefill / Decode 延迟估算、Prompt Cache 成本 |

</details>

## 内容一览

| 领域 | 知识点 | 题目 | 实验 |
|---|---:|---:|---:|
| **Agent**<br><sub>循环 · 工具调用 · 规划 · 记忆 · MCP · Skills · 多智能体 · Harness · 安全</sub> | 14 | 40 | 6 |
| **RAG**<br><sub>切分 · 混合检索 · 重排 · 查询改写 · 评测 · Agentic RAG · GraphRAG</sub> | 8 | 23 | 3 |
| **提示词与上下文工程**<br><sub>思维链 · 结构化输出 · 上下文工程 · 注入防御</sub> | 5 | 14 | 2 |
| **大模型**<br><sub>分词 · 解码 · 架构 · 预训练 · SFT · PEFT · 对齐 · 推理模型 · 长上下文 · 推理优化</sub> | 11 | 33 | 1 |
| **基础**<br><sub>机器学习 · 神经网络 · Embedding · 注意力 · Transformer</sub> | 5 | 14 | — |
| **评测**<br><sub>LLM 评测 · LLM-as-a-Judge · Agent 评测 · 基准</sub> | 4 | 12 | 3 |
| **工程化**<br><sub>可观测性 · 成本与延迟 · 护栏 · 推理服务 · 量化</sub> | 5 | 15 | 1 |
| **系统设计**<br><sub>方法论 · Coding Agent · Deep Research · 企业 RAG · 客服 Agent</sub> | 5 | 18 | — |
| **面试技能**<br><sub>自我介绍 · 项目深挖</sub> | 2 | 6 | — |
| **合计** | **59** | **175** | **16** |

- **知识点**按固定结构写成：TL;DR、原理、变体、工程权衡、常见误区、面试视角、动手、参考来源。其中 36 篇主干主题附有“新手写法 vs 生产写法”的代码对照和关键数量级。
- **题目**都带 10 分制 rubric、追问链和常见错误。题型分布：概念 71、场景 67、系统设计 18、编码 13、项目深挖 6。91 道高频题的追问写到了“判分点”和“如何识别背出来的答案”。

## 内容质量

- **AI 撰写，AI 审阅**：内容由 Claude 等前沿模型撰写，再由独立上下文的 AI 审阅子代理对照官方文档、论文等可追溯的一手信源逐篇核查。294 条参考信源登记在 [`sources/`](sources)，并按许可证决定能否改编。
- **每次提交都跑 CI**：内容结构与交叉引用校验、16 个实验的参考答案和起始代码双向验证、`lal.py` 单元测试，在 Python 3.9 和 3.12 上各跑一遍。
- **评分员单独校准**：30 道题、112 条用例，覆盖“背答案后追问露馅”“堆术语没有机制”“口语化但完全正确”三类对抗样本。最近一次盲评 109/112 落在预期区间，同题好、中、差三档的排序没有颠倒。记录见 [`evals/grader/`](evals/grader/README.md)。
- **按变化快慢保鲜**：每个主题按变化速度设 90 / 180 / 365 天的保鲜期，每周自动巡检过期内容和上游信源，有变化就开 issue。

发现错误或过时的内容，欢迎提交[内容纠错](https://github.com/Transcendo/learn-agent-with-ai/issues/new?template=content-fix.yml)。

## 中文与 English

仓库默认中文，也完整支持英文学习者：

- 用英文和导师对话，之后的讲解、提问、反馈和面试报告都会用英文。随时可以说 “switch to English” 或“用中文”切换。
- 已翻译的内容放在原文旁边，文件名为 `*.en.md`；还没有译文的由 Agent 现场翻译。评分始终依据原文 rubric。

## 参与贡献

欢迎纠错、补题和翻译，流程见[贡献指南](CONTRIBUTING.md)。设计细节见[架构设计](docs/ARCHITECTURE.md)和[内容规范](docs/CONTENT_SPEC.md)。

<details>
<summary>维护者命令</summary>

<br>

```bash
python3 tools/lal.py lint --check-stale                  # 校验全部内容的结构、交叉引用与保鲜期
python3 tools/lal.py verify-exercises                    # 参考答案必须通过、起始代码必须失败
python3 -m unittest discover -s tools -p "test_*.py"     # lal.py 单元测试
python3 tools/lal.py coverage --todo                     # 按岗位权重排出最需要补的内容
python3 tools/lal.py i18n --missing                      # 还没有英文译文的内容
python3 tools/lal.py calibrate                           # 评分员校准集格式检查
python3 tools/lal.py sync-sources --check                # 巡检外部信源
python3 docs/assets/build_assets.py                      # 重新生成 README 配图（需要本机有 Chrome）

# 导出静态站数据
python3 tools/lal.py export-site --out site/public/data/catalog.json
```

</details>

<details>
<summary>仓库结构</summary>

<br>

```text
curriculum/   主题分类（59 个主题，含保鲜等级）、4 个岗位能力模型、4 条 30 天路径
knowledge/    59 篇知识点
questions/    175 道面试题
exercises/    16 个实验（starter / tests / solution）
evals/        评分员校准集与历次盲评记录
sources/      外部信源登记与许可证策略
playbooks/    各模式的执行剧本，所有 Agent 通用
templates/    内容、译文和学习者档案模板
tools/        lal.py 及其单元测试
.claude/      Claude Code 的命令（skills）与 grader、curator 子代理
learner/      你的本地学习状态（不入库）
docs/         架构设计、内容规范、路线图与 README 配图
```

</details>

## 许可

代码采用 [MIT](LICENSE)，学习内容采用 [CC BY-SA 4.0](LICENSE-CONTENT.md)。
