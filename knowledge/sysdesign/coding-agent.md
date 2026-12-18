---
id: sysdesign.coding-agent
title: 案例：Coding Agent
level: L3
prerequisites: [sysdesign.method, agent.loop]
tags: [system-design, coding-agent, harness, sandbox, aci, swe-bench]
interview_weight: medium
sources:
  - id: src.anthropic-building-effective-agents
    anchor: "Appendix 1: Agents in practice"
  - id: src.anthropic-swe-bench-sonnet
  - id: src.paper-swe-agent
  - id: src.paper-swe-bench
related_questions: [q.sysdesign.0008, q.sysdesign.0009, q.agent.0072, q.sysdesign.0016]
related_exercises: [ex.agent.mini-harness, ex.agent.debug-runaway-loop]
status: reviewed
updated: 2026-12-18
---

## TL;DR

Coding Agent 在代码仓库中通过“**读代码 → 改代码 → 运行命令和测试 → 根据反馈修正**”的循环完成开发任务。设计重点有五个：给模型用的工具接口（ACI）、代码上下文的获取与管理、隔离的执行环境与权限、以测试为核心的验证闭环，以及人工审查。

## 为什么需要它

代码补全只能帮助写下一行，而修 bug、加功能、做迁移，都需要先理解多个文件，修改后运行测试，再根据结果调整。这正是 agent 循环擅长的事情。代码任务也特别适合 agent：结果可以通过自动化测试验证，测试结果又能作为下一轮的反馈，问题空间也相对结构化。

难点同样明显：仓库远大于上下文窗口；agent 能执行 shell 命令，可能删除文件、泄露密钥、推送错误代码；长任务中模型容易偏离目标；“测试通过”也不等于代码真的正确、可维护。

## 核心原理

### 1. 需求澄清

| 要问的问题 | 影响 |
|---|---|
| 形态：IDE 或终端中的交互式助手，还是后台自动处理 issue、提交 PR？ | 决定人在回路的方式和权限策略 |
| 任务类型：修 bug、开发新功能、批量迁移、修复 CI？ | 决定用 agent 还是固定流水线 |
| 仓库规模和语言？有没有可靠的测试？ | 决定代码检索方案和验证手段 |
| 自主程度：每一步都要确认，还是全程自动？ | 决定权限分级 |
| 运行在哪里：开发者本机还是云端沙箱？ | 决定隔离方式和安全边界 |
| 成功标准是什么？ | 如测试通过率、PR 合入率、回滚率 |

### 2. 方案选型

- **单次调用**：适合补全、解释代码、生成单个函数。
- **固定流水线**（定位 → 修改 → 验证）：适合模式化的任务，如依赖升级、修复 lint 告警。更便宜、更可控，但遇到需要探索的问题就难以应对。
- **Agent 循环**：适合开放任务，模型自己决定读哪些文件、跑哪些命令、何时结束。

一个有参考价值的设计取向是：**脚手架尽量简单，把判断交给模型**。Anthropic 在 2024 年报告 Claude 3.5 Sonnet 的 SWE-bench Verified 成绩时，使用的脚手架只有提示词、一个 Bash 工具和一个文件查看与编辑工具，让模型自己决定解题路径。

### 3. 架构与数据流

```mermaid
flowchart LR
  TASK["任务入口：IDE / 终端 / Issue"] --> AG["Agent 循环"]
  AG <--> CM["上下文管理：项目说明、代码检索、历史压缩"]
  AG <--> TL["工具层：读取、搜索、编辑、执行命令"]
  TL --> PM["权限层：允许 / 询问 / 拒绝"]
  PM --> SB["沙箱：仓库副本、受限网络、无生产凭证"]
  SB -->|"命令输出、测试结果"| AG
  AG -->|"声明完成"| VF["验证闸门：测试、lint、类型检查"]
  VF -->|"失败：回传错误"| AG
  VF -->|"通过"| OUT["产出：diff / PR"]
  OUT --> RV["人工审查"]
  AG -.-> TR["Tracing 与评测"]
```

### 4. 关键组件深挖

