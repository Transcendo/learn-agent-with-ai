"""Deterministic 12-Turn Coding Agent Session Replay Fixture.

Simulates a realistic production Coding Agent troubleshooting a P1 duplicate
webhook billing incident in a Python microservice (`billing-gateway`).

Provides:
- `BASE_SYSTEM_PROMPT`: Production coding agent system prompt (~1,000 tokens).
- `CODING_TOOLS`: 10 coding/debugging tool definitions with JSON schemas (~1,800 tokens).
- `SESSION_TURNS`: 12 sequential scripted turns with timestamps, request IDs,
  freshly retrieved RAG snippets, cumulative tool usage counts, and realistic
  assistant + tool outputs.
- `build_session_prompts(...)`: Builds all 12 `BuiltPrompt` objects without serving.
- `replay_session(...)`: Replays all 12 turns through `PrefixKVCacheEngine` and
  returns a `SessionReport` with hit-rate, cost, and TTFT telemetry.

Do NOT modify this file during the exercise. Fix `prompt_builder.py` instead.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from cache_sim import BuiltPrompt, PrefixKVCacheEngine, ServingPricing, TurnMetrics
from prompt_builder import Message, PromptBuilder, ToolSpec, TurnInput


BASE_SYSTEM_PROMPT = """You are an autonomous Principal Software Engineer Coding Agent operating inside a deterministic sandbox for the `billing-gateway` microservice repository.

## Mission & Engineering Standards
1. Diagnose production incidents from concrete evidence: inspect source files, logs, git history, and test outputs before proposing any patch.
2. Never guess file paths, function signatures, database schema fields, or error strings. Always verify with `read_file`, `grep_code`, or `list_files`.
3. Keep every code change minimal, backward-compatible, concurrency-safe, and covered by deterministic regression tests.
4. Preserve strict financial correctness: duplicate webhook deliveries MUST NEVER produce duplicate ledger charges, partial ledger commits, or orphaned pending locks.
5. Respect concurrency primitives: all check-and-mark idempotency operations must execute atomically via compare-and-swap (CAS) or conditional unique writes with bounded lease TTLs so crashed workers cannot permanently wedge an invoice key.
6. Retry behavior must enforce exponential backoff with bounded jitter, respect `Retry-After` headers, and avoid enqueuing duplicate jobs when downstream timeouts occur after remote acceptance.

## Repository Architecture Map (`billing-gateway/`)
- `billing_gateway/app.py`: HTTP entrypoints, middleware chain, structured request logging, and health probes.
- `billing_gateway/webhook_handler.py`: Stripe/Adyen webhook signature verification, payload normalization, idempotency guard orchestration, and invoice settlement dispatch.
- `billing_gateway/idempotency.py`: Distributed idempotency store abstraction (`IdempotencyStore`), lease state machine (`PENDING -> COMPLETED | FAILED`), CAS acquisition, and stale-lease takeover semantics.
- `billing_gateway/ledger.py`: Double-entry accounting journal writer (`LedgerService.post_charge`), immutable transaction rows, and invariant checks (`sum(debits) == sum(credits)`).
- `billing_gateway/rate_limiter.py`: Per-tenant token-bucket rate limiter, burst ceiling enforcement, and upstream retry storm protection.
- `billing_gateway/retry_queue.py`: Dead-letter and delayed retry scheduler, backoff policy calculator, deduplication key tracking, and worker visibility timeout handling.
- `billing_gateway/config.py`: Typed environment configuration loader, default timeouts, lease TTL bounds, and feature flags.
- `billing_gateway/metrics.py`: Prometheus counter/histogram emitters for webhook latency, duplicate drops, lock contention, and retry depth.
- `tests/test_webhook_idempotency.py`: Unit and multithreaded race-condition tests covering concurrent duplicate deliveries and worker crash recovery.
- `tests/test_retry_queue.py`: Backoff jitter bounds, deduplication key enforcement, and 504 timeout handling tests.
- `tests/test_rate_limiter.py`: Token bucket refill math, burst saturation, and per-tenant isolation tests.

## Tool Execution & Verification Protocol
- Read relevant modules fully before editing; avoid blind line-number edits.
- Use `edit_patch` for targeted unified diffs on existing files; use `write_file` only when creating new files or complete rewrites are unavoidable.
- After every patch, run the narrowest failing test suite first (`run_tests`), then run the full regression suite and `lint_check` before concluding.
- Inspect `git_diff` prior to writing your final summary to guarantee no debug prints, temporary files, or unrelated formatting churn remain.
- When diagnosing race conditions, explain the exact interleaving timeline across threads or workers (Worker A vs Worker B), cite exact file paths and line numbers, and verify the regression test deterministically reproduces the failure without the fix.

## Security & Operational Guardrails
- Never log raw payment card tokens, webhook signing secrets, or customer PII in error messages or telemetry tags.
- Never disable TLS verification, bypass HMAC signature checks, or relax idempotency key uniqueness constraints to make tests pass.
- Flag any migration that requires backward-compatible dual-read/dual-write rollout ordering across canary and primary pods.
- Structure final incident reports with: (a) Root Cause Timeline, (b) Exact Files Modified, (c) Verification Evidence from Tests & Lint, and (d) Safe Production Rollout & Monitoring Plan.

