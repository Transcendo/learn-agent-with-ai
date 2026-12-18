---
id: ex.prompt.schema-repair-loop
title: 实现结构化输出严格 Schema 校验与定向错误回填修复循环
topics: [prompt.structured-output]
difficulty: 2
time_min: 50
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

只用 Python 3.9+ 标准库，从零实现一条生产级的**结构化输出严格校验与定向错误回填修复循环（Schema Validation & Targeted Error-Feedback Repair Loop）**，并通过全部 21 个单元测试。完成后你应该能：

- 实现严格子集 JSON Schema 校验器，避开 Python 里 `isinstance(True, int) == True` 与 `True == 1` 的隐蔽类型陷阱，并理解为什么**格式合法不等于业务正确**（必须叠加跨字段业务规则校验，见 `prompt.structured-output`）
- 按正确优先级把失败精确归类为四类：**`REFUSAL`（拒答）、`TRUNCATED`（截断）、`SYNTAX_ERROR`（语法错误）、`SCHEMA_OR_SEMANTIC_ERROR`（Schema 或业务规则违例）**
- 针对不同失败类型采取差异化恢复策略：**拒答快速终止（fast-fail）**、**截断自动扩大 `max_tokens` 预算**、**字段路径级错误回填（如 `$.items[1].amount: must be >= 0`）**、以及**重试耗尽后的可控兜底（fallback）**

## 背景

在生产 LLM 管线中，即便打开了 JSON Mode、Tool Calling 或原生结构化输出（Structured Outputs / 约束解码），程序侧依然不能裸奔：

1. **JSON Mode 只保语法，不保 Schema**；厂商的原生结构化输出也只支持 JSON Schema 子集，且无法表达跨字段业务不变量（例如 `end_date >= start_date`、`sum(weights) == 10` 或发票明细合计等于 `total_amount`）。
2. **`max_tokens` 截断和 `refusal` 拒答必须先于 JSON 解析处理**：如果把被截断的半截 JSON 当成普通语法错误，用同样的 `max_tokens` 盲目重试，只会死循环烧钱；把安全拒答当成格式错误去重试，更是白白浪费配额与延迟。
3. **一次校验要收集全部字段错误并带上精确路径**：直接回填“格式不对请重试”几乎没有信息量；回填 `$.items[1].amount: must be >= 0` 才能让模型在一轮内精准修好所有问题。

### 修复循环架构

```text
prompt (+ optional system_prompt)
        │
        ▼
┌────────────────────────────────────────────────────────┐
│  LLM 调用: llm(messages, max_tokens=current_max_tokens) │
└──────────────────────────┬─────────────────────────────┘
                           │ raw_text + stop_reason
                           ▼
             ┌───────────────────────────┐
             │    parse_and_classify()   │
             └─────────────┬─────────────┘
                           │
        ┌──────────────────┼──────────────────┬─────────────────────────┐
        ▼                  ▼                  ▼                         ▼
   [REFUSAL]          [TRUNCATED]      [SYNTAX_ERROR]      [SCHEMA_OR_SEMANTIC_ERROR]
  stop_reason        stop_reason        json.loads 失败       validate_schema() 或
  == "refusal"      == "max_tokens"   (默认不剥 Markdown)    business_validator() 失败
        │                  │                  │                         │
        ▼                  ▼                  └────────────┬────────────┘
   立即快退！        翻倍 max_tokens                       │
  (0 次重试)     (上限 max_tokens_cap)                     │
  status=                  │                               ▼
  "refusal"                └───────────────► build_repair_feedback()
                                             追加 user 修复消息，进入下一轮
                                                       │
                                       超过 max_retries 仍未通过？
                                         ├── 有 fallback ──► status="fallback"
                                         └── 无 fallback ──► status="exhausted"
```

