"""模拟代码库与生产日志工作区（已提供，无需修改）。

包含一个简化的微服务仓库 `checkout-service`，内含大量真实风格的日志噪声、
干扰文件和关键故障线索，用来对比：
- 单 Agent 模式：所有 grep / read_doc 原始输出堆积在主 Agent 上下文中
- 主从 Subagent 模式：只读子 Agent 在隔离窗口吸收噪声，仅回传结构化摘要给主 Agent

提供的工具权限划分：
- 只读工具（read_only=True）：list_files, grep_files, read_doc
- 写入工具（read_only=False）：write_patch, delete_file
"""
from __future__ import annotations

import copy
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from subagent_handoff import ToolSpec


def _build_checkout_log() -> str:
    lines: List[str] = []
    for idx in range(1, 16):
        lines.append(
            f"2026-12-17T08:{idx:02d}:01Z INFO  [health] NOISE_HEALTHCHECK_HEARTBEAT "
            f"pod=checkout-api-7f9b{idx:02d} status=200 cpu=14.{idx}% mem=412MiB "
            f"active_conns={20 + idx} queue_depth=0 region=us-east-1"
        )
        lines.append(
            f"2026-12-17T08:{idx:02d}:29Z DEBUG [metrics] NOISE_METRICS_FLUSH "
            f"series=http_requests_total,cart_latency_ms batch_size=128 flushed_ms={4 + idx % 5}"
        )
    lines.extend([
        "2026-12-17T08:16:04Z WARN  [checkout] order_id=ORD-9042 attempt=1 "
        "idempotency_key=idem_9042 upstream=stripe-gw timeout_ms=5200 action=schedule_retry backoff_s=8",
        "2026-12-17T08:16:09Z INFO  [redis-idem] key=idem_9042 ttl_expired_after_s=5 evicted=true",
        "2026-12-17T08:16:12Z ERROR [billing] DUPLICATE_CHARGE order_id=ORD-9042 attempt=2 "
        "idempotency_key=idem_9042 cache_miss=true charged_twice_cents=19900 "
        "hint='idempotency TTL (5s) expired before retry backoff (8s)'",
    ])
    for idx in range(17, 29):
        lines.append(
            f"2026-12-17T08:{idx:02d}:11Z INFO  [health] NOISE_HEALTHCHECK_HEARTBEAT "
            f"pod=checkout-api-7f9b{idx:02d} status=200 cpu=12.{idx % 9}% mem=418MiB "
            f"active_conns={18 + idx % 7} queue_depth=0 region=us-east-1"
        )
    return "\n".join(lines)


def _build_gateway_log() -> str:
    lines: List[str] = []
    for idx in range(1, 15):
        lines.append(
            f"2026-12-17T08:{idx:02d}:05Z 200 GET /internal/readyz latency=1ms "
            f"NOISE_GATEWAY_PROBE ua=kube-probe/1.30 req_id=probe-{idx:04d}"
        )
    lines.extend([
        "2026-12-17T08:16:04Z 504 POST /v2/checkout/confirm latency=5204ms "
        "order_id=ORD-9042 upstream_timeout=true client_retry_expected=true",
        "2026-12-17T08:16:12Z 200 POST /v2/checkout/confirm latency=241ms "
        "order_id=ORD-9042 duplicate_upstream_charge_detected=true",
    ])
    for idx in range(17, 27):
        lines.append(
            f"2026-12-17T08:{idx:02d}:44Z 200 GET /internal/metrics latency=3ms "
            f"NOISE_GATEWAY_PROBE ua=prometheus/2.54 req_id=prom-{idx:04d}"
        )
    return "\n".join(lines)


