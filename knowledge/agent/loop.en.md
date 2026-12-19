---
id: agent.loop
lang: en
title: The Agent Loop
source_digest: 5f5b0eaee6af
translated: 2026-12-19
---

## TL;DR

At its core, an agent is a **loop**: based on the current context, the model decides whether to "answer directly" or "call a tool". If it calls a tool, the **host program (the harness)** executes the tool, writes the result back into the context, and hands control back to the model for its next decision, until a stop condition is met. This loop turns an LLM from a one-shot question answerer into a system that can complete tasks over multiple steps.

## Why it matters

A single LLM call can rely only on the knowledge in the model's parameters and on the current input: it cannot fetch real-time information, cannot take actions, and cannot adjust its approach based on intermediate results. Real tasks (looking things up, editing code, handling tickets) usually need a multi-step "observe → act → observe again" process, and the number of steps cannot be known in advance. The agent loop lets the model decide "what to do next" dynamically, while the program takes care of execution and constraints.

## How it works

One iteration of the loop consists of:

1. **Assemble the context**: the system prompt, the definitions of the available tools (name, description, parameter JSON Schema), the conversation history, and every earlier tool call and its result.
2. **Model inference**: the model outputs one of two things:
   - A text reply to the user (usually meaning the task is done)
   - One or more **structured tool calls** (tool name + arguments)
3. **Execute the tools**: **the harness executes them, not the model**. The model only expresses "what it wants to call". The harness validates the arguments, checks permissions, actually runs the tool, and captures the result or the error.
4. **Feed the results back**: append the tool results (including error messages) to the context as new messages.
5. **Decide whether to continue**: stop when the model gives a final reply, or when a step, time, or budget limit is hit.

```python
messages = [system_prompt, user_task]
for step in range(MAX_STEPS):
    resp = llm(messages, tools=TOOL_SCHEMAS)
    messages.append(resp)
    if not resp.tool_calls:           # no tool calls → treat it as the final answer
        return resp.text
    for call in resp.tool_calls:      # there may be several (parallel tool calls)
        try:
            result = execute(call)    # executed by the harness: argument validation / permissions / sandbox
        except Exception as e:
            result = f"ERROR: {e}"    # feed errors back too, so the model has a chance to correct itself
        messages.append(tool_result(call.id, result))
raise StepLimitExceeded()             # guards against infinite loops
```

```mermaid
flowchart LR
  C["Context"] --> M["LLM inference"]
  M -->|"Tool call"| H["Harness executes the tool"]
  H -->|"Result / error"| C
  M -->|"Final reply"| E["End"]
  H -.->|"Step / budget / timeout limit"| E
```

## Key details and variants

- **Workflows vs. agents**: if the steps are orchestrated in advance by code (chaining, routing, parallelization), it is a workflow. Only when the model decides the next step dynamically inside a loop is it an agent. If a problem can be solved with a workflow, prefer the workflow: it is more controllable, cheaper, and easier to debug.
- **ReAct**: has the model write out its reasoning explicitly before acting (Thought → Action → Observation). Modern native tool-calling APIs can be seen as its engineered form (see `agent.react`).
- **Parallel tool calls**: a single inference returns several independent calls, which the harness can run concurrently to cut down the number of rounds.
- **Human in the loop**: for high-risk operations (writing files, sending messages, making payments), pause the loop and resume only after a human confirms.
- **Subagents**: hand a subtask to another loop with its own independent context that returns only its conclusion; this keeps the main context from bloating (see `agent.multi-agent`).

## Engineering practice and trade-offs

| Problem | Common practice |
|---|---|
| Infinite loops / spinning in place | Maximum steps, repeated-call detection, total token and cost budgets, timeouts |
| Context bloat | Truncate or summarize overly long tool output, compress the history (compaction), store large results externally and pass back only a reference |
| Tool errors | Feed a readable error message back to the model instead of throwing and terminating; allow a bounded number of retries for retryable errors |
| Security | Least-privilege tool set, argument validation, sandboxed execution, human confirmation for sensitive operations; tool output may contain prompt injection |
| Observability | Record each step's input, output, tool calls, latency, and tokens (tracing) for replay and evaluation |
| Cost and latency | Every step resends the full history, so cumulative input tokens grow roughly quadratically with the number of steps: control tool output at the source, use prompt caching (stable prefix, append-only history), cut unnecessary steps, and choose the right model for each step |

### Production code comparison (Anti-Pattern vs Production Pattern)

```python
# Anti-Pattern: swallowed exceptions + no repeat circuit breaker + slicing that drops the system prompt
def run_bad(llm, tools, msgs, max_steps=20):
    for _ in range(max_steps):
        resp = llm(msgs[-12:])                   # Pitfall 1: FIFO slicing drops the system safety policy in msgs[0]
        msgs.append(resp)
        if not resp.tool_calls: return resp.text
        for c in resp.tool_calls:
            try: out = str(tools[c.name](**c.args))
            except Exception: out = ""           # Pitfall 2: the exception becomes an empty string; with no feedback the model reruns in place
            msgs.append({"role": "tool", "tool_call_id": c.id, "content": out})

# Production Pattern: budget pre-check + system-pinned trimming + normalized same-args circuit breaker + head/tail-truncated error feedback
def run_prod(llm, tools, msgs, cfg):
    used, last_sig, streak = 0, None, 0
    for _ in range(cfg.max_steps):
        ctx = trim_pin_system(msgs, cfg.max_msgs, cfg.max_ctx_chars)  # never drops the system message or leaves orphaned tool messages
        if used + estimate_tokens(ctx) > cfg.max_total_tokens: raise BudgetExceededError(used)
        resp = llm(ctx); used += resp.usage_tokens; msgs.append(resp)
        if not resp.tool_calls: return resp.text
        for c in resp.tool_calls:
            sig = (c.name, json.dumps(c.args, sort_keys=True, separators=(",", ":")))
            streak = streak + 1 if sig == last_sig else 1; last_sig = sig
            if streak >= cfg.max_consecutive_repeats: raise LoopDetectedError(sig)
            msgs.append({"role": "tool", "tool_call_id": c.id, "content": exec_safe_truncate(tools, c, cfg.max_tool_chars)})
    raise StepLimitExceeded(cfg.max_steps)
```