### 文件

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `schema_repair.py` | 4 个 TODO：`validate_schema`、`parse_and_classify`、`build_repair_feedback`、`run_schema_repair_loop` | **要** |
| `fake_llm.py` | 脚本化假 LLM（`ScriptedLLM`）和回复构造函数（`ok_reply` / `json_reply` / `truncated_reply` / `refusal_reply`） | 不用 |
| `demo.py` | 串联 4 个真实采购单抽取场景的完整演示脚本 | 不用，完成后运行 |
| `tests/` | 21 个自动化验收测试 | 不用 |

### 接口约定

**LLM 调用**：`response = llm(messages, max_tokens=current_max_tokens)`

- `messages`：标准消息列表，元素形如 `{"role": "system" | "user" | "assistant", "content": str}`
- `max_tokens`：本次请求允许生成的最大输出 token 数
- `response`：`{"content": str, "stop_reason": "stop" | "max_tokens" | "refusal"}`

**已提供的数据结构**（均位于 `schema_repair.py`）：

- `ErrorKind(str, Enum)`：`TRUNCATED`、`REFUSAL`、`SYNTAX_ERROR`、`SCHEMA_OR_SEMANTIC_ERROR`
- `ValidationError(path, kind, message)`：不可变数据类，提供 `.format_line()` 返回 `f"{self.path}: {self.message}"`
- `ParseResult(ok, data=None, error_kind=None, errors=[])`
- `RepairResult(ok, status, data=None, error_kind=None, attempts=0, errors=[], messages=[])`，其中 `status` 为 `"ok" | "refusal" | "fallback" | "exhausted"`

**你要实现的 4 个函数**：

1. **`validate_schema(data, schema, path="$", business_validator=None) -> List[ValidationError]`**
   - 支持以下 JSON Schema 子集：

| 关键字 | 校验语义 | `ValidationError.kind` | 错误路径示例 |
|---|---|---|---|
| `type` | 支持单类型字符串或类型列表（如 `["string", "null"]`），涵盖 `object`/`array`/`string`/`integer`/`number`/`boolean`/`null`；**`bool` 不能通过 `integer`/`number`**，`float` 不能通过 `integer`。类型不匹配时当前节点直接返回，不再向下产生噪音错误 | `"type"` | `$.items[1].qty` |
| `enum` | 值必须与列表中的某一项在 JSON 语义下相等（**注意 `True` 不等于 `1`，`False` 不等于 `0`**） | `"enum"` | `$.status` |
| `minimum` / `maximum` | 仅对非 `bool` 数值生效，闭区间 `[minimum, maximum]` | `"minimum"` / `"maximum"` | `$.items[1].amount` |
| `minLength` / `maxLength` | 仅对字符串生效，长度闭区间 `[minLength, maxLength]` | `"minLength"` / `"maxLength"` | `$.order_id` |
| `required` | 对象必填键列表 | `"required"` | `$.age` |
| `additionalProperties` | 仅当显式为 `False` 时，拒绝 `properties` 之外的额外键 | `"additionalProperties"` | `$.extra_field` |
| `properties` | 对对象中已存在的已知键递归校验 | （子错误） | `$.customer.name` |
| `items` | 对数组每个元素递归校验 | （子错误） | `$.items[1].sku` |
| `business_validator` | 仅当 Schema 校验 **0 错误**时调用 `business_validator(data) -> List[str]`，每条转成 `ValidationError(path=path, kind="business_rule", message=msg)` | `"business_rule"` | `$` |

   - 返回结果必须按 `(e.path, e.kind, e.message)` 确定性排序。

2. **`parse_and_classify(raw_text, stop_reason, schema, business_validator=None, allow_fence_extract=False) -> ParseResult`**
   - 严格按优先级判定：`refusal` → `max_tokens` → JSON 解析（`allow_fence_extract=True` 时才从 ```` ```json ... ``` ```` 代码块中提取） → `validate_schema(..., business_validator=business_validator)`。
   - 任何失败分支均返回 `ok=False, data=None` 并填充对应 `error_kind` 和 `errors`。

3. **`build_repair_feedback(parse_result, next_max_tokens=None) -> str`**
   - 为 `TRUNCATED`、`SYNTAX_ERROR`、`SCHEMA_OR_SEMANTIC_ERROR` 分别构造简洁的修复指令：截断时明示 `truncated` / `max_tokens` 与新预算 `next_max_tokens`；语法与 Schema/业务错误时逐条列出 `err.format_line()`。