1. **工具接口（Agent-Computer Interface，ACI）**：SWE-agent 的研究表明，为模型专门设计的工具接口会明显影响 agent 的表现。几条实用原则：
   - 少量通用工具（shell + 文件编辑）就能覆盖大部分需求，专用工具只在通用工具明显吃力时再加。
   - 编辑格式要稳：Anthropic 在试过多种编辑方式后，发现“指定原文 `old_str`，替换为 `new_str`”的字符串替换最可靠。标准 diff 格式要求模型在写出新代码之前就算好改动的行数，对模型并不友好；整文件重写则会让大文件的每次小改动都付出整份输出的代价。
   - 防呆设计（poka-yoke）：例如要求一律使用绝对路径，避免 agent 切换目录后找错文件。
   - 反馈简洁且有信息量：编辑后立即返回语法或 lint 错误，过长的输出截断并提示如何查看更多，搜索结果限制条数。
2. **上下文与代码检索**：
   - **按需搜索（agentic search）**：用 grep、glob、读文件等工具即时探索。结果总是最新的，也无需维护索引，但会消耗步数。
   - **预建索引**：向量索引、符号图、仓库地图（repo map）。在大仓库中定位更快，但存在索引过期和维护成本。实践中两者常常结合使用。
   - **项目说明文件**：写明构建和测试命令、代码规范、目录约定，每次任务开始时加载。
   - **长任务**：压缩历史（compaction）、维护待办清单或笔记文件，把探索性工作交给子代理，只回传结论。
3. **执行环境与权限**：
   - 每个任务一个隔离沙箱（容器或虚拟机），内含仓库副本，网络出口按白名单放行（如包管理源），**不放任何生产凭证**。
   - 权限分级：读取和搜索自动放行；编辑工作区文件可以自动执行或需确认；shell 命令按白名单、黑名单或逐次确认处理；破坏性操作（批量删除、强制推送、数据库迁移）一律拒绝或必须人工确认。
   - 用 git 检查点（checkpoint）支持撤销。
   - 仓库文件、issue 正文、网页文档中都可能藏有**间接提示注入**，所以要把它们视为不可信内容。
4. **验证闭环**：先写一个能复现问题的失败测试，修改后先跑相关测试，再跑全量测试；加上 lint 和类型检查。**完成与否由 harness 独立验证**，而不是相信模型的一句“已完成”。还要防止“刷测试”：修改或删除测试、硬编码期望值、跳过测试。凡是改动了测试文件的 diff，都要标记出来重点审查。
5. **产出与人工审查**：控制每次改动的范围，保证 diff 可以审查；PR 描述中写明修改思路和测试证据。自动化测试只能验证功能，改动是否符合更大的系统设计，仍然需要人工审查。

## 关键细节与变体

| 决策点 | 选项 | 选择依据 |
|---|---|---|
| 交互式还是异步 | 开发者实时监督 / 后台处理后提交 PR | 交互式靠逐步确认控制风险；异步依赖沙箱、验证闸门和 PR 审查 |
| 工具数量 | 少量通用工具 / 大量专用工具 | 先用通用工具，观察到具体的失败模式后，再加专用工具 |
| 代码检索 | 按需搜索 / 预建索引 / 两者结合 | 仓库越大、搜索成本越高，越值得建索引 |
| Agent 还是流水线 | 开放循环 / 固定步骤 | 模式化、批量的任务用流水线；开放任务用 agent |
| 单个还是多个 agent | 单循环 / 主 agent 加子代理 | 需要大量探索或可以并行的子任务时，用子代理隔离上下文 |
| 模型分工 | 统一用强模型 / 按难度路由 | 规划和疑难任务用强模型，简单的子任务可以交给更便宜的模型 |

## 工程实践与权衡

**评测方案**：

- **用自己仓库的历史构建离线评测集**：借鉴 SWE-bench 的做法，从已经修复的 issue 及其 PR 中构造任务。PR 中新增的测试作为隐藏测试：修复前失败、修复后通过的测试判定是否解决问题；原有测试必须继续通过，用来判定有没有引入回归。
- **公开基准只作参考**：公开仓库可能已经出现在模型的训练数据中，内部私有任务更能代表真实效果。
- **指标**：解决率、单任务成本、耗时、步数、工具报错率。同一任务运行多次，以观察结果的波动。
- **回归**：修改提示词、工具或模型后，先跑评测集再发布。
- **人工抽检**：测试通过不代表代码质量好，要抽样检查可读性和是否符合规范。
- **线上指标**：PR 合入率、审查轮数、合入后一段时间内的回滚率、交互式场景中用户的中断和撤销率、每个合入 PR 的成本。

