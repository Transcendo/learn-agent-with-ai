---
id: ex.agent.mini-harness
title: 实现最小 Coding Agent Harness：精确编辑、权限钩子与历史压缩
topics: [agent.harness, prompt.context-engineering]
difficulty: 3
time_min: 60
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

在 `ex.agent.mini-loop` 的最小循环基础上，仅使用 Python 3.9+ 标准库实现一个生产风格的**最小 Coding Agent Harness**。完成后你应该能：

- 实现面向模型的 **ACI（Agent-Computer Interface）文件工具**：按 1-based 行号读取并做长度截断、防路径穿越，以及拒绝 0 次匹配和多次歧义匹配的**精确单次字符串替换**（见 `agent.harness`）
- 实现声明式**权限策略与 Pre-Tool Hook**：严格按 `deny > ask > allow` 优先级裁决，未知工具默认拒绝（default deny），并把拒绝原因作为可操作文本回填给模型而不是让进程崩溃
- 实现**结构化历史压缩（Compaction）**：基于确定性 token 预算自动压缩旧轮次，原样保留 `system` 与原始 `user` 任务目标，且**绝不拆散 `assistant(tool_calls)` 与其对应的 `tool` 结果消息**（见 `prompt.context-engineering`）
- 将上述组件集成到完整的 `run_harness` 主循环，串联预压缩、权限钩子、输出截断与步数上限

## 背景

`agent.loop` 解决了“模型思考 → 执行工具 → 回填结果”的最小闭环，但真实的代码智能体（Coding Agent）还必须面对三个高频工程难题：

1. **工具接口不适配模型**：直接让模型重写整个文件容易漏行、成本高；允许盲目全局替换会把不该改的同名代码一起改坏。SWE-agent 提出的 ACI 原则要求工具提供**行号定位、精确单次匹配、可操作错误与长度截断**。
2. **工具带有真实副作用**：模型可能尝试读 `.env` / 密钥、改写部署配置或执行 `rm -rf`。靠提示词约束不可靠，必须在工具执行前放一道**确定性的权限策略与钩子层**（`deny` 硬拦截、`ask` 人工确认、`allow` 安全区放行）。
3. **长任务必然撞上上下文上限**：读几次大文件、重试几次编辑后，上下文很快充满噪声并触发 context rot。历史压缩不仅要减小 token，还必须维护消息协议不变量——如果在 `assistant(tool_calls)` 和对应的 `tool` 结果之间切开，真实 LLM API 会直接返回 HTTP 400 报错。

### Harness 执行架构

```mermaid
flowchart LR
  U["任务输入"] --> B{"estimate_tokens > max_tokens?"}
  B -->|"是"| C["compact_history 保留目标与配对"]
  B -->|"否"| M["LLM 推理"]
  C --> M
  M -->|"无 tool_calls"| END["返回 HarnessResult"]
  M -->|"有 tool_calls"| P{"PermissionPolicy.evaluate"}
  P -->|"deny"| D["回填 DENIED 原因"]
  P -->|"ask"| K{"confirm_fn(call)?"}
  K -->|"拒绝 / 无头模式"| DU["回填 DENIED by user"]
  K -->|"批准"| X["安全执行 ACI 工具"]
  P -->|"allow"| X
  X --> CL["clip_output 截断长输出"]
  D --> B
  DU --> B
  CL --> B
```

### 为什么压缩绝不能拆散工具配对

```text
历史片段示例（keep_recent = 4）：
  [0] system:    系统提示                                 ──┐ 原样保留
  [1] user:      原始任务目标（Task Goal）                 ──┘
  [2] assistant: tool_calls=[c1]                          ──┐ 压入结构化摘要
  [3] tool:      tool_call_id=c1  (600 chars)             ──┘
  [4] assistant: tool_calls=[c2, c3]                      ──┐
  [5] tool:      tool_call_id=c2   <-- 朴素 [-4:] 会切在这里！│ 必须作为整体保留，
  [6] tool:      tool_call_id=c3                          ──┤ 切分点需前移到 [4]
  [7] assistant: tool_calls=[c4]                          ──┤
  [8] tool:      tool_call_id=c4                          ──┘
```

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `harness.py` | 6 个 TODO：`read_file_lines`、`edit_file_exact`、`PermissionPolicy.evaluate`、`estimate_tokens`、`compact_history`、`run_harness`。数据结构与辅助函数已写好 | **要** |
| `fake_llm.py` | 确定性的脚本化假 LLM（`ScriptedLLM`）与构造回复的辅助函数 | 不用 |
| `demo.py` | 演示完整多步重构：`.env` 拒绝 → 读文件 → 歧义编辑重试 → 精确编辑 → 自动压缩 → `ask` 确认跑测试 | 不用，完成后运行 |
| `tests/test_harness.py` | 20 个单元测试，按 4 个组件分组 | 不用 |