4. **`run_schema_repair_loop(llm, prompt, schema, *, system_prompt=None, business_validator=None, max_retries=2, initial_max_tokens=256, max_tokens_cap=1024, allow_fence_extract=False, fallback=None) -> RepairResult`**
   - `max_retries` 表示**初次调用失败后最多允许的重试次数**（总调用上限为 `1 + max_retries`；`max_retries=0` 表示只调 1 次、不重试；`< 0` 抛 `ValueError`）。
   - `REFUSAL`：立即返回 `RepairResult(ok=False, status="refusal", ...)`，不重试也不触发 `fallback`。
   - `TRUNCATED`：重试前将 `current_max_tokens = min(current_max_tokens * 2, max_tokens_cap)`，并在反馈中告知截断与新预算；非截断错误保持 `current_max_tokens` 不变。
   - 重试耗尽：提供 `fallback` 时调用 `fallback(last_outcome)` 返回 `status="fallback"`（`ok=False`，保留最后一次 `error_kind` 与 `errors`）；否则返回 `status="exhausted"`。耗尽时不要在 `messages` 末尾追加多余的 `user` 修复消息。

### 和真实 API 的对应关系

| 本实验 | OpenAI Chat Completions / Responses | Anthropic Messages |
|---|---|---|
| `stop_reason == "stop"` | `finish_reason == "stop"` / `status == "completed"` | `stop_reason == "end_turn"` |
| `stop_reason == "max_tokens"` | `finish_reason == "length"` / `incomplete_details.reason == "max_output_tokens"` | `stop_reason == "max_tokens"` |
| `stop_reason == "refusal"` | `message.refusal` 非空 / `content_filter` | `stop_reason == "refusal"` |
| `schema` + 事后校验 | `response_format={"type": "json_schema", "json_schema": {"strict": True, ...}}` + Pydantic 业务校验 | `tool_use` / `output_config.format` + Pydantic 业务校验 |

## 步骤

1. 先阅读 `fake_llm.py` 和 `schema_repair.py` 中的数据结构与文档字符串，弄清 4 类错误与消息历史结构。
2. 实现 `validate_schema`（建议把节点递归逻辑拆成私有函数 `_validate_node`，避免递归把 `business_validator` 传给子节点）。运行 `python3 -m unittest tests.test_schema_repair.TestValidateSchema` 验证 7 个用例全部通过。
3. 实现 `parse_and_classify`，注意 `refusal` 和 `max_tokens` 必须排在 `json.loads` 之前。运行 `python3 -m unittest tests.test_schema_repair.TestParseAndClassify` 验证 4 个用例全部通过。
4. 实现 `build_repair_feedback` 和 `run_schema_repair_loop`，运行全套测试：`python3 -m unittest discover -s tests -t .`。
5. 全部通过后运行 `python3 demo.py`，对照打印的 4 个场景输出，检查每一轮的 `max_tokens_per_call` 与发回给模型的修复消息。

## 验收标准

- `tests/` 中的 21 个测试全部通过
- `python3 demo.py` 完整跑通 4 个场景，能看到 Markdown 语法修复、类型/bool/枚举 + 业务规则两阶段修复、`max_tokens` 从 `128 -> 256` 自动恢复、以及拒答 1 次调用即终止
- 能口头解释：
  - 为什么即便启用了厂商的原生结构化输出（约束解码），服务端依然不能省掉业务规则校验和 `stop_reason` 检查？
  - Python 中 `isinstance(True, int)` 和 `True in [0, 1]` 分别会引发什么线上 Bug？
  - 为什么 `stop_reason == "max_tokens"` 必须在 `json.loads` 之前判断？遇到截断时为什么不能原样重试？
  - 为什么 `business_validator` 要放在 Schema 校验通过之后才执行？
  - 为什么模型拒答（`refusal`）既不能盲目重试，也不应该静默走重试耗尽的通用 `fallback`？