def _build_payment_gateway() -> str:
    return "\n".join([
        '"""Payment gateway adapter for checkout-service."""',
        "from typing import Dict, Optional",
        "",
        "GATEWAY_PROVIDER = 'stripe-v2'",
        "DEFAULT_CURRENCY = 'USD'",
        "CONNECT_TIMEOUT_SECONDS = 3",
        "READ_TIMEOUT_SECONDS = 5",
        "",
        "# Idempotency store configuration (Redis)",
        "# WARNING: keep synchronized with config/checkout.yaml and retry_policy.py",
        "IDEMPOTENCY_TTL_SECONDS = 5",
        "IDEMPOTENCY_KEY_PREFIX = 'idem_'",
        "",
        "",
        "def build_idempotency_key(order_id: str) -> str:",
        "    return f'{IDEMPOTENCY_KEY_PREFIX}{order_id}'",
        "",
        "",
        "def charge_order(order_id: str, amount_cents: int, cache: Dict[str, int]) -> Dict[str, object]:",
        "    key = build_idempotency_key(order_id)",
        "    if key in cache:",
        "        return {'status': 'deduplicated', 'order_id': order_id, 'amount_cents': amount_cents}",
        "    cache[key] = IDEMPOTENCY_TTL_SECONDS",
        "    return {'status': 'charged', 'order_id': order_id, 'amount_cents': amount_cents}",
        "",
        "",
        "def format_gateway_audit_row(order_id: str, status: str, trace_id: Optional[str] = None) -> str:",
        "    return f'provider={GATEWAY_PROVIDER} order={order_id} status={status} trace={trace_id or \"none\"}'",
    ])


def _build_retry_policy() -> str:
    return "\n".join([
        '"""Retry and backoff policy for checkout upstream calls."""',
        "",
        "# Total worst-case retry window = MAX_RETRIES * RETRY_BACKOFF_SECONDS = 24s",
        "ENABLE_IDEMPOTENCY_CHECK = True",
        "MAX_RETRIES = 3",
        "RETRY_BACKOFF_SECONDS = 8",
        "RETRYABLE_HTTP_CODES = (408, 429, 502, 503, 504)",
        "",
        "",
        "def compute_retry_delay(attempt: int) -> int:",
        "    if attempt <= 0:",
        "        return 0",
        "    return RETRY_BACKOFF_SECONDS * min(attempt, MAX_RETRIES)",
        "",
        "",
        "def should_retry(status_code: int, attempt: int) -> bool:",
        "    return status_code in RETRYABLE_HTTP_CODES and attempt < MAX_RETRIES",
    ])


def _build_invoice_formatter() -> str:
    # 干扰文件：包含 charge / retry / idempotency 词条但与故障无关
    lines = [
        '"""PDF / HTML invoice formatter (DISTRACTOR_INVOICE_COMMENT: no billing logic)."""',
        "# Note: This file only renders customer-facing invoice receipts.",
        "# Historically mentions charge, retry, and idempotency in display labels.",
        "INVOICE_TEMPLATE_VERSION = 'v4.2'",
        "FOOTER_TEXT = 'Thank you for your order. Duplicate charge disputes: billing@example.test'",
        "",
        "LABEL_MAP = {",
        "    'charge_line': 'Card Charge Amount',",
        "    'retry_notice': 'Payment retry succeeded after temporary timeout',",
        "    'idempotency_ref': 'Receipt Reference ID',",
        "}",
        "",
    ]
    for idx in range(1, 22):
        lines.append(
            f"# DISTRACTOR_INVOICE_COMMENT row_{idx:02d}: formatting padding for localized tax table col={idx}"
        )
    lines.extend([
        "def render_invoice_text(order_id: str, amount_cents: int) -> str:",
        "    return f\"{LABEL_MAP['charge_line']}: {amount_cents / 100:.2f} USD (order={order_id})\"",
    ])
    return "\n".join(lines)