### 接口约定

**1. ACI 文件工具**

- `read_file_lines(root, rel_path, start_line=1, end_line=None, max_chars=2000) -> str`
  - 禁止路径穿越出 `root`（含 `..`、绝对路径、兄弟目录前缀如 `/tmp/ws_secret`、指向外部的符号链接），越界返回 `ERROR: ...`
  - 按 1-based 闭区间 `[start_line, end_line]` 返回带行号文本（`<行号>: <内容>`）；`end_line` 超过总行数时钳位到末尾；非法范围或缺失文件返回 `ERROR: ...`
  - 输出超过 `max_chars` 时截断并附加明确的 `truncated` 元信息
- `edit_file_exact(root, rel_path, old_str, new_str) -> str`
  - 防路径穿越；文件不存在返回 `ERROR: ...`
  - 拒绝空 `old_str`、拒绝 0 次匹配（提示 `not found`）、拒绝 `> 1` 次歧义匹配（提示具体匹配次数并要求补充上下文），**以上情况均不得修改磁盘文件**
  - 恰好匹配 1 次时写回文件，返回以 `OK` 开头、包含文件路径与简洁 diff/变更说明的字符串

**2. 权限策略（Pre-Tool Hook）**

- `PermissionPolicy.evaluate(tool_name, args) -> Decision(action, reason)`
  - 规则字段由已提供的 `PermissionRule` 定义：`tool`、`path_globs`、`path_outside_prefixes`、`command_patterns`
  - 严格按 `deny > ask > allow` 优先级裁决，**与规则注册顺序无关**；未命中任何规则时默认 `Decision("deny", ...)`
  - 路径先用 POSIX 规则规范化（消除 `./`、`src/../.env`、`\\`），防止目录前缀边界绕过（`src_evil/` 不属于 `src/`）

**3. 结构化历史压缩**

- `estimate_tokens(messages) -> int`
  - 确定性估算 token 数（空列表返回 `0`，同时计入 `content` 与 `tool_calls` 序列化长度，近似字符数 `/ 4` + 每条消息固定开销）
- `compact_history(messages, max_tokens, keep_recent=4, summarizer=None) -> List[Message]`
  - 未超 `max_tokens` 原样返回；超预算时保留开头 `system`（若有）和第一条 `user` 任务目标，把较早轮次交给 `summarizer or default_summarizer` 生成结构化摘要（含 Task Goal / Completed Actions / Pending Items），并保持最近轮次中每个 `assistant(tool_calls)` 与其 `tool` 结果完整配对

**4. Harness 主循环**

- `run_harness(llm, tools, task, policy=None, *, system_prompt=None, confirm_fn=None, max_steps=12, max_tokens=2000, keep_recent=4, max_tool_output_chars=1500, summarizer=None) -> HarnessResult`
  - 每步调用模型前检查 `estimate_tokens(messages) > max_tokens`，若压缩产生变化则 `compactions += 1`
  - 每个工具调用经 `policy.evaluate`：`deny` 回填 `DENIED: ...`；`ask` 调用 `confirm_fn(call)`（无头模式 `confirm_fn=None` 视为拒绝），拒绝时回填 `DENIED by user: ...` 并记入 `denied_calls`；允许或批准后安全执行工具并用 `clip_output` 截断输出
  - 达到 `max_steps` 仍无最终回复时抛出 `StepLimitExceeded(max_steps, messages)`

## 步骤

1. 通读 `fake_llm.py` 与 `harness.py` 中已提供的数据结构和辅助函数（特别是 `PermissionRule`、`default_coding_policy`、`default_summarizer`、`clip_output`）。
2. 先运行一次测试，确认 20 个用例均报 `NotImplementedError`。
3. 实现 **ACI 文件工具**（`read_file_lines` 和 `edit_file_exact`），运行单组测试验证：
   ```bash
   python3 -m unittest tests.test_harness.TestACITools
   ```
4. 实现 **权限策略**（`PermissionPolicy.evaluate`），运行单组测试验证：
   ```bash
   python3 -m unittest tests.test_harness.TestPermissionPolicy
   ```
5. 实现 **历史压缩**（`estimate_tokens` 和 `compact_history`），运行单组测试验证：
   ```bash
   python3 -m unittest tests.test_harness.TestHistoryCompaction
   ```
6. 实现 **Harness 主循环**（`run_harness`），运行全量验收测试：
   ```bash
   python3 -m unittest discover -s tests -t .
   ```
7. 全部通过后运行 `python3 demo.py`，观察每步 token 变化、`.env` 拒绝回填、歧义编辑自动重试、结构化压缩摘要与最终磁盘文件 diff。