## Prompt Efficiency & Context Discipline
- Reference exact symbol names and error codes returned by tools rather than repeating raw boilerplate.
- Separate immutable historical observations from current turn runtime metadata and freshly retrieved repository docs.
- Keep diffs concise, self-documenting, and strictly scoped to the verified failure mode."""


CODING_TOOLS: Tuple[ToolSpec, ...] = (
    ToolSpec(
        name="read_file",
        description="Read a UTF-8 source, config, or test file from the repository workspace with optional inclusive line range bounds.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository-relative path to the file to read, e.g. 'billing_gateway/idempotency.py'.",
                },
                "start_line": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Optional 1-indexed inclusive start line number.",
                },
                "end_line": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Optional 1-indexed inclusive end line number.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="edit_patch",
        description="Apply an exact search-and-replace code edit to an existing repository file after verifying surrounding context.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository-relative file path to modify.",
                },
                "old_text": {
                    "type": "string",
                    "description": "Exact existing snippet to locate uniquely in the target file.",
                },
                "new_text": {
                    "type": "string",
                    "description": "Replacement code snippet preserving surrounding indentation and types.",
                },
                "dry_run": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, validate match uniqueness and return preview diff without writing.",
                },
            },
            "required": ["path", "old_text", "new_text"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="write_file",
        description="Create a new repository file or overwrite an existing file with complete UTF-8 contents.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository-relative destination path.",
                },
                "content": {
                    "type": "string",
                    "description": "Complete UTF-8 file contents to write.",
                },
                "overwrite": {
                    "type": "boolean",
                    "default": False,
                    "description": "Must be set to true to overwrite an existing file.",
                },
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="grep_code",
        description="Search repository source files using a regular expression pattern and return matching lines with file paths and line numbers.",
        parameters={
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Regular expression or literal symbol name to search across source files.",
                },
                "directory": {
                    "type": "string",
                    "default": ".",
                    "description": "Subdirectory to scope the search.",
                },
                "file_glob": {
                    "type": "string",
                    "default": "*.py",
                    "description": "Filename glob pattern filter such as '*.py' or '*.yaml'.",
                },
                "max_results": {
                    "type": "integer",
                    "default": 50,
                    "minimum": 1,
                    "maximum": 200,
                    "description": "Upper bound on returned matches.",
                },
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="list_files",
        description="List files and subdirectories inside a repository path with file sizes and optional depth limit.",
        parameters={
            "type": "object",
            "properties": {
                "directory": {
                    "type": "string",
                    "default": ".",
                    "description": "Repository-relative directory path to enumerate.",
                },
                "max_depth": {
                    "type": "integer",
                    "default": 3,
                    "minimum": 1,
                    "maximum": 6,
                    "description": "Maximum directory traversal depth.",
                },
                "include_hidden": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether to include dot-prefixed configuration files.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="run_tests",
        description="Execute unittest or pytest test modules in the isolated sandbox and return exit code, summary, and failure tracebacks.",
        parameters={
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "default": "tests",
                    "description": "Specific test file path, test class, or directory to run.",
                },
                "pattern": {
                    "type": "string",
                    "default": "test_*.py",
                    "description": "Test discovery glob pattern.",
                },
                "verbose": {
                    "type": "boolean",
                    "default": True,
                    "description": "Print per-test execution status lines.",
                },
                "timeout_sec": {
                    "type": "integer",
                    "default": 60,
                    "minimum": 5,
                    "maximum": 300,
                    "description": "Hard execution timeout in seconds.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="git_diff",
        description="Show the unified git diff for unstaged or staged workspace changes, optionally scoped to specific file paths.",
        parameters={
            "type": "object",
            "properties": {
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of file paths to restrict diff output.",
                },
                "staged": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, display staged index diff instead of working tree diff.",
                },
                "context_lines": {
                    "type": "integer",
                    "default": 3,
                    "minimum": 0,
                    "maximum": 20,
                    "description": "Number of unified diff context lines around hunks.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="git_log",
        description="Inspect recent git commits affecting the repository or a specific file path to correlate regressions with deployments.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Optional file or directory path to filter commit history.",
                },
                "limit": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Maximum number of commits to return.",
                },
                "include_patch": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include abbreviated patch summary for each commit.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="inspect_logs",
        description="Query structured JSON service logs from the staging or incident replay archive filtered by time window, level, or event key.",
        parameters={
            "type": "object",
            "properties": {
                "service": {
                    "type": "string",
                    "default": "billing-gateway",
                    "description": "Logical service identifier.",
                },
                "level": {
                    "type": "string",
                    "enum": ["DEBUG", "INFO", "WARN", "ERROR"],
                    "default": "ERROR",
                    "description": "Minimum severity threshold to return.",
                },
                "query": {
                    "type": "string",
                    "description": "Optional substring or invoice/request correlation ID filter.",
                },
                "limit": {
                    "type": "integer",
                    "default": 40,
                    "minimum": 1,
                    "maximum": 200,
                    "description": "Maximum number of structured log records.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="lint_check",
        description="Run static style, typing, and import hygiene checks over modified Python files and return structured diagnostics.",
        parameters={
            "type": "object",
            "properties": {
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Files or directories to check; defaults to whole repository.",
                },
                "strict_types": {
                    "type": "boolean",
                    "default": True,
                    "description": "Enable strict optional and return-type annotation verification.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
)


@dataclass(frozen=True)
class ScriptedTurn:
    """One turn in the deterministic 12-turn Coding Agent replay."""

    turn_input: TurnInput
    assistant_reply: str
    tool_output: str


# Base epoch: 2026-12-18T09:00:00Z = 1797584400.0
_T0 = 1797584400.0

SESSION_TURNS: Tuple[ScriptedTurn, ...] = (
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=1,
            now_iso="2026-12-18T09:00:00Z",
            now_epoch=_T0 + 0.0,
            request_id="req_bg_8f01",
            user_message=(
                "P1 incident INC-4821: under webhook burst traffic, invoice inv_99381 "
                "was charged twice in `billing_gateway`. Please inspect the repository layout "
                "and incident error logs first to locate the duplicate settlement path."
            ),
            rag_snippets=(
                "Runbook RB-104 (Webhook Settlement): Every payment webhook carries an "
                "upstream `event_id` header. `billing_gateway` must guarantee at-most-once "
                "invocation of `LedgerService.post_charge` even when Stripe retries within 50ms.",
                "Alert Summary INC-4821: Duplicate ledger entry detected for `inv_99381` "
                "(amount=4900 cents, currency=USD) across pod-a and pod-b within 14ms.",
            ),
            tool_usage_counts={},
        ),
        assistant_reply=(
            "I will inspect the repository tree and pull ERROR/WARN incident logs for "
            "`inv_99381` so we can trace the exact execution timeline across both pods "
            "before opening the handler source code.\n"
            'Tool calls: list_files(directory="."), inspect_logs(level="WARN", query="inv_99381")'
        ),
        tool_output=(
            "[list_files] billing_gateway/{app.py, config.py, idempotency.py, ledger.py, "
            "metrics.py, rate_limiter.py, retry_queue.py, webhook_handler.py}; "
            "tests/{test_rate_limiter.py, test_retry_queue.py, test_webhook_idempotency.py}\n"
            "[inspect_logs]\n"
            '{"ts":"08:41:12.104Z","pod":"bg-pod-a","level":"INFO","event":"webhook.received","event_id":"evt_7741","invoice":"inv_99381"}\n'
            '{"ts":"08:41:12.109Z","pod":"bg-pod-b","level":"INFO","event":"webhook.received","event_id":"evt_7741","invoice":"inv_99381"}\n'
            '{"ts":"08:41:12.111Z","pod":"bg-pod-a","level":"INFO","event":"idempotency.miss","key":"evt_7741"}\n'
            '{"ts":"08:41:12.112Z","pod":"bg-pod-b","level":"INFO","event":"idempotency.miss","key":"evt_7741"}\n'
            '{"ts":"08:41:12.118Z","pod":"bg-pod-a","level":"INFO","event":"ledger.charge_posted","invoice":"inv_99381","tx_id":"tx_10041"}\n'
            '{"ts":"08:41:12.121Z","pod":"bg-pod-b","level":"ERROR","event":"ledger.duplicate_charge_alert","invoice":"inv_99381","tx_id":"tx_10042"}\n'
            '{"ts":"08:41:12.640Z","pod":"bg-pod-b","level":"WARN","event":"retry_queue.re_enqueued","event_id":"evt_7741","reason":"upstream_504_timeout"}'
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=2,
            now_iso="2026-12-18T09:00:18Z",
            now_epoch=_T0 + 18.0,
            request_id="req_bg_8f02",
            user_message=(
                "Both pod-a and pod-b logged `idempotency.miss` for `evt_7741` 1ms apart, "
                "and pod-b later re-enqueued after a 504 timeout. Read `webhook_handler.py` "
                "to see how incoming webhooks invoke the idempotency store."
            ),
            rag_snippets=(
                "Architecture Note (Webhook Pipeline): `handle_webhook` validates HMAC-SHA256 "
                "signature, checks idempotency status, calls `ledger.post_charge`, and writes "
                "completion status back to Redis/memory store.",
                "SLA Requirement: Webhook acknowledgement must finish under 200ms p95; "
                "duplicate deliveries should return HTTP 200 with cached receipt payload.",
            ),
            tool_usage_counts={"list_files": 1, "inspect_logs": 1},
        ),
        assistant_reply=(
            "The 1ms overlap between `bg-pod-a` and `bg-pod-b` strongly points to a "
            "non-atomic check-then-set race on `evt_7741`. Let me read `billing_gateway/webhook_handler.py` "
            "to inspect the exact call sequence around `IdempotencyStore` and `LedgerService`.\n"
            'Tool call: read_file(path="billing_gateway/webhook_handler.py", start_line=1, end_line=120)'
        ),
        tool_output=(
            "[read_file billing_gateway/webhook_handler.py:1-120]\n"
            "  18: class WebhookHandler:\n"
            "  19:     def __init__(self, store, ledger, retry_queue, rate_limiter):\n"
            "  20:         self.store = store\n"
            "  21:         self.ledger = ledger\n"
            "  22:         self.retry_queue = retry_queue\n"
            "  23:         self.rate_limiter = rate_limiter\n"
            "  25:     def process(self, event_id: str, tenant_id: str, invoice_id: str, amount_cents: int):\n"
            "  26:         if not self.rate_limiter.allow(tenant_id):\n"
            "  27:             self.retry_queue.enqueue(event_id, tenant_id, invoice_id, amount_cents)\n"
            "  28:             return {'status': 'throttled', 'http_code': 429}\n"
            "  29:         existing = self.store.get(event_id)\n"
            "  30:         if existing and existing.state == 'COMPLETED':\n"
            "  31:             return {'status': 'duplicate', 'receipt': existing.receipt, 'http_code': 200}\n"
            "  32:         self.store.put_pending(event_id)\n"
            "  33:         try:\n"
            "  34:             tx_id = self.ledger.post_charge(invoice_id, amount_cents, idempotency_key=event_id)\n"
            "  35:             self.store.mark_completed(event_id, receipt=tx_id)\n"
            "  36:             return {'status': 'settled', 'receipt': tx_id, 'http_code': 200}\n"
            "  37:         except TimeoutError:\n"
            "  38:             self.retry_queue.enqueue(event_id, tenant_id, invoice_id, amount_cents)\n"
            "  39:             raise"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=3,
            now_iso="2026-12-18T09:00:35Z",
            now_epoch=_T0 + 35.0,
            request_id="req_bg_8f03",
            user_message=(
                "Line 29-32 does `store.get(event_id)` then `store.put_pending(event_id)` as two "
                "separate calls, and even ignores `PENDING` state! Let's grep all usages of "
                "`IdempotencyStore` and `put_pending` across the codebase."
            ),
            rag_snippets=(
                "Coding Guideline CG-22: Before changing a shared store interface, audit every "
                "call site in `billing_gateway/` and `tests/` to avoid breaking background workers.",
                "Design Doc Section 4.1: `PENDING` leases must reject concurrent duplicates with "
                "`409 Conflict` or wait-and-return unless the lease timestamp has expired.",
            ),
            tool_usage_counts={"list_files": 1, "inspect_logs": 1, "read_file": 1},
        ),
        assistant_reply=(
            "Confirmed: lines 29-32 perform a classic TOCTOU check-then-set and skip `PENDING` "
            "checks altogether. Let me search all references to `put_pending`, `mark_completed`, "
            "and `IdempotencyStore` across the repo to check every caller.\n"
            'Tool call: grep_code(pattern="put_pending|mark_completed|IdempotencyStore", directory=".")'
        ),
        tool_output=(
            "[grep_code matches]\n"
            "billing_gateway/idempotency.py:14: class IdempotencyStore:\n"
            "billing_gateway/idempotency.py:42:     def put_pending(self, key: str) -> None:\n"
            "billing_gateway/idempotency.py:51:     def mark_completed(self, key: str, receipt: str) -> None:\n"
            "billing_gateway/idempotency.py:60:     def mark_failed(self, key: str, reason: str) -> None:\n"
            "billing_gateway/webhook_handler.py:32:         self.store.put_pending(event_id)\n"
            "billing_gateway/webhook_handler.py:35:         self.store.mark_completed(event_id, receipt=tx_id)\n"
            "billing_gateway/retry_queue.py:84:             existing = self.store.get(job.event_id)\n"
            "tests/test_webhook_idempotency.py:19:         store = IdempotencyStore(lease_ttl_sec=30.0)\n"
            "tests/test_webhook_idempotency.py:37:         store.put_pending('evt_100')\n"
            "tests/test_webhook_idempotency.py:52:         store.mark_completed('evt_100', receipt='tx_1')"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=4,
            now_iso="2026-12-18T09:00:54Z",
            now_epoch=_T0 + 54.0,
            request_id="req_bg_8f04",
            user_message=(
                "Now read `billing_gateway/idempotency.py` completely so we understand the "
                "locking primitives, lease expiration logic, and state transitions."
            ),
            rag_snippets=(
                "Redis Production Note: In production `IdempotencyStore` uses `SET key value NX EX ttl`, "
                "while the local Python mirror uses `threading.Lock` to match exact CAS semantics in tests.",
                "Incident Postmortem Archive PM-2025-11: Never allow an unleased worker to overwrite "
                "a `COMPLETED` record back to `PENDING` during delayed network replays.",
            ),
            tool_usage_counts={"list_files": 1, "inspect_logs": 1, "read_file": 1, "grep_code": 1},
        ),
        assistant_reply=(
            "Let me read `billing_gateway/idempotency.py` from top to bottom to see how records, "
            "mutexes, and lease TTLs are currently implemented.\n"
            'Tool call: read_file(path="billing_gateway/idempotency.py", start_line=1, end_line=100)'
        ),
        tool_output=(
            "[read_file billing_gateway/idempotency.py:1-100]\n"
            "   1: import threading, time\n"
            "   2: from dataclasses import dataclass\n"
            "   3: from typing import Dict, Optional\n"
            "   6: @dataclass\n"
            "   7: class IdempotencyRecord:\n"
            "   8:     key: str\n"
            "   9:     state: str  # 'PENDING' | 'COMPLETED' | 'FAILED'\n"
            "  10:     receipt: Optional[str] = None\n"
            "  11:     updated_at: float = 0.0\n"
            "  12:     owner_token: str = ''\n"
            "  14: class IdempotencyStore:\n"
            "  15:     def __init__(self, lease_ttl_sec: float = 30.0, clock=time.monotonic):\n"
            "  16:         self.lease_ttl_sec = lease_ttl_sec\n"
            "  17:         self._clock = clock\n"
            "  18:         self._lock = threading.Lock()\n"
            "  19:         self._records: Dict[str, IdempotencyRecord] = {}\n"
            "  21:     def get(self, key: str) -> Optional[IdempotencyRecord]:\n"
            "  22:         with self._lock:\n"
            "  23:             return self._records.get(key)\n"
            "  42:     def put_pending(self, key: str) -> None:\n"
            "  43:         with self._lock:\n"
            "  44:             # BUG: unconditionally overwrites existing PENDING or COMPLETED entry!\n"
            "  45:             self._records[key] = IdempotencyRecord(key=key, state='PENDING', updated_at=self._clock())\n"
            "  51:     def mark_completed(self, key: str, receipt: str) -> None:\n"
            "  52:         with self._lock:\n"
            "  53:             self._records[key] = IdempotencyRecord(key=key, state='COMPLETED', receipt=receipt, updated_at=self._clock())\n"
            "  60:     def mark_failed(self, key: str, reason: str) -> None:\n"
            "  61:         with self._lock:\n"
            "  62:             self._records[key] = IdempotencyRecord(key=key, state='FAILED', receipt=reason, updated_at=self._clock())"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=5,
            now_iso="2026-12-18T09:01:13Z",
            now_epoch=_T0 + 73.0,
            request_id="req_bg_8f05",
            user_message=(
                "Before patching `idempotency.py`, check `rate_limiter.py` as well—why did "
                "a sudden retry storm from tenant `t_acme` slip past the burst limit?"
            ),
            rag_snippets=(
                "Capacity Policy CP-09: Per-tenant burst ceiling is 20 req/s with 5 req/s "
                "sustained refill. Throttled calls must not consume negative token debt.",
                "Metrics Snapshot: `webhook_rate_limit_dropped_total` stayed at 0 during the "
                "65 req/s burst from `t_acme` at 08:41:12Z.",
            ),
            tool_usage_counts={"list_files": 1, "inspect_logs": 1, "read_file": 2, "grep_code": 1},
        ),
        assistant_reply=(
            "Good call checking the rate limiter before fixing only the idempotency layer. "
            "Let me read `billing_gateway/rate_limiter.py` to inspect token bucket refill and "
            "burst clamping behavior.\n"
            'Tool call: read_file(path="billing_gateway/rate_limiter.py", start_line=1, end_line=80)'
        ),
        tool_output=(
            "[read_file billing_gateway/rate_limiter.py:1-80]\n"
            "   1: import threading, time\n"
            "   4: class TokenBucketRateLimiter:\n"
            "   5:     def __init__(self, rate_per_sec: float = 5.0, burst: float = 20.0, clock=time.monotonic):\n"
            "   6:         self.rate_per_sec = rate_per_sec\n"
            "   7:         self.burst = burst\n"
            "   8:         self._clock = clock\n"
            "   9:         self._lock = threading.Lock()\n"
            "  10:         self._buckets = {}\n"
            "  12:     def allow(self, tenant_id: str, cost: float = 1.0) -> bool:\n"
            "  13:         now = self._clock()\n"
            "  14:         with self._lock:\n"
            "  15:             tokens, last = self._buckets.get(tenant_id, (self.burst, now))\n"
            "  16:             elapsed = max(0.0, now - last)\n"
            "  17:             tokens = min(self.burst, tokens + elapsed * self.rate_per_sec)\n"
            "  18:             if tokens < cost:\n"
            "  19:                 self._buckets[tenant_id] = (tokens, now)\n"
            "  20:                 return False\n"
            "  21:             self._buckets[tenant_id] = (tokens - cost, now)\n"
            "  22:             return True"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=6,
            now_iso="2026-12-18T09:01:31Z",
            now_epoch=_T0 + 91.0,
            request_id="req_bg_8f06",
            user_message=(
                "Okay, `rate_limiter.py` itself looks sound (the 65 req/s burst was split across "
                "4 pods with in-memory buckets). Now inspect `retry_queue.py` to see why "
                "`evt_7741` got re-enqueued after the 504 timeout."
            ),
            rag_snippets=(
                "Reliability Pattern RP-17: Retry queues must deduplicate pending jobs by "
                "`event_id` and apply full-jitter exponential backoff `uniform(0, min(cap, base * 2^n))`.",
                "Telemetry Note: Synchronized retries without jitter caused secondary spike "
                "waves exactly 2.00s and 4.00s after the initial 504 timeout.",
            ),
            tool_usage_counts={"list_files": 1, "inspect_logs": 1, "read_file": 3, "grep_code": 1},
        ),
        assistant_reply=(
            "Makes sense—4 pods × 20 burst = 80 local burst capacity explains why local buckets "
            "allowed 65 req/s. Let me read `billing_gateway/retry_queue.py` next to examine "
            "job deduplication and backoff calculation.\n"
            'Tool call: read_file(path="billing_gateway/retry_queue.py", start_line=1, end_line=110)'
        ),
        tool_output=(
            "[read_file billing_gateway/retry_queue.py:1-110]\n"
            "  10: class RetryQueue:\n"
            "  11:     def __init__(self, store, base_delay_sec: float = 2.0, max_delay_sec: float = 60.0):\n"
            "  12:         self.store = store\n"
            "  13:         self.base_delay_sec = base_delay_sec\n"
            "  14:         self.max_delay_sec = max_delay_sec\n"
            "  15:         self._jobs = []\n"
            "  17:     def compute_delay(self, attempt: int) -> float:\n"
            "  18:         # Fixed deterministic exponential delay with zero jitter -> thundering herd!\n"
            "  19:         return min(self.max_delay_sec, self.base_delay_sec * (2 ** attempt))\n"
            "  21:     def enqueue(self, event_id: str, tenant_id: str, invoice_id: str, amount_cents: int, attempt: int = 0):\n"
            "  22:         # No deduplication check for already-queued event_id!\n"
            "  23:         delay = self.compute_delay(attempt)\n"
            "  24:         self._jobs.append({\n"
            "  25:             'event_id': event_id, 'tenant_id': tenant_id,\n"
            "  26:             'invoice_id': invoice_id, 'amount_cents': amount_cents,\n"
            "  27:             'attempt': attempt, 'delay_sec': delay,\n"
            "  28:         })\n"
            "  84:     def should_dispatch(self, job) -> bool:\n"
            "  85:         existing = self.store.get(job['event_id'])\n"
            "  86:         return not (existing and existing.state == 'COMPLETED')"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=7,
            now_iso="2026-12-18T09:01:52Z",
            now_epoch=_T0 + 112.0,
            request_id="req_bg_8f07",
            user_message=(
                "Check `git_log` on `billing_gateway/idempotency.py` and `webhook_handler.py` "
                "to see when the atomic acquisition behavior regressed."
            ),
            rag_snippets=(
                "Release Calendar: v2.13.4 rolled out Monday 06:00 UTC; v2.14.0 rolled out "
                "Wednesday 08:15 UTC—26 minutes before INC-4821 fired.",
                "Change Management Policy: Always link the introducing commit SHA in the P1 "
                "postmortem and verify no other files in that commit dropped locking invariants.",
            ),
            tool_usage_counts={"list_files": 1, "inspect_logs": 1, "read_file": 4, "grep_code": 1},
        ),
        assistant_reply=(
            "Let me inspect the recent commit history for `billing_gateway/idempotency.py` and "
            "`billing_gateway/webhook_handler.py` with abbreviated patches.\n"
            'Tool call: git_log(path="billing_gateway/idempotency.py", limit=5, include_patch=True)'
        ),
        tool_output=(
            "[git_log billing_gateway/idempotency.py]\n"
            "commit c91a3f2 (2026-12-18 08:05 UTC) Refactor webhook handler for cleaner logging\n"
            "  - Removed acquire_lease(key, owner_token) CAS helper and replaced with get() + put_pending()\n"
            "  - Dropped lease_ttl_sec expiry check during takeover\n"
            "  - Files touched: billing_gateway/idempotency.py, billing_gateway/webhook_handler.py\n"
            "commit 8b4d0e1 (2026-12-11 14:20 UTC) Add lease_ttl_sec config knob for stale pending records\n"
            "  - Files touched: billing_gateway/config.py, billing_gateway/idempotency.py\n"
            "commit 4e12a9b (2026-11-29 19:44 UTC) Initial double-entry ledger + idempotency skeleton\n"
            "  - Files touched: billing_gateway/ledger.py, billing_gateway/idempotency.py"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=8,
            now_iso="2026-12-18T09:02:10Z",
            now_epoch=_T0 + 130.0,
            request_id="req_bg_8f08",
            user_message=(
                "Commit `c91a3f2` literally deleted `acquire_lease` CAS and lease expiry takeover! "
                "Read `tests/test_webhook_idempotency.py` so we see what existing tests cover and "
                "what concurrency tests we need to add."
            ),
            rag_snippets=(
                "Testing Standard TS-04: Concurrency regressions must use `threading.Barrier` "
                "so two worker threads deterministically enter `process()` simultaneously.",
                "Fixture Tip: Inject a deterministic fake clock into `IdempotencyStore(clock=...)` "
                "to test stale `PENDING` lease takeover without `time.sleep` flakiness.",
            ),
            tool_usage_counts={
                "list_files": 1, "inspect_logs": 1, "read_file": 4, "grep_code": 1, "git_log": 1,
            },
        ),
        assistant_reply=(
            "Commit `c91a3f2` explains the entire regression timeline. Let me read "
            "`tests/test_webhook_idempotency.py` so our patch preserves existing public methods "
            "while restoring atomic `acquire_lease` CAS and adding deterministic concurrency coverage.\n"
            'Tool call: read_file(path="tests/test_webhook_idempotency.py", start_line=1, end_line=100)'
        ),
        tool_output=(
            "[read_file tests/test_webhook_idempotency.py:1-100]\n"
            "   1: import unittest\n"
            "   2: from billing_gateway.idempotency import IdempotencyStore\n"
            "   3: from billing_gateway.webhook_handler import WebhookHandler\n"
            "  15: class TestWebhookIdempotency(unittest.TestCase):\n"
            "  16:     def test_sequential_duplicate_returns_cached_receipt(self):\n"
            "  17:         store = IdempotencyStore(lease_ttl_sec=30.0)\n"
            "  18:         # Only tests sequential delivery; never tests concurrent threads or expired leases!\n"
            "  24:         res1 = handler.process('evt_100', 't_1', 'inv_1', 2500)\n"
            "  25:         res2 = handler.process('evt_100', 't_1', 'inv_1', 2500)\n"
            "  26:         self.assertEqual(res1['status'], 'settled')\n"
            "  27:         self.assertEqual(res2['status'], 'duplicate')\n"
            "  28:         self.assertEqual(ledger.charge_count('inv_1'), 1)\n"
            "  35:     def test_store_put_pending_and_mark_completed(self):\n"
            "  36:         store = IdempotencyStore(lease_ttl_sec=30.0)\n"
            "  37:         store.put_pending('evt_100')\n"
            "  38:         store.mark_completed('evt_100', receipt='tx_1')\n"
            "  39:         self.assertEqual(store.get('evt_100').receipt, 'tx_1')"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=9,
            now_iso="2026-12-18T09:02:32Z",
            now_epoch=_T0 + 152.0,
            request_id="req_bg_8f09",
            user_message=(
                "Go ahead and implement atomic `acquire_lease(key, owner_token)` in "
                "`billing_gateway/idempotency.py`: return `(acquired, existing_record)` under "
                "a single lock acquisition, refusing active `PENDING` and `COMPLETED` records "
                "while allowing takeover of `FAILED` or expired `PENDING` leases."
            ),
            rag_snippets=(
                "Locking Invariant LI-01: `mark_completed(key, receipt, owner_token)` must verify "
                "the caller still owns the lease (or ignore stale writers) to prevent split-brain writes.",
                "Backward Compatibility: Keep `put_pending(key)` as a thin wrapper so legacy unit "
                "tests continue to pass without breaking existing callers.",
            ),
            tool_usage_counts={
                "list_files": 1, "inspect_logs": 1, "read_file": 5, "grep_code": 1, "git_log": 1,
            },
        ),
        assistant_reply=(
            "I will patch `billing_gateway/idempotency.py` to add atomic `acquire_lease(key, owner_token)` "
            "with lease-expiry takeover and owner-checked `mark_completed`, while keeping `put_pending` "
            "compatible for existing tests.\n"
            'Tool call: edit_patch(path="billing_gateway/idempotency.py", ...)'
        ),
        tool_output=(
            "[edit_patch billing_gateway/idempotency.py] OK (1 hunk applied, +34 -5 lines)\n"
            "Added: acquire_lease(key, owner_token) -> Tuple[bool, Optional[IdempotencyRecord]]\n"
            "  - Atomically inspects self._records.get(key) under self._lock\n"
            "  - Returns (False, rec) if rec.state == 'COMPLETED'\n"
            "  - Returns (False, rec) if rec.state == 'PENDING' and (now - rec.updated_at) < self.lease_ttl_sec\n"
            "  - Otherwise writes new PENDING record with owner_token and updated_at=now and returns (True, new_rec)\n"
            "Updated: mark_completed(key, receipt, owner_token=None) validates owner_token when provided."
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=10,
            now_iso="2026-12-18T09:02:51Z",
            now_epoch=_T0 + 171.0,
            request_id="req_bg_8f10",
            user_message=(
                "Now patch `billing_gateway/webhook_handler.py` to use `acquire_lease`, return "
                "HTTP 409 on active `PENDING` collision, mark failed on unexpected errors, and "
                "patch `retry_queue.py` to deduplicate pending event IDs and add full-jitter backoff."
            ),
            rag_snippets=(
                "API Contract AC-03: Active in-flight duplicate webhook returns "
                "`{'status': 'in_progress', 'http_code': 409}`; completed duplicate returns "
                "`{'status': 'duplicate', 'receipt': ..., 'http_code': 200}`.",
                "Backoff Formula: Use injectable `rng` parameter in `RetryQueue` so unit tests "
                "can verify jitter bounds deterministically.",
            ),
            tool_usage_counts={
                "list_files": 1, "inspect_logs": 1, "read_file": 5,
                "grep_code": 1, "git_log": 1, "edit_patch": 1,
            },
        ),
        assistant_reply=(
            "Applying targeted patches to `billing_gateway/webhook_handler.py` and "
            "`billing_gateway/retry_queue.py` to wire atomic lease acquisition, 409 in-progress "
            "handling, retry deduplication, and bounded full-jitter backoff.\n"
            'Tool calls: edit_patch(path="billing_gateway/webhook_handler.py", ...), '
            'edit_patch(path="billing_gateway/retry_queue.py", ...)'
        ),
        tool_output=(
            "[edit_patch billing_gateway/webhook_handler.py] OK (1 hunk applied, +19 -7 lines)\n"
            "  - Generates per-attempt owner_token via uuid4().hex\n"
            "  - Calls acquired, existing = self.store.acquire_lease(event_id, owner_token)\n"
            "  - If not acquired: returns 200 duplicate for COMPLETED or 409 in_progress for active PENDING\n"
            "  - On TimeoutError: leaves lease pending for expiry/reconciliation and enqueues deduplicated retry\n"
            "[edit_patch billing_gateway/retry_queue.py] OK (1 hunk applied, +14 -4 lines)\n"
            "  - Added _queued_ids set for O(1) deduplication by event_id\n"
            "  - Updated compute_delay to return rng.uniform(0.5 * cap_delay, cap_delay)"
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=11,
            now_iso="2026-12-18T09:03:12Z",
            now_epoch=_T0 + 192.0,
            request_id="req_bg_8f11",
            user_message=(
                "Add barrier-synchronized concurrency tests and stale-lease takeover tests in "
                "`tests/test_webhook_idempotency.py`, then execute `run_tests`."
            ),
            rag_snippets=(
                "Boundary Edge Case: Check inclusive vs exclusive expiry condition "
                "`(now - rec.updated_at) >= self.lease_ttl_sec` when the fake clock advances "
                "by exactly `lease_ttl_sec`.",
                "CI Requirement: All test suites must complete under 5 seconds with zero flakiness.",
            ),
            tool_usage_counts={
                "list_files": 1, "inspect_logs": 1, "read_file": 5,
                "grep_code": 1, "git_log": 1, "edit_patch": 3,
            },
        ),
        assistant_reply=(
            "I added two deterministic regression tests (`test_concurrent_duplicate_charges_once` "
            "using `threading.Barrier(2)` and `test_expired_pending_lease_takeover` using a fake clock) "
            "and ran the test suite.\n"
            'Tool calls: edit_patch(path="tests/test_webhook_idempotency.py", ...), '
            'run_tests(target="tests/test_webhook_idempotency.py")'
        ),
        tool_output=(
            "[edit_patch tests/test_webhook_idempotency.py] OK (+38 -0 lines)\n"
            "[run_tests tests/test_webhook_idempotency.py]\n"
            "test_sequential_duplicate_returns_cached_receipt ... ok\n"
            "test_store_put_pending_and_mark_completed ... ok\n"
            "test_concurrent_duplicate_charges_once ... ok\n"
            "test_expired_pending_lease_takeover ... FAIL\n"
            "AssertionError: Expected takeover at elapsed == lease_ttl_sec (30.0s), got 409 in_progress\n"
            "Note: `now - rec.updated_at <= self.lease_ttl_sec` treated exact boundary 30.0s as still active."
        ),
    ),
    ScriptedTurn(
        turn_input=TurnInput(
            turn_number=12,
            now_iso="2026-12-18T09:03:34Z",
            now_epoch=_T0 + 214.0,
            request_id="req_bg_8f12",
            user_message=(
                "Nice catch on the off-by-one boundary (`<=` vs `<`). Fix that boundary in "
                "`idempotency.py`, run the full test suite, `lint_check`, and `git_diff`, "
                "then provide the final incident closure report."
            ),
            rag_snippets=(
                "Rollout Checklist RC-08: Canary 5% of webhook traffic for 15 minutes; alert "
                "if `idempotency_conflict_409_total` exceeds 2% or `ledger_duplicate_charge_alert` > 0.",
                "Postmortem Template: Include root cause commit, modified files, test output, "
                "and follow-up action item to migrate local token buckets to shared Redis counters.",
            ),
            tool_usage_counts={
                "list_files": 1, "inspect_logs": 1, "read_file": 5,
                "grep_code": 1, "git_log": 1, "edit_patch": 4, "run_tests": 1,
            },
        ),
        assistant_reply=(
            "Fixed the lease boundary comparison to `< self.lease_ttl_sec`, verified all 18 "
            "tests and strict lint checks pass, and reviewed the final diff. Ready to deploy "
            "via 5% canary rollout.\n"
            'Tool calls: edit_patch(path="billing_gateway/idempotency.py", ...), '
            'run_tests(target="tests"), lint_check(), git_diff()'
        ),
        tool_output=(
            "[edit_patch billing_gateway/idempotency.py] OK (1 line fixed)\n"
            "[run_tests tests] Ran 18 tests in 0.142s — OK (0 failures, 0 errors)\n"
            "[lint_check] 0 errors, 0 warnings across 4 modified files\n"
            "[git_diff] 4 files changed, 105 insertions(+), 16 deletions(-)"
        ),
    ),
)


@dataclass(frozen=True)
class SessionReport:
    """Aggregated telemetry across the full 12-turn Coding Agent replay."""

    turns: Tuple[TurnMetrics, ...]
    total_input_tokens: int
    total_cached_tokens: int
    total_uncached_tokens: int
    overall_cache_hit_rate: float
    total_cost_usd: float
    uncached_baseline_cost_usd: float
    cost_savings_pct: float
    cost_ratio_vs_uncached: float
    avg_ttft_ms: float
    max_ttft_ms: float
    turn12_ttft_ms: float
    uncached_turn12_ttft_ms: float


def build_session_prompts(
    builder: Optional[PromptBuilder] = None,
    tools: Optional[Sequence[ToolSpec]] = None,
) -> List[Tuple[TurnInput, List[Message], BuiltPrompt]]:
    """Build all 12 prompts in sequence, returning `(turn_input, history_snapshot, built_prompt)`."""
    active_builder = builder or PromptBuilder(BASE_SYSTEM_PROMPT)
    active_tools = tuple(tools) if tools is not None else CODING_TOOLS
    history: List[Message] = []
    out: List[Tuple[TurnInput, List[Message], BuiltPrompt]] = []

    for scripted in SESSION_TURNS:
        history_snapshot = list(history)
        built = active_builder.build_prompt(
            tools=active_tools,
            history=history_snapshot,
            turn=scripted.turn_input,
        )
        out.append((scripted.turn_input, history_snapshot, built))

        # Commit this completed turn strictly in append-only order for subsequent turns.
        history.append(Message(role="user", content=scripted.turn_input.user_message))
        history.append(Message(role="assistant", content=scripted.assistant_reply))
        history.append(Message(role="tool", content=scripted.tool_output))

    return out


def replay_session(
    builder: Optional[PromptBuilder] = None,
    pricing: Optional[ServingPricing] = None,
    tools: Optional[Sequence[ToolSpec]] = None,
) -> SessionReport:
    """Replay all 12 turns through `PrefixKVCacheEngine` and return aggregated metrics."""
    engine = PrefixKVCacheEngine(pricing or ServingPricing())
    built_turns = build_session_prompts(builder=builder, tools=tools)

    turn_metrics: List[TurnMetrics] = []
    for turn_input, _history, built in built_turns:
        metrics = engine.serve(
            prompt=built,
            turn_number=turn_input.turn_number,
            now_epoch=turn_input.now_epoch,
        )
        turn_metrics.append(metrics)

    total_in = sum(m.total_input_tokens for m in turn_metrics)
    total_cached = sum(m.cached_tokens for m in turn_metrics)
    total_uncached = sum(m.uncached_tokens for m in turn_metrics)
    hit_rate = (total_cached / total_in) if total_in > 0 else 0.0
    total_cost = sum(m.input_cost_usd for m in turn_metrics)
    uncached_cost = sum(m.uncached_cost_usd for m in turn_metrics)
    savings_pct = (1.0 - total_cost / uncached_cost) if uncached_cost > 0 else 0.0
    cost_ratio = (total_cost / uncached_cost) if uncached_cost > 0 else 1.0
    avg_ttft = sum(m.ttft_ms for m in turn_metrics) / len(turn_metrics)
    max_ttft = max(m.ttft_ms for m in turn_metrics)
    turn12_ttft = turn_metrics[-1].ttft_ms
    uncached_turn12_ttft = turn_metrics[-1].uncached_ttft_ms

    return SessionReport(
        turns=tuple(turn_metrics),
        total_input_tokens=total_in,
        total_cached_tokens=total_cached,
        total_uncached_tokens=total_uncached,
        overall_cache_hit_rate=hit_rate,
        total_cost_usd=round(total_cost, 6),
        uncached_baseline_cost_usd=round(uncached_cost, 6),
        cost_savings_pct=savings_pct,
        cost_ratio_vs_uncached=cost_ratio,
        avg_ttft_ms=round(avg_ttft, 2),
        max_ttft_ms=round(max_ttft, 2),
        turn12_ttft_ms=round(turn12_ttft, 2),
        uncached_turn12_ttft_ms=round(uncached_turn12_ttft, 2),
    )