**失败模式**：

| 现象 | 原因 | 防护 |
|---|---|---|
| 原地打转 | 反复修改同一处、重复运行同一测试 | 步数和预算上限、重复动作检测、要求先写计划 |
| 刷测试 | 修改或删除测试、硬编码期望值 | 检测测试文件改动、使用隐藏测试、人工审查 |
| 破坏性命令 | 批量删除、强制推送 | 沙箱、命令策略、检查点 |
| 长任务偏离目标 | 上下文被工具输出填满 | 截断输出、历史压缩、待办清单 |
| 编造不存在的 API | 没读代码就动手写 | 要求先搜索和阅读，运行类型检查和测试 |
| diff 太大，难以审查 | 任务粒度太粗 | 拆分任务，限制改动范围 |
| 被注入后外传代码或密钥 | 仓库或 issue 中藏有恶意指令 | 沙箱中不放凭证，限制网络出口，标记不可信内容 |

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：路径无穿越校验、盲目全局替换、轻信模型自称“已完成”且不查刷测试
def apply_and_finish_bad(root: Path, rel_path: str, old: str, new: str, llm_reply: str) -> str:
    p = root / rel_path                         # 未校验 ../ 或符号链接，可能改写工作区外文件
    p.write_text(p.read_text().replace(old, new))  # 0 次匹配静默失效，多次匹配会误改无关函数
    if "任务已完成" in llm_reply:               # 轻信模型口头宣告，跳过独立验证与测试篡改审计
        return "DONE"
    return "CONTINUE"

# ✅ Production Pattern：防穿越 + 精确单次匹配 ACI + 防刷测试审计 + 独立验证闸门
def edit_and_verify_prod(root: Path, rel_path: str, old: str, new: str, sandbox: Sandbox) -> str:
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root.resolve()):               # 阻断 ../ 与符号链接逃逸
        return f"ERROR: path escapes workspace: {rel_path}"
    text = target.read_text(encoding="utf-8")
    hits = text.count(old) if old else 0
    if hits != 1:                                               # 拒绝 0 匹配与歧义多匹配，不脏写磁盘
        return f"ERROR: expected 1 match for old_str, found {hits}; provide more context"
    target.write_text(text.replace(old, new, 1), encoding="utf-8")
    changed_tests = [f for f in sandbox.git_changed_files() if is_test_file(f)]
    if changed_tests and not sandbox.allow_test_edits:          # 防刷测试：阻断擅自改删回归测试
        return f"ERROR: unauthorized test file modification: {changed_tests}"
    res = sandbox.run_hidden_and_regression_tests(timeout_s=120) # 完成状态由 harness 独立裁决
    return "VERIFIED_PASS" if res.exit_code == 0 else f"TEST_FAILED:\n{head_tail_clip(res.output, 2000)}"
