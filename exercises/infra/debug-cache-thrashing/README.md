---
id: ex.infra.debug-cache-thrashing
title: 生产排障沙盒：修复多轮 Agent 会话 Prompt Cache 抖动与成本飙升 4 倍
topics: [infra.cost-latency, prompt.context-engineering]
difficulty: 3
time_min: 55
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

本实验是一个**生产排障沙盒（Broken-System Debugging Sandbox）**：你拿到的不是空白骨架，而是一套**完整可运行但存在严重 Prompt Cache 抖动（cache thrashing）故障**的多轮 Coding Agent 提示词拼装系统与前缀 KV 缓存仿真器。

你的任务是在**不删减任何业务语义信息**（系统规则、全部 10 个工具定义、时间戳、请求 ID、RAG 上下文、完整对话历史都必须保留）的前提下，定位并修复 `prompt_builder.py` 中隐藏的 3 个典型生产 Bug，把 12 轮会话的缓存命中率从 **0.0%** 拉升到 **≥ 80%**，把输入成本压低 **4 倍以上**，并消除首 Token 延迟（TTFT）随轮次线性膨胀的问题。

完成后你应该能：

- 从底层 KV Cache 原理说清为什么提示词缓存（prompt caching）要求**从 token 0 开始逐 token 精确匹配**，以及 `SYSTEM → TOOLS → MESSAGES` 的**层级失效（hierarchical invalidation）**机制（见 `infra.cost-latency`）
- 识别并修复 Agent 上下文工程中最隐蔽的三大前缀破坏源：**系统提示头部的易变元数据**、**非确定性工具 Schema 序列化**、**原地改写历史与前置动态 RAG**（见 `prompt.context-engineering`）
- 运用 `demo.py --diffs` 输出的 token 级前缀分叉诊断，按“剥洋葱”方式逐层排查级联失效问题
- 在面试中定量讲清 Prompt Cache 对 **输入成本（10x 读取折扣）** 与 **TTFT（8x 预填充加速）** 的收益，以及它与长上下文压缩之间的工程权衡（见 `q.infra.0005`）

## 背景

### 事故现场

刚上线的 `prompt-builder v2.14.0` 为 Coding Agent 增加了三项“看似无害”的上下文增强功能：

1. 在系统提示最顶部注入实时遥测头（当前轮次、请求 ID、时间戳）；
2. 按当前会话调用频次动态重排工具列表，并在工具描述后附带 `(called Nx this session)`；
3. 在对话历史前面插入本轮检索到的仓库 RAG 片段，并给每条历史消息打上 `[Message i of N]` 进度标签。

上线 26 分钟后，FinOps 与 SRE 同时触发 P1 告警（完整日志见 `incident_log.txt`）：

- **Prompt Cache 命中率从基线 ~85% 暴跌至 0.0%**；
- 单次 12 轮会话输入成本飙升至 **$0.1937**（健康基线约 **$0.0406**，**成本飙升 4.7 倍**，按月 15 万会话估算月超支近 $23,000）；
- 第 12 轮 **TTFT 线性膨胀至 1,225 ms**（健康基线约 **263 ms**，恶化 **4.6 倍**），且监控证实服务端 KV 缓存 TTL（300s）并未过期、显存充足——这是纯客户端拼装逻辑引发的**前缀缓存抖动**。

### 前缀 KV 缓存原理与级联失效架构

推理引擎（vLLM Automatic Prefix Caching / OpenAI Prompt Caching / Anthropic Prompt Caching）将请求按固定线缆顺序展平为一条连续的 token 流，并按页块（本沙盒 `block_size = 16` tokens，最小缓存长度 `min_cache_tokens = 64`）缓存前缀对应的 KV 状态：

```text
Token Index:  0                ~885                         ~2876                          ~6884
              +------------------+----------------------------+------------------------------+
Wire Stream:  |  SYSTEM PROMPT   |       TOOL SCHEMAS         |   CONVERSATION MESSAGES      |
              +------------------+----------------------------+------------------------------+
                 ^                  ^                            ^                         ^
                 |                  |                            |                         |
            [Bug 1 断点]        [Bug 2 断点]                [Bug 3 断点]             [健康状态]
          SYSTEM@3 处即分叉    TOOLS@886 处分叉            MESSAGES[0]@2877 分叉     仅尾部新轮次未命中
          命中率 = 0.0%        命中率 = 16.5%              命中率 = 49.6%            命中率 = 87.0%
```

