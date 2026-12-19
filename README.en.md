<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/header-en-dark.png">
  <img alt="learn-agent-with-ai: Learn AI engineering, with AI" src="docs/assets/header-en-light.png" width="600">
</picture>

[简体中文](README.md) · **English**

An AI engineering tutor and interviewer that runs inside Claude Code, Codex and Cursor.<br>
Find your gaps, learn the mechanisms, write and debug code, sit mock interviews, and review before you forget.

[![CI](https://img.shields.io/github/actions/workflow/status/Transcendo/learn-agent-with-ai/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/Transcendo/learn-agent-with-ai/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776ab?style=flat-square&logo=python&logoColor=white)](#quick-start)
[![Zero dependencies](https://img.shields.io/badge/dependencies-0-2da44e?style=flat-square)](tools/lal.py)
[![License](https://img.shields.io/badge/license-MIT%20%2B%20CC%20BY--SA%204.0-6e56cf?style=flat-square)](#license)

</div>

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-en-dark.png">
  <img alt="A coding interview: the question, the incident brief, 16/16 tests passing, cache hit rate from 0% to 87%, a follow-up, and a 0.85 score from an isolated grader" src="docs/assets/hero-en-light.png" width="100%">
</picture>

> **Language.** The source content is written in Chinese. English learners get the full experience: the tutor teaches, interviews and reports in English, reads English translations where they exist, and translates the rest on the fly. See [Chinese and English](#chinese-and-english).

## Why use it

Ask a chatbot and you learn whatever comes up, and it forgets what you already know. This repo gives it a curriculum, a record and an exam:

- **A baseline.** 4 role models and 4 thirty-day paths. Every answer is logged locally, and mastery and review dates are computed by a script, not remembered by the model.
- **Real interviews.** The interviewer only asks. An isolated grader scores against a rubric and follow-up anchors, calibrated to catch memorized answers and buzzword padding.
- **Hands-on labs.** 16 labs: build an agent loop, an MCP server or hybrid retrieval from scratch, or fix a production system with three hidden bugs. All auto-graded.
- **Nothing to install.** No database, no API key, no third-party packages. Python 3.9+ is enough.

## Quick start

```bash
git clone https://github.com/Transcendo/learn-agent-with-ai.git
cd learn-agent-with-ai
claude
```

Then type a command:

```text
/learn                     Continue your path; the first run sets up a profile
/learn agent.harness       Learn a topic, or search by keyword: /learn prompt cache
/interview                 A 45–60 minute mixed mock interview for your role
/interview type=coding     Coding and debugging only; add focus=agent to narrow it
/interview type=design     System design with back-of-the-envelope estimates
/recall                    Review what is due today, including past mistakes
/progress                  Role readiness, weak topics, daily time to interview day
```

With Codex, Cursor or Gemini CLI, just say "start learning" or "give me a mock interview"; they read [AGENTS.md](AGENTS.md). Write to the agent in English and it will answer in English.

<details>
<summary>Optional: show your learning status when a session starts</summary>

<br>

Add this to your local `.claude/settings.local.json` (already in `.gitignore`):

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

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/loop-en-dark.png">
  <img alt="Diagnose → Learn → Build → Interview → Recall, with weak spots and due items flowing back to Learn" src="docs/assets/loop-en-light.png" width="100%">
</picture>

- **Playbook-driven.** Every mode is a step-by-step playbook in [`playbooks/`](playbooks), routed from [`AGENTS.md`](AGENTS.md), so it is not tied to one agent.
- **State lives in a script.** [`tools/lal.py`](tools/lal.py) logs answers, computes mastery, picks questions without repeats, and schedules reviews. The agent never does the arithmetic.
- **Isolated grading.** The grader sees only the question and your answer, not the hints or small talk from the interview.
- **Your data stays local.** Your profile, answer history and resume live in `learner/`, which is git-ignored.

## Four roles

| Role | Focus |
|---|---|
| [Agent Engineer](curriculum/paths/agent-engineer-30d.yaml) | Tool use, planning, memory, MCP, harness design, multi-agent, safety |
| [LLM Application Engineer](curriculum/paths/llm-app-engineer-30d.yaml) | Prompt and context engineering, RAG, structured output, evaluation |
| [LLM Algorithm Engineer](curriculum/paths/llm-algo-engineer-30d.yaml) | Transformers, pretraining, SFT, PEFT, alignment, reasoning models |
| [AI Infra Engineer](curriculum/paths/ai-infra-engineer-30d.yaml) | Inference optimization, KV cache, serving, quantization, cost and latency |

Each path runs 30 days in four weekly stages, each ending in an interview-style checkpoint. If you already know a topic, say so and answer one verification question to skip it.

## Labs

All 16 labs use only the Python standard library, with a deterministic `ScriptedLLM` and offline data instead of a real model. Every lab ships with automated tests (339 in total), and CI checks that the reference solution passes and the starter code does not. See [`exercises/`](exercises).

**Debugging sandboxes.** Each one runs fine on the happy path but hides three bugs that would page someone in production, with an incident log to start from.

| Incident | Before → after |
|---|---|
| **[Runaway agent loop](exercises/agent/debug-runaway-loop)**<br><sub>swallowed exceptions · identical calls looping until the budget is gone · a huge tool output crowding out the system prompt</sub> | 12/16 tests failing → all pass |
| **[Confused MCP deputy](exercises/agent/debug-confused-deputy)**<br><sub>two MCP servers shadowing each other's tools · a poisoned tool description · secrets leaking across servers</sub> | 12/15 tests failing → all pass |
| **[RAG recall collapse](exercises/rag/debug-recall-collapse)**<br><sub>fixed-size chunks cutting tables and code · off-by-one RRF ranks with overwritten scores · rewrites losing the entity</sub> | Recall@5 0.42 → 1.00 |
| **[Inflated LLM judge](exercises/eval/debug-inflated-judge)**<br><sub>position bias · a preference for longer answers · few-shot examples leaking into the eval set</sub> | Win rate 87.5% (ship) → 37.5% (block) |
| **[Prompt-cache thrashing](exercises/infra/debug-cache-thrashing)**<br><sub>a live timestamp atop the system prompt · tools reordered by call count · retrieved chunks before the history</sub> | Hit rate 0% → 87%, cost −78% |

<details>
<summary><b>Build from scratch</b>: 11 core mechanisms</summary>

<br>

| Lab | What you build |
|---|---|
| `ex.agent.mini-loop` | A minimal agent loop: tool calls, parallel execution, error feedback, step limit |
| `ex.agent.mini-tool-server` | An MCP-style JSON-RPC 2.0 tool server: discovery, argument validation, protocol errors vs. tool errors |
| `ex.agent.mini-harness` | A coding-agent harness: line-numbered reads, unique-match edits, `deny / ask / allow` permission hooks, compaction that never splits a tool call from its result |
| `ex.agent.subagent-handoff` | Context-isolated subagent dispatch: read-only permissions, bounded JSON summaries, measured context pollution |
| `ex.rag.naive-to-hybrid` | BM25, dense retrieval and RRF fusion, compared with Recall@k |
| `ex.rag.agentic-multihop` | Multi-hop retrieval: query decomposition, stop when evidence suffices, break on repeated queries, refuse when evidence is missing |
| `ex.prompt.injection-defense` | Three layers of prompt-injection defense for an email assistant: delimiters, tool and domain policy, taint tracking; prints a 7×5 attack matrix |
| `ex.prompt.schema-repair-loop` | Strict JSON Schema validation (a `bool` is not an `int`), failure triage and a targeted repair loop |
| `ex.eval.judge-agreement` | Judge–human agreement, Cohen's kappa, position-bias measurement and swap-order debiasing |
| `ex.eval.trajectory-grader` | Agent trajectory grading: end-state assertions, tool-ordering contracts, oscillation detection, unbiased `pass@k` and `pass^k` |
| `ex.llm.kv-cache-budget` | KV-cache memory for MHA and GQA, max concurrency under tensor parallelism, prefill and decode latency estimates, prompt-cache cost |

</details>

## Content

| Domain | Notes | Questions | Labs |
|---|---:|---:|---:|
| **Agents**<br><sub>loop · tool use · planning · memory · MCP · skills · multi-agent · harness · safety</sub> | 14 | 40 | 6 |
| **RAG**<br><sub>chunking · hybrid retrieval · reranking · query rewriting · evaluation · agentic RAG · GraphRAG</sub> | 8 | 23 | 3 |
| **Prompt and context engineering**<br><sub>chain of thought · structured output · context engineering · injection defense</sub> | 5 | 14 | 2 |
| **LLMs**<br><sub>tokenization · decoding · architecture · pretraining · SFT · PEFT · alignment · reasoning models · long context · inference optimization</sub> | 11 | 33 | 1 |
| **Foundations**<br><sub>ML basics · neural networks · embeddings · attention · Transformers</sub> | 5 | 14 | — |
| **Evaluation**<br><sub>LLM evaluation · LLM-as-a-judge · agent evaluation · benchmarks</sub> | 4 | 12 | 3 |
| **LLMOps**<br><sub>observability · cost and latency · guardrails · serving · quantization</sub> | 5 | 15 | 1 |
| **System design**<br><sub>method · coding agents · deep research · enterprise RAG · support agents</sub> | 5 | 18 | — |
| **Interview skills**<br><sub>self-introduction · project deep dives</sub> | 2 | 6 | — |
| **Total** | **59** | **175** | **16** |

- **Notes** follow one structure: TL;DR, how it works, variants, engineering trade-offs, misconceptions, interview angle, hands-on, references. The 36 core topics include side-by-side "naive vs. production" code and the numbers worth remembering.
- **Questions** each have a 10-point rubric, a follow-up chain and common mistakes. By type: 71 concept, 67 scenario, 18 system design, 13 coding, 6 project deep dive. For 91 high-frequency questions, follow-ups include what earns credit and how to spot a memorized answer.

## Quality

- **Written and reviewed by AI.** Content is written by frontier models such as Claude, then fact-checked note by note by a separate AI reviewer with its own context, against primary sources such as official docs and papers. The 294 sources are registered in [`sources/`](sources), and their licenses decide what may be adapted.
- **CI on every commit.** Structure and cross-reference checks, both directions of lab verification, and unit tests for `lal.py`, on Python 3.9 and 3.12.
- **A calibrated grader.** 30 questions and 112 cases, including three adversarial kinds: answers that collapse under follow-up, buzzword padding without mechanism, and plain-spoken answers that are fully correct. In the latest blind run, 109 of 112 scores fell in the expected range, and good, medium and bad answers to the same question were never ranked out of order. See [`evals/grader/`](evals/grader/README.md).
- **Kept fresh by volatility.** Each topic has a 90-, 180- or 365-day freshness window. A weekly job flags stale notes and upstream changes and opens an issue.

Found something wrong or outdated? Please [open a content fix](https://github.com/Transcendo/learn-agent-with-ai/issues/new?template=content-fix.yml).

## Chinese and English

Chinese is the default; English is fully supported:

- Talk to the tutor in English and all lessons, questions, feedback and interview reports will be in English. Say "switch to English" or "用中文" at any time.
- Translations live next to their source as `*.en.md`; anything not yet translated is translated by the agent on the fly. Grading always uses the original rubric.

Design documents under `docs/` are in Chinese.

## Contributing

Fixes, new questions and translations are welcome; see [CONTRIBUTING.en.md](CONTRIBUTING.en.md).

<details>
<summary>Maintainer commands</summary>

<br>

```bash
python3 tools/lal.py lint --check-stale                  # structure, cross-references, freshness
python3 tools/lal.py verify-exercises                    # solutions must pass, starters must fail
python3 -m unittest discover -s tools -p "test_*.py"     # unit tests for lal.py
python3 tools/lal.py coverage --todo                     # what to write next, by role weight
python3 tools/lal.py i18n --missing                      # content without an English translation
python3 tools/lal.py calibrate                           # grader calibration set format check
python3 tools/lal.py sync-sources --check                # check external sources
python3 docs/assets/build_assets.py                      # re-render README images (needs Chrome)

# data for the static site
python3 tools/lal.py export-site --out site/public/data/catalog.json
```

</details>

<details>
<summary>Repository layout</summary>

<br>

```text
curriculum/   topic taxonomy (59 topics with freshness levels), 4 role models, 4 thirty-day paths
knowledge/    59 notes (*.en.md for English translations)
questions/    175 interview questions
exercises/    16 labs (starter / tests / solution)
evals/        grader calibration set and past blind runs
sources/      external source registry and license policy
playbooks/    step-by-step playbooks for every mode, shared by all agents
templates/    templates for content, translations and the learner profile
tools/        lal.py and its unit tests
.claude/      Claude Code commands (skills) and the grader and curator subagents
learner/      your local learning state (never committed)
docs/         architecture, content spec, roadmap and README images
```

</details>

## License

Code is [MIT](LICENSE). Learning content is [CC BY-SA 4.0](LICENSE-CONTENT.md).
