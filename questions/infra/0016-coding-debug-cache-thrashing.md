---
id: q.infra.0016
title: 实战排障：修复多轮 Agent 会话 Prompt Cache 抖动与成本飙升 4 倍
topics: [infra.cost-latency, prompt.context-engineering]
type: coding
difficulty: 3
roles: [role.agent-engineer, role.ai-infra-engineer, role.llm-app-engineer]
exercise: ex.infra.debug-cache-thrashing
interview_weight: high
time_min: 20
sources:
  - id: src.claude-docs-prompt-caching
  - id: src.aie-book
  - id: src.anthropic-context-engineering
status: reviewed
updated: 2026-12-18
---

## 题目

在排障沙盒 `ex.infra.debug-cache-thrashing` 中，一个 12 轮 Coding Agent 排障会话上线后触发了 P1 成本与延迟告警（见 `incident_log.txt`）：
- Prompt Cache 命中率惨跌至 **0.0%**；
- 第 12 轮 TTFT 飙升至 **1,225ms**（呈线性恶化）；
- 单次会话输入费用高达 **$0.1937**，比预期贵了接近 **5 倍**。

请阅读 `starter/prompt_builder.py` 与模拟器 `cache_sim.py`，使用 `demo.py --diffs` 逐层定位全部 3 处破坏前缀缓存（Prefix KV Cache）的代码根因，并在**不丢失任何业务语义信息（时间戳、工具定义、动态 RAG 片段、全部历史消息均须保留）**的前提下完成最小化重构，使 12 轮会话缓存命中率恢复至 **≥ 80%**、跑通 `tests/test_cache_thrashing.py` 全部 16 个测试。

## 考察意图

考察候选人是否真正吃透 Prompt Prefix Caching（精确从 Token 0 开始最长公共前缀匹配）的底层物理约束，能否在真实多轮 Agent Prompt 组装代码里逐层揪出“隐藏在头部或中段的每轮抖动字节”并重构为严格的「静态前缀 + 追加式历史 + 尾部动态上下文」布局。

## 参考答案要点

1. **底层物理约束**：无论是 Anthropic/OpenAI API 的 Prompt Caching 还是 vLLM/SGLang 的 Automatic Prefix Caching（APC），其 KV Cache 复用都依赖**从第 0 个 Token 开始的逐字节精确前缀匹配**——前缀中只要有 1 个字符在每轮发生变化，该位置之后的全部 KV Cache 瞬间作废重算。
2. **定位并修复 3 处级联缓存失效 Bug**：
   - **Bug 1（System Prompt 头部混入动态遥测）**：每轮把 `now_iso / request_id / turn` 拼在系统提示第 1 行，导致从 Token 3 起全盘失效（命中率 0%）。**修复**：保持 System Prompt 100% 静态不变，把每轮动态时间戳/请求 ID 下沉到本轮末尾的 `user` 消息中。
   - **Bug 2（工具定义顺序飘忽 + 混入动态调用计数）**：工具列表未按名称固定排序、JSON key 未固定排序，且在工具 `description` 中动态注入了 `(called Nx)` 计数器，导致修完 Bug 1 后仍卡在 `TOOLS` 区块全部失效（命中率仅 ~16%）。**修复**：按工具名严格字典序排序、用 `json.dumps(..., sort_keys=True)` 规范序列化，并剥离工具定义中的动态运行态计数（如需告知调用次数，放到本轮尾部消息）。
   - **Bug 3（每轮原地改写历史 + 在历史头部前置插入动态 RAG）**：每轮动态 RAG 片段插在了对话历史**之前**，且把旧消息头改写为 `[Message i of N]`（随着总条数 `N` 每轮变化，每一条旧消息都被改写！），导致修完前两处后依然在 `MESSAGES[0]` 处失效（命中率仅 ~50%）。**修复**：将历史消息改为严格 **Append-Only（不可变前缀）**，移除动态总量 `N` 的原地改写，并将当轮动态 RAG 片段追加在本轮最新 `user` 消息尾部。