```mermaid
flowchart LR
  subgraph Stable["稳定前缀（跨轮逐 token 一致 → KV 复用）"]
    S["1. SYSTEM PROMPT\n纯静态规则与仓库地图"] --> T["2. TOOL SCHEMAS\n按名称排序 + sort_keys JSON\n无易变计数"] --> H["3. IMMUTABLE HISTORY\n历史消息只追加不改写\n+ 当前 user 消息"]
  end
  subgraph Volatile["易变尾部（仅本轮重算 prefill）"]
    E["4. TAIL EPHEMERAL CONTEXT\n时间戳 / request_id / turn\n+ 本轮 RAG 片段"]
  end
  Stable --> Volatile --> ENG["PrefixKVCacheEngine\n10x 缓存读折扣 · 8x Prefill 加速"]
```

正因为前缀匹配在**第一个不同 token 处立刻截断**，3 个 Bug 形成了一条经典的**级联失效瀑布**——每修复一个，下一个隐藏断点才会暴露出来：

| 排障阶段 | 12 轮总命中率 | 12 轮输入成本 | Turn-12 TTFT | Turn 2 首个分叉位置 |
|---|---:|---:|---:|---|
| 初始故障代码（Starter，3 个 Bug 都在） | **0.0%** | **$0.1937** | **1,225.1 ms** | `SYSTEM@3` |
| 仅修复 Bug 1（静态 System Prompt） | 16.5% | $0.1642 | 1,067.2 ms | `TOOLS@886` |
| 修复 Bug 1 + Bug 2（确定性 Tools） | 49.6% | $0.1054 | 809.6 ms | `MESSAGES[0]@2877` |
| **修复全部 3 个 Bug（目标健康态）** | **~87.0%** | **~$0.0406** | **~263.0 ms** | **`MESSAGES[1]@2910`（仅尾部新轮次）** |

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `prompt_builder.py` | 含 3 个前缀破坏 Bug 的提示词构建器（`build_system_prompt`、`serialize_tools`、`build_messages`） | **要（唯一需要修改的文件）** |
| `cache_sim.py` | 确定性 Prefix-KV 缓存与服务延迟/成本仿真引擎（含 token 级前缀 diff 诊断） | 不用 |
| `session_replay.py` | 12 轮 Coding Agent 排障会话剧本、`BASE_SYSTEM_PROMPT`、10 个工具定义与回放器 | 不用 |
| `incident_log.txt` | 模拟 P1 生产账单与延迟告警日志、SRE 排障备注 | 不用，先读它 |
| `demo.py` | 回放 12 轮会话并打印逐轮命中率、TTFT、成本及 `--diffs` 前缀分叉明细 | 不用，反复运行验证 |
| `tests/` | 16 个自动化验收测试（5 个基线语义测试 + 11 个排障与 SLO 测试） | 不用 |

### 接口约定与约束

`PromptBuilder` 暴露以下四个方法（请保持方法签名不变）：

- `build_system_prompt(self, turn: TurnInput) -> str`
- `serialize_tools(self, tools: Sequence[ToolSpec], turn: TurnInput) -> str`
- `build_messages(self, history: Sequence[Message], turn: TurnInput) -> List[Dict[str, str]]`
- `build_prompt(self, tools: Sequence[ToolSpec], history: Sequence[Message], turn: TurnInput) -> BuiltPrompt`

**重要约束（防作弊红线）**：

- 绝不能通过**删除**系统指令、删减工具 Schema、丢弃时间戳 / `request_id`、删掉 RAG 片段或裁剪对话历史来“伪造”省钱。
- 所有 5 个 `TestBaselineSemanticCompleteness` 测试会逐轮核查上述全部语义内容仍完整存在于渲染后的提示词中，端到端测试也会验证 12 轮总输入 token 量保持在真实区间。
- 仿真计费参数（`ServingPricing`）：未命中输入 `$3.00 / 1M tokens`、缓存命中输入 `$0.30 / 1M tokens`（**10x 折扣**）；基础开销 `80 ms`，未命中 prefill `0.16 ms/tok`，缓存命中 prefill `0.02 ms/tok`（**8x 加速**）；`block_size = 16`、`min_cache_tokens = 64`、`ttl_seconds = 300s`。

### 和真实推理引擎 / 厂商 API 的对应关系