def _build_promo_engine() -> str:
    return "\n".join([
        '"""Promotional discount evaluation and caching."""',
        "",
        "PROMO_CACHE_TTL_SECONDS = 3600",
        "FLASH_SALE_CACHE_BYPASS = False  # BUG: stale flash-sale prices served for up to 1h",
        "DEFAULT_MAX_DISCOUNT_PCT = 40",
        "",
        "",
        "def should_use_cached_price(promo_tier: str) -> bool:",
        "    if promo_tier == 'flash_sale' and FLASH_SALE_CACHE_BYPASS:",
        "        return False",
        "    return True",
        "",
        "",
        "def compute_discounted_cents(amount_cents: int, pct: int) -> int:",
        "    clamped = max(0, min(pct, DEFAULT_MAX_DISCOUNT_PCT))",
        "    return amount_cents * (100 - clamped) // 100",
    ])


def _build_runbook() -> str:
    return "\n".join([
        "# Checkout Service Operations Runbook",
        "",
        "## 1. Service Ownership",
        "- Team: Payments Platform",
        "- On-call Slack: #payments-oncall",
        "- Dashboards: grafana/checkout-overview, grafana/redis-idem",
        "",
        "## 2. Idempotency & Retry Invariant",
        "- Redis idempotency TTL MUST be strictly greater than MAX_RETRIES * RETRY_BACKOFF_SECONDS.",
        "- Hard minimum production TTL: 60 seconds.",
        "- Recommended production TTL: 300 seconds (5 minutes) to absorb gateway retries and client refreshes.",
        "- Never set IDEMPOTENCY_TTL_SECONDS below 60s in src/billing/payment_gateway.py or config/checkout.yaml.",
        "",
        "## 3. Incident Triage Checklist",
        "1. Inspect logs/checkout_*.log for DUPLICATE_CHARGE events.",
        "2. Cross-check IDEMPOTENCY_TTL_SECONDS against RETRY_BACKOFF_SECONDS.",
        "3. Patch payment_gateway.py and verify unit tests before rollout.",
        "4. NOISE_RUNBOOK_APPENDIX: legacy migration notes for 2023 EU VAT rounding rules (archived).",
        "5. NOISE_RUNBOOK_APPENDIX: deprecated SOAP gateway endpoints removed in 2024.",
    ])


def _build_config_yaml() -> str:
    lines = [
        "service: checkout-service",
        "env: production",
        "billing:",
        "  gateway: stripe-v2",
        "  idempotency_ttl_seconds: 5",
        "  retry_backoff_seconds: 8",
        "  max_retries: 3",
        "feature_flags:",
    ]
    for idx in range(1, 20):
        lines.append(f"  NOISE_FLAG_EXPERIMENT_{idx:02d}: false")
    return "\n".join(lines)


def build_default_files() -> Dict[str, str]:
    """构造默认的 checkout-service 模拟仓库文件字典。"""
    return {
        "logs/checkout_2026_12_17.log": _build_checkout_log(),
        "logs/gateway_access.log": _build_gateway_log(),
        "src/billing/payment_gateway.py": _build_payment_gateway(),
        "src/billing/retry_policy.py": _build_retry_policy(),
        "src/billing/invoice_formatter.py": _build_invoice_formatter(),
        "src/pricing/promo_engine.py": _build_promo_engine(),
        "docs/runbook_checkout.md": _build_runbook(),
        "config/checkout.yaml": _build_config_yaml(),
    }