3. **定量验收效果**：三处全修后，12 轮会话前缀命中率从 **0.0% 跃升至 87.0%**，单会话输入成本从 **$0.1937 降至 $0.0406（降本 ~78% / 便宜 4.7x）**，第 12 轮 TTFT 从 **1,225ms 压降至 ~263ms（提速 4.5x）**。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 讲清 Prefix KV Cache 必须从 Token 0 逐字节精确匹配且存在级联失效特性 | 2 |
| 2 | 定位并修复 Bug 1（静态化 System Prompt，将动态时间/请求 ID 移至尾部） | 2 |
| 3 | 定位并修复 Bug 2（工具字典序 + `sort_keys` 规范序列化，剥离工具描述内动态计数） | 3 |
| 4 | 定位并修复 Bug 3（历史消息严格 Append-Only 禁止原地改写、动态 RAG 后置），不丢任何语义且命中率 ≥ 80% | 3 |

## 追问链

1. **追问**：为什么你在修完 Bug 1 后跑了一次测试，发现命中率只从 0% 涨到了 16.5%，而把三个 Bug 全修完后直接飙升到 87%？这说明排查 Prompt Cache 问题必须采用什么顺序？
   - **深水区踩分点**：Prefix Cache 是**严格单调前缀阻塞（Cascading Invalidation）**的——前面的字节没稳定，后面就算做得再完美也 100% 不会命中！因此排查必须严格按 **从左到右（Token 0 → 末尾）逐段比对首次分叉点（`first_diff_token`）**：先稳 System Prompt → 再稳 Tools Schema → 再稳历史前缀（Append-Only），每修完一层重看下一层的首次分叉位置，直到分叉点被推到本轮最新 User 输入之前。
   - **伪回答警示**：说“三个 Bug 各自贡献大概 30% 的命中率，先修哪个都一样”（忽略前缀阻塞的级联效应，先修 Bug 3 不修 Bug 1 时命中率仍然是 0%！）。
2. **追问**：现实中 Agent 的上下文最终还是会涨满窗口需要做历史压缩（Compaction）。一旦触发压缩重写了历史前缀，Prompt Cache 必然失效一次。你怎么设计压缩触发策略，避免“每轮都微调压缩”把缓存打穿？
   - **深水区踩分点**：**滞回阈值批量压缩（Hysteresis / High-Low Watermark Compaction）**而非滑动窗口逐轮淘汰！比如滑动窗口每轮丢掉最老 1 条消息，会导致**每一轮**都从 `MESSAGES[0]` 破坏前缀、缓存命中率跌回 ~15%；正确做法是允许上下文严格追加增长直到触及高水位（如 80K tokens），一次性批量压缩回低水位（如 20K tokens），在接下来 15–20 轮内再次保持 Append-Only 享受 >85% 的缓存命中，把一次缓存重建的冷启动成本摊薄到后续几十轮中。
   - **伪回答警示**：回答“用固定长度滑动窗口只保留最近 10 轮对话就能省 Token 又命中缓存”（每来新的一轮窗口整体前移 1 格，实际上是缓存杀手！）。
3. **追问**：如果线上多轮会话的用户思考间隔经常超过 5 分钟（刚好超过 API 常见的 5 分钟缓存 TTL），你的系统有哪些工程手段应对 TTL 过期？
   - **深水区踩分点**：① 先按真实会话的轮间间隔分布（Turn-to-Turn Inter-arrival Time）做统计测量，确认有多少比例的请求落在了 5 分钟之外；② 对高价值高频长会话（>50K 前缀）评估使用厂商提供的 **长 TTL 缓存档位（如 1 小时 TTL，核算写入溢价 vs 重算成本盈亏平衡点）**；③ 自建推理引擎（vLLM/SGLang）时开启 **HBM → 主机 DRAM/NVMe 分级 KV 卸载 + 亲和路由**，把热会话前缀低成本驻留到几十分钟甚至小时级。
   - **伪回答警示**：回答“写个定时任务每隔 4 分钟偷偷给模型发一条‘你好’来保活缓存”（既产生额外 API 计费和无效生成延迟，在多用户并发下还浪费宝贵配额，除非经过严格 ROI 精算一般不推荐无脑保活）。

## 常见错误 / 减分项

- 为了让前缀不变，直接删掉时间戳、动态 RAG 上下文或历史消息（破坏业务语义完整性）
- 用滑动窗口每轮丢弃最老一条消息，反而制造了新的每轮缓存抖动
- 只把系统提示里的动态时间删掉，漏掉工具 JSON 键无序、工具描述中动态计数或历史消息 `[i of N]` 原地改写
- 忽视前缀缓存的级联失效顺序，未用“相邻两轮首次分叉点”定位根因