## 提示（按需逐条给出）

1. **Python `bool` 陷阱**：`bool` 是 `int` 的子类，判断 `integer` 要写 `isinstance(v, int) and not isinstance(v, bool)`；判断 `number` 要写 `isinstance(v, (int, float)) and not isinstance(v, bool)`（还可以加 `math.isfinite(v)` 排除 `NaN/Inf`）。
2. **`enum` 中的 `bool` 陷阱**：直接写 `data in schema["enum"]` 会把 `True` 误判成在 `[0, 1]` 里、把 `0` 误判成在 `[True, False]` 里。写一个小辅助函数 `_json_equal(a, b)`：只要任一方是 `bool`，就要求 `type(a) is type(b) and a == b`。
3. **避免递归误触发 `business_validator`**：让公开的 `validate_schema` 调用内部递归函数 `_validate_node(data, schema, path, errors)`；递归完成后，只有在 `not errors and business_validator is not None` 时才在顶层调用一次 `business_validator(data)`，最后统一 `errors.sort(key=lambda e: (e.path, e.kind, e.message))`。
4. **Markdown 代码块提取正则**：`re.compile(r"```(?:json)?[ \t]*\r?\n?(.*?)```", re.IGNORECASE | re.DOTALL)`。只在 `allow_fence_extract=True` 时使用；若文本里没有代码块，再退回对 `raw_text.strip()` 做 `json.loads`。
5. **类型不匹配直接 `return`**：当节点 `type` 检查失败时立即从 `_validate_node` 返回，不要再对一个字符串去检查 `minimum` 或 `properties`，否则会把无用噪音塞进修复提示。
6. **`max_tokens` 预算保护**：循环开始前用 `current_max_tokens = min(initial_max_tokens, max_tokens_cap)` 初始化；只在 `ErrorKind.TRUNCATED` 分支执行 `current_max_tokens = min(current_max_tokens * 2, max_tokens_cap)`，语法和 Schema 错误不要顺手翻倍预算。
7. **差一错误与消息卫生**：`total_attempts = max_retries + 1`，循环 `for attempt in range(1, total_attempts + 1):`。只有当 `attempt < total_attempts` 时才构造并追加 `user` 修复消息，这样最后一次失败退出时对话历史以 `assistant` 结尾，干净利落。

## 进阶（可选，适合面试追问）

- **滑动窗口修复历史**：如果业务允许较多重试（如复杂代码/长报表抽取），不断把历史失败输出和修复提示全量追加进 `messages` 会导致上下文膨胀和自我锚定（模型反复模仿自己前几轮的错误）。试着设计“只保留初始 prompt + 最近 1 轮失败回复与定向错误”的窗口策略，对比成本与修复率。
- **扩展 Schema 子集**：支持 `minItems` / `maxItems`、`pattern`（正则校验如 `YYYY-MM-DD`）、`oneOf` / `anyOf` 与 `$ref` 局部引用，并评估引入循环引用保护（深度上限）的必要性。
- **JSON Patch 局部修复**：当目标 JSON 非常大（例如 50 个字段只错了 2 个）时，让模型重新生成整个 JSON 既慢又容易引入新错误或再次触发 `max_tokens`。如何改成让模型只输出出错路径的补丁并在程序侧合并重验？
- **先推理后结论（Reasoning-before-Conclusion）**：在 Schema 中把 `evidence` / `reasoning` 字段放在结论字段之前，对比“单步带推理字段的结构化输出”与“两步法（先自由思考，再用轻量模型做结构化投影）”在准确率和 P95 延迟上的权衡。
- **线上可观测性指标**：为修复循环埋点统计 `first_pass_rate`（一次通过率）、`repair_success_rate`（修复成功率）、`avg_attempts`、按 `ErrorKind` 拆分的失败分布（尤其监控 `TRUNCATED` 和 `REFUSAL` 突增）以及 `fallback_rate`，并用这些指标决定何时需要改写 Prompt、调整 Schema 或升级模型。