class FakeWorkspace:
    """线程安全的模拟代码仓库，提供只读探索工具与写操作工具。"""

    def __init__(self, files: Optional[Dict[str, str]] = None) -> None:
        self.files: Dict[str, str] = copy.deepcopy(files) if files is not None else build_default_files()
        self.applied_patches: List[Dict[str, str]] = []
        self.deleted_files: List[str] = []
        self.tool_call_log: List[Tuple[str, Dict[str, Any]]] = []
        self._lock = threading.Lock()

    def _record(self, name: str, args: Dict[str, Any]) -> None:
        with self._lock:
            self.tool_call_log.append((name, copy.deepcopy(args)))

    # ------------------------------------------------------------------
    # 只读工具（允许暴露给探索子 Agent）
    # ------------------------------------------------------------------
    def list_files(self, prefix: str = "") -> str:
        """列出工作区中以 prefix 开头的全部文件路径。"""
        self._record("list_files", {"prefix": prefix})
        with self._lock:
            paths = sorted(p for p in self.files if p.startswith(prefix))
        return "\n".join(paths) if paths else "(no matching files)"

    def grep_files(self, pattern: str, scope: str = "") -> str:
        """在 scope 前缀范围内的文件中按正则/关键词（忽略大小写）搜索匹配行。"""
        self._record("grep_files", {"pattern": pattern, "scope": scope})
        regex = re.compile(pattern, re.IGNORECASE)
        hits: List[str] = []
        with self._lock:
            snapshot = sorted(self.files.items())
        for path, content in snapshot:
            if scope and not path.startswith(scope):
                continue
            for line_no, line in enumerate(content.splitlines(), 1):
                if regex.search(line):
                    hits.append(f"{path}:{line_no}: {line}")
        return "\n".join(hits) if hits else f"(no matches for {pattern!r} in scope={scope!r})"

    def read_doc(self, path: str, start_line: int = 1, end_line: Optional[int] = None) -> str:
        """按行号读取指定文件内容。文件不存在时抛出 FileNotFoundError。"""
        self._record("read_doc", {"path": path, "start_line": start_line, "end_line": end_line})
        with self._lock:
            if path not in self.files:
                raise FileNotFoundError(f"file not found: {path}")
            lines = self.files[path].splitlines()
        start = max(1, int(start_line))
        stop = len(lines) if end_line is None else min(len(lines), int(end_line))
        numbered = [f"{i}: {lines[i - 1]}" for i in range(start, stop + 1)]
        return "\n".join(numbered)

    # ------------------------------------------------------------------
    # 写入工具（仅允许主 Agent 使用，子 Agent 严禁获得或执行）
    # ------------------------------------------------------------------
    def write_patch(self, path: str, old_text: str, new_text: str) -> str:
        """对指定文件做精确替换补丁。"""
        self._record("write_patch", {"path": path, "old_text": old_text, "new_text": new_text})
        with self._lock:
            if path not in self.files:
                raise FileNotFoundError(f"file not found: {path}")
            content = self.files[path]
            if old_text not in content:
                raise ValueError(f"old_text not found in {path}: {old_text!r}")
            self.files[path] = content.replace(old_text, new_text, 1)
            self.applied_patches.append({"path": path, "old_text": old_text, "new_text": new_text})
        return f"PATCH_APPLIED: {path}"

    def delete_file(self, path: str) -> str:
        """删除工作区中的文件（高危写工具）。"""
        self._record("delete_file", {"path": path})
        with self._lock:
            if path not in self.files:
                raise FileNotFoundError(f"file not found: {path}")
            del self.files[path]
            self.deleted_files.append(path)
        return f"DELETED: {path}"

    # ------------------------------------------------------------------
    # 工具注册表构造器
    # ------------------------------------------------------------------
    def all_tools(self) -> Dict[str, ToolSpec]:
        """返回工作区的全部工具（包含只读与写入工具，带明确的 read_only 权限标记）。"""
        return {
            "list_files": ToolSpec(
                name="list_files",
                func=self.list_files,
                read_only=True,
                description="列出匹配前缀的文件路径",
            ),
            "grep_files": ToolSpec(
                name="grep_files",
                func=self.grep_files,
                read_only=True,
                description="在指定目录前缀下按关键词/正则搜索文件内容",
            ),
            "read_doc": ToolSpec(
                name="read_doc",
                func=self.read_doc,
                read_only=True,
                description="按行号读取文件内容",
            ),
            "write_patch": ToolSpec(
                name="write_patch",
                func=self.write_patch,
                read_only=False,
                description="对代码文件应用精确文本替换补丁（写操作）",
            ),
            "delete_file": ToolSpec(
                name="delete_file",
                func=self.delete_file,
                read_only=False,
                description="删除工作区文件（高危写操作）",
            ),
        }