| 本沙盒概念 | vLLM Automatic Prefix Caching | Anthropic Prompt Caching | OpenAI Prompt Caching |
|---|---|---|---|
| 线缆顺序 `SYSTEM → TOOLS → MESSAGES` | Chat Template 展平后的完整 token 序列 | 固定层级：`tools → system → messages` | 完整请求前缀（`developer/system + tools + messages`） |
| `block_size = 16` | PagedAttention KV block（默认 16 tokens） | 按缓存断点块匹配 | 128-token 增量块（1024 tokens 起步） |
| 10x 读取折扣 | 省 GPU 计算与显存带宽（自托管吞吐提升） | 缓存读取 0.1x（写入 1.25x，5m TTL） | 缓存输入通常 0.5x 或 0.1x（因模型而异） |
| `first_diff_token` 诊断 | 对比相邻请求 `prompt_token_ids` 最长公共前缀 | 观察 `cache_read_input_tokens` 与 `cache_creation_input_tokens` | 观察 `prompt_tokens_details.cached_tokens` |

## 步骤

1. **读现场日志并复现故障**：先阅读 `incident_log.txt`，然后运行：
   ```bash
   python3 demo.py --diffs
   ```
   确认当前 12 轮总命中率为 **0.0%**，Turn-12 TTFT 高达 **1,225.1 ms**，且每轮都在 `SYSTEM@3` 处发生分叉。
2. **运行测试建立基线**：
   ```bash
   python3 -m unittest discover -s tests -t .
   ```
   你会看到 `TestBaselineSemanticCompleteness` 的 **5 个测试全部通过**（说明系统功能完整、未丢数据），而其余 **11 个排障与 SLO 测试失败**。
3. **修复 Bug 1（静态化 System Prompt）**：
   - 检查 `prompt_builder.py` 中的 `build_system_prompt`。
   - 让 `build_system_prompt` 严格返回静态的 `self.base_system_prompt`，将 `turn.turn_number`、`turn.request_id`、`turn.now_iso` 迁移到 `build_messages` 末尾的本轮动态上下文中（不能删掉！）。
   - 运行 `python3 demo.py --diffs`：观察命中率从 `0.0%` 跳升到 `16.5%`，且首个分叉点下移到 **`TOOLS@886`**！
4. **修复 Bug 2（确定性工具 Schema 序列化）**：
   - 检查 `serialize_tools`：为什么第 2 轮在 `TOOLS@886` 就分叉了？
   - 改为按 `tool.name` 确定性排序，移除描述中每轮变化的 `(called Nx this session)` 计数器，并在 `json.dumps` 时传入 `sort_keys=True` 以保证嵌套参数字典键序不变。
   - 运行 `python3 demo.py --diffs`：观察命中率跳升到 `49.6%`，首个分叉点继续下移到 **`MESSAGES[0]@2877`**！
5. **修复 Bug 3（只追加不可变历史 + 动态上下文后置）**：
   - 检查 `build_messages`：这里隐藏了**两重**破坏前缀的操作——(a) 把每轮变化的 `turn.rag_snippets` 插在了历史消息最前面；(b) 给每条历史消息原地改写了 `[Message idx of total_messages]`，而 `total_messages` 每轮都在变！
   - 将 `history` 原样只追加复制，随后追加干净的 `turn.user_message`，再把本轮易变遥测元数据与 `turn.rag_snippets` 统一放在消息列表最末尾（作为独立尾部消息或附在当前 `user_message` 末尾均可）。
6. **全量验证**：
   - 运行 `python3 -m unittest discover -s tests -t .`，确认 16 个测试全部通过。
   - 运行 `python3 demo.py`，对照验收标准核对命中率、输入成本降幅和 Turn-12 TTFT。

## 验收标准

- `tests/` 中的 **16 个测试全部通过**（0 失败，0 错误）
- 运行 `python3 demo.py` 显示：
  - 12 轮总缓存命中率 **≥ 80%**（参考解约 **87.0%**）
  - 12 轮累计输入成本较未缓存基线降低 **≥ 60%**（参考解约降低 **78.3%**，便宜 **4.6 倍**）
  - Turn-12 TTFT **≤ 450 ms**，且第 2 轮到第 12 轮的稳态 TTFT 涨幅 **≤ 150 ms**（参考解仅约 **+11 ms**）