```

### 工程参考量级

> 以下为 Coding Agent 生产平台在验证漏斗、沙箱池化与上下文预算方面的典型量级参考，具体取值需结合仓库规模与构建体系校准。

- **分层验证漏斗耗时参考**（避免每次编辑都触发数十分钟全量 CI）：

| 验证层级 | 触发时机 | 典型耗时量级 | 拦截的主要问题 |
|---|---|---|---|
| L0：AST / 语法 / 快速 Linter | 每次文件编辑后 Post-Tool Hook 自动触发 | 50–300 ms | 语法错、缩进错、未定义变量、无效导入 |
| L1：类型检查 + 受影响单测 | 局部修改告一段落时由 Agent 触发 | 2–30 s | 签名不匹配、局部逻辑回归 |
| L2：模块集成 / 隐藏验收测试 | Agent 声明完成时由验证闸门独立执行 | 30 s–5 min | 跨文件副作用、防刷测试核查 |
| L3：全量 CI 回归 + 人工 PR 审查 | 提交 PR 后异步执行 | 10–40 min（异步） | 全局回归、架构一致性与代码可维护性 |

- **沙箱启动与长任务控制量级**：
  - **沙箱冷启动 vs 池化快照**：冷启（拉仓库 + 装依赖）通常耗 **30 s–5 min**；预构建镜像 + Copy-on-Write / microVM 快照池可将起沙箱时间压低至 **1–5 s** 级，支撑高并发异步任务。
  - **输出截断与步数预算**：单次命令或测试日志建议头尾截断在 **2K–8K 字符**（完整日志落盘供按行分页查询），防止单步撑爆上下文；交互式任务常见步数上限 **15–30 步**，后台异步修 Issue 任务 **30–100+ 步**（需配合阈值压缩与检查点恢复，并绑定硬 Token/费用预算）。

## 常见误区

- **认为“测试通过”就等于“任务完成”**：忽略了刷测试和代码质量问题。
- **在开发者本机上无隔离地运行，或让 agent 持有生产凭证**。
- **把整个仓库塞进上下文**：既放不下也不需要，关键在于让 agent 能高效地找到所需代码。
- **工具越多越好**：工具描述含糊、功能重叠，反而会让模型选错工具。
- **只用公开基准分数说明效果**：没有考虑数据污染，也没有在自己的代码库上验证。

## 面试视角

- 高频问法：“为公司研发团队设计一个 IDE / 终端里的 Coding Agent”（→ `q.sysdesign.0008`）；“设计一个自动处理 issue 并提交 PR 的后台 Coding Agent 平台”（→ `q.sysdesign.0009`）；“实战编码：实现精确字符串替换编辑、声明式权限钩子与保配对历史压缩的 Coding Agent Harness”（→ `q.agent.0072`）；“设计支持 500 并发长程任务的云端 Coding Agent 沙箱池化快照、断点恢复与防刷测试平台”（→ `q.sysdesign.0016`）。
- 回答框架：**形态和自主程度澄清 → 选择 agent 还是流水线 → 架构图（工具层、权限、沙箱、验证闸门、审查）→ 深挖工具接口和上下文获取 → 基于历史 PR 的评测 → 安全与失败模式**
- 和 `agent.harness` 的关系：harness 侧重循环和工具本身的设计，这里侧重把它作为一个完整产品来设计，包括入口、隔离、评测和上线。

| 维度 | 初级回答 | 资深回答 |
|---|---|---|
| 工具 | “给它读写文件和执行命令的能力” | 讨论编辑格式、反馈设计、输出截断，并给出取舍理由 |
| 上下文 | “用向量库索引整个仓库” | 对比按需搜索与索引，讲项目说明文件和长任务压缩 |
| 安全 | 很少涉及 | 沙箱、凭证隔离、命令权限分级、间接注入 |
| 验证 | “让它跑测试” | 独立的验证闸门、防刷测试、人工审查 |
| 评测 | 引用公开基准分数 | 用自己仓库的历史构建隐藏测试集，同时跟踪成本、波动和线上合入率 |

## 动手

- **实验 `ex.agent.mini-harness`**（`exercises/agent/mini-harness/`，约 60 分钟）：用纯 Python 标准库从零实现最小 Coding Agent Harness——包含防路径穿越的带行号读文件与精确单次字符串替换 ACI 工具、`deny > ask > allow` 声明式权限钩子、不拆散 `assistant(tool_calls)` 与 `tool` 配对的结构化历史压缩与完整主循环；运行 `python3 -m unittest discover -s tests -t .`（20 个测试）与 `python3 demo.py` 验收。
- **实验 `ex.agent.debug-runaway-loop`**（`exercises/agent/debug-runaway-loop/`，约 55 分钟）：生产排障沙盒，复现并修复线上 Agent 步数耗尽、Token 预算烧穿与系统提示被超长日志冲垮三类 P1 事故——依次补齐工具异常回填、规范化连续同参死循环熔断、Token 硬预算闸门、输出头尾截断与锁定 `system` 提示的上下文裁剪（16 个验收测试）。

## 参考来源

- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（附录 1：为什么代码任务适合 agent，以及人工审查的必要性；附录 2：工具设计）
- [Raising the bar on SWE-bench Verified with Claude 3.5 Sonnet](https://www.anthropic.com/engineering/swe-bench-sonnet) — `src.anthropic-swe-bench-sonnet`（极简脚手架、字符串替换编辑、绝对路径）
- [SWE-agent](https://arxiv.org/abs/2405.15793) — `src.paper-swe-agent`（Agent-Computer Interface 的设计及其影响）
- [SWE-bench](https://arxiv.org/abs/2310.06770) — `src.paper-swe-bench`（用真实 issue 和 PR 测试构建评测任务）