## 验收标准

- `tests/test_harness.py` 中的 20 个单元测试全部通过
- `python3 demo.py` 正常退出，`compactions >= 1`、`denied_calls` 记录 `.env` 读取被拒、最终 `src/pricing.py` 中只有 `calc_member_price` 税率变为 `0.10`
- 能口头回答以下设计问题：
  - 为什么 `edit_file_exact` 要明确拒绝“匹配 > 1 次”，而不是默认替换第一处或全部替换？
  - 为什么用 `str(target).startswith(str(root))` 防路径穿越存在漏洞？正确做法是什么？
  - 为什么权限策略需要严格 `deny > ask > allow` 且默认拒绝，而不是按配置顺序“第一条命中即生效”？
  - 为什么历史压缩不能简单取 `messages[-keep_recent:]`？拆散 `tool_calls` 与 `tool` 消息会在真实 API 中引发什么故障？
  - 为什么无头模式（`confirm_fn=None`）遇到 `ask` 规则时必须默认拒绝？

## 提示（按需逐条给出）

1. **路径穿越防护**：先对 `root` 和 `root / rel_path` 都调用 `.resolve()`（这样会同时展开 `..` 和符号链接），再用 `target.relative_to(root_resolved)` 检查是否抛出 `ValueError`；同时拒绝空路径和 `Path(rel_path).is_absolute()`。切勿用 `str(target).startswith(str(root))`，因为 `/tmp/ws_secret/leak.txt` 也以 `/tmp/ws` 开头。
2. **精确编辑的 diff**：标准库 `difflib.unified_diff(content.splitlines(), updated.splitlines(), fromfile=f"a/{rel_path}", tofile=f"b/{rel_path}", lineterm="", n=1)` 几行代码就能生成很清晰的紧凑 diff。别忘了先检查 `if not old_str`，因为 Python 中 `"abc".count("")` 返回 `4` 而不是 `0`。
3. **权限路径规范化**：在匹配 `path_globs` 和 `path_outside_prefixes` 之前，把 `\\` 换成 `/` 并用 `posixpath.normpath` 消除 `src/../.env` 和 `./.env`。判定安全目录前缀时必须检查 `norm_path == prefix or norm_path.startswith(prefix + "/")`，否则 `src_evil/app.py` 会错误命中 `src`。
4. **严格优先级**：维护优先级映射 `{"deny": 3, "ask": 2, "allow": 1}`，遍历全部规则保留命中的最高优先级；若命中 `deny` 可提前 `break`，遍历结束没有任何规则命中则返回 `Decision("deny", ...)`。
5. **压缩切分边界对齐**：算出初始 `split_idx = max(0, len(body) - keep_recent)` 后，若 `body[split_idx]["role"] == "tool"`，先向左移动直到不再是 `tool`（即对齐到对应的 `assistant` 消息）；如果左移退到了 `0`（意味着什么都压缩不掉），再尝试向右跳过这第一个原子组，只要 `aligned_right < len(body)` 就能安全压缩第一组且不破坏配对。
6. **压缩计数**：在 `run_harness` 中调用 `compact_history` 后，检查 `if compacted != messages:` 再把 `compactions += 1`，避免历史已经缩无可缩时重复计次。

## 进阶（可选，适合面试追问）

- **Pre/Post-Tool Hooks 扩展**：在 `edit_file_exact` 成功执行后挂一个 `post_tool` hook，自动运行 `py_compile` 或 linter 并将检查结果附在工具输出末尾（验证闭环）。
- **检查点与回滚（Checkpointing）**：在每次 `edit_file_exact` 写入磁盘前，把文件旧内容按步骤号存入快照栈，支持 `rollback(step)` 一键撤销错误重构。
- **Prompt Caching 友好布局**：分析为什么 `system_prompt` 和固定顺序的 `tool_names` 要放在最前面，以及触发 `compact_history` 后前缀缓存在哪一个位置失效、该如何控制压缩频率避免每步都重建缓存（见 `prompt.context-engineering`、`infra.cost-latency`）。
- **跨上下文窗口的外部状态**：如果重构任务长达 100 步、压缩 5 次后摘要本身开始丢失细节，该如何结合外部进度文件（如 `PROGRESS.md` / JSON checklist）和 git commit 做状态外置？（见 `agent.harness`）
- **与沙箱的分层配合**：本实验的 `PermissionPolicy` 是应用层软隔离，如果工具执行了 `python3 -c "open('.env').read()"`，纯字符串正则的 `command_patterns` 能拦住吗？操作系统级文件系统/网络沙箱应该补在什么位置？（见 `agent.safety`）