### Engineering reference magnitudes

The following are typical production magnitudes and derivable formulas for sizing the agent loop and designing its guardrails (not benchmark results from any particular paper):

| Dimension | Typical engineering magnitude / derived formula | What it means in practice |
|---|---|---|
| Cumulative input token growth | $T_{\text{in}}(N) = N S_0 + \frac{N(N-1)}{2}\Delta$ ($S_0$ is the initial prefix, $\Delta$ the amount added per step) | Example: with $S_0=3\text{K}, \Delta=1.5\text{K}$, 10 steps add up to about `97.5K` tokens, while 20 steps jump to `345K` tokens (about `3.5×`) |
| Step limit (`max_steps`) | `6–15` steps for online interaction; `20–50` steps for asynchronous background tasks | No clear progress after 15 steps usually calls for compaction or human intervention, not for blindly raising the step limit |
| Per-tool output truncation | `2,000–8,000` characters (about `600–2,500` tokens) | Keep the head and the tail first (preserving metadata and the trailing error stack); write the full large result to disk and provide a paged reading tool |
| Consecutive same-args circuit breaker / hard timeout | `2–3` consecutive identical calls; online timeout `30–90 s`, asynchronous `5–30 min` | Allow one retry for an occasional network failure and force the breaker before the 3rd execution; arguments must be normalized with `sort_keys=True` |
| Prompt cache hit gains | When the prefix is append-only and never rewritten, about `70%–90%` of input tokens in later steps can hit the cache | Cache hits can typically cut the input-side cost of long loops several-fold and noticeably reduce TTFT; sliding-window trimming at the head breaks the cache |

## Common misconceptions

- **Believing the model executes tools or code itself**: the model only outputs the intent to call; the power to execute lies with the harness, and so does the security boundary.
- **No stop condition**: relying only on "the model says it's done", with no step or budget limit.
- **The more tools, the better**: too many tools or vague descriptions raise the rate of wrong tool selection and eat up context.
- **Treating a framework as the answer**: only saying "implement it with LangChain / LangGraph" without being able to explain the loop itself and the engineering problems inside it.

## Interview angle

- Common question: "Explain how an agent basically works / How would you implement an agent from scratch?" (→ `q.agent.0001`)
- Debugging question: "An agent keeps calling the same tool until it hits the step limit. How do you troubleshoot it?" (→ `q.agent.0019`)
- Scenario question: "On long tasks, token cost and latency explode as the number of steps grows. How do you optimize?" (→ `q.agent.0020`)
- Hands-on debugging coding question: "A production agent runs out of steps, burns through its budget in a same-args infinite loop, and long logs crowd out the system safety prompt. How do you locate the cause and apply a minimal fix?" (→ `q.agent.0074`)
- Answer framework: **one-sentence definition → the four steps of the loop (inference, call, execute, feed back) → stress that execution happens in the harness → stop conditions → 2–3 production problems (context, errors, security, observability) → when not to use an agent**

## Hands-on

- **Basic implementation exercise `ex.agent.mini-loop`** (`exercises/agent/mini-loop/`, about 45 minutes, pure Python standard library): against the scripted fake model `ScriptedLLM`, implement tool-call dispatch, feeding results back by `tool_call_id`, handling parallel calls, feeding tool errors back, and the `max_steps` limit. Run the acceptance tests in your working copy: `python3 -m unittest discover -s tests -t .` (14 test cases).
- **Production incident debugging sandbox `ex.agent.debug-runaway-loop`** (`exercises/agent/debug-runaway-loop/`, about 55 minutes, paired with the hands-on coding interview question `q.agent.0074`): read the trace of a production P1 incident in `incident_log.txt`, then locate and fix three compounding defects in the existing runtime `runtime.py` — tool exceptions are silently swallowed; there is no normalized consecutive same-args circuit breaker and no pre-call token budget hard gate; a 50 KB raw log is left untruncated while the sliding window trims away the `system` safety prompt. Run the replay and the acceptance tests: `python3 demo.py && python3 -m unittest discover -s tests -t .` (16 test cases).

## References

- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents` (the distinction between workflows and agents, and when to use an agent)
- [LLM Powered Autonomous Agents](https://lilianweng.github.io/posts/2023-06-23-agent/) — `src.lilianweng-agent` (an overall framework of planning, memory, and tool use)
- [Hugging Face Agents Course](https://github.com/huggingface/agents-course) — `src.hf-agents-course` (the Thought-Action-Observation loop)