- 仅修改 `prompt_builder.py`，未篡改仿真器或测试文件
- 能不看代码口头回答以下面试高频问题：
  1. 为什么把时间戳从 System Prompt **开头**移到 System Prompt **末尾**仍然修不好这个故障？（提示：层级失效）
  2. 为什么即使工具列表按名字排序了，不加 `sort_keys=True` 在生产中依然可能触发偶发缓存抖动？
  3. 为什么本轮的 `turn.user_message` 要在追加易变元数据和 RAG **之前**保持干净，才能最大化下一轮的命中率？
  4. Prompt Cache 能显著降低 TTFT，但对**输出阶段（decode / TPOT）**和输出 token 费用有多大影响？

## 提示（按需逐条给出）

1. **先看 `First Diff Section`**：运行 `python3 demo.py --diffs`，仿真器已经帮你标出了每轮第一个不同 token 的精确位置和前后片段。每次只修当前最靠前的那个 section。
2. **Bug 1 注意别丢字段**：删除 `telemetry_header` 后，必须把 `turn.now_iso`、`turn.request_id`、`turn.turn_number` 放进 `build_messages` 的尾部消息里，否则 `test_turn_metadata_user_message_and_rag_preserved` 和 `test_volatile_telemetry_moved_out_of_system_prompt_into_messages` 会失败。
3. **Bug 2 有三处易变源**：(1) `_dynamic_tool_tiebreaker` 和 `-counts.get(...)` 改变了工具顺序；(2) `f"(called {used}x this session)"` 污染了工具描述；(3) `json.dumps(...)` 缺少 `sort_keys=True`，测试 `test_tools_serialization_is_order_and_json_key_invariant` 会故意倒序传入嵌套参数字典。
4. **Bug 3 的历史前缀必须逐字不变**：`session_replay.py` 在每轮结束后会把干净的 `Message("user", turn.user_message)`、`Message("assistant", ...)`、`Message("tool", ...)` 追加到 `history`。因此 `build_messages` 开头应当直接是 `[{"role": m.role, "content": m.content} for m in history]`。
5. **尾部布局的两种合法写法**：你可以 (a) 先追加 `{"role": "user", "content": turn.user_message}`，再追加一条独立的尾部 `user` 消息承载时间戳、request_id 和 RAG；或者 (b) 把时间戳、request_id 和 RAG 拼在当前 `turn.user_message` 文本的**末尾**（注意必须是末尾，不能放在 `user_message` 前面！）。两种写法都能在下一轮完整复用直至 `turn.user_message` 结束，命中率均为 ~87%。
6. **如果 `test_anti_cheat_realistic_prompt_volume_and_tail_isolation` 失败**：说明修改第 6 轮的 `now_iso`、`request_id`、`tool_usage_counts` 或 `rag_snippets` 时，影响了 `SYSTEM`、`TOOLS` 或 `MESSAGES[0..11]` 中的历史消息。检查是否有任何易变字段漏在历史前缀之前。

## 进阶（可选，适合面试追问）

- **缓存写入附加费（Cache Write Surcharge）与抖动“倒亏效应”**：在 `cache_sim.py` 中把新写入缓存的未命中 token 单价设为 `1.25x`（Anthropic 5 分钟 TTL 缓存写入计费模型）。算一算：如果存在 Bug 1 导致每轮全量写入却次次未命中，开启 Prompt Caching 反而比**不开缓存**贵了多少？
- **长会话上下文压缩（Compaction）与缓存失效的权衡**：如果会话拉长到 40 轮，上下文接近窗口上限必须做摘要压缩，为什么不能每轮滑动窗口删最早 1 条消息？试着给 `PromptBuilder` 设计一个**按固定阈值触发的批处理压缩**（例如每满 20 轮或超过 30k tokens 才集中压缩一次），并在仿真器里对比“每轮滑窗裁剪”与“阈值集中压缩”的总费用和 TTFT。
- **动态工具权限如何在不破坏缓存的前提下实现**：不同租户/角色可用工具集不同时，直接从 `tools` 列表删减工具会导致不同租户无法共享工具前缀。思考如何在保持全局规范化工具列表稳定的同时，用策略层拦截或固定分组（Tool Groups）折中。
- **多副本推理集群中的 Prefix-Aware Routing**：即便客户端像本实验这样把前缀做到 100% 稳定，如果负载均衡器采用普通轮询（Round-Robin）把同一会话的 12 轮请求打到 8 台无状态 vLLM 实例上，实际命中率会变成多少？生产中如何通过 Session Sticky / Consistent Hashing / Prefix-Aware Router（如 SGLang Router / vLLM Router）或分布式 KV Cache 存储（LMCache / Mooncake）解决？
