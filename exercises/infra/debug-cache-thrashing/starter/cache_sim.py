"""Deterministic Prefix-KV Prompt Cache & Serving Simulator.

Models how production LLM serving engines (vLLM Automatic Prefix Caching,
OpenAI Prompt Caching, Anthropic Prompt Caching) reuse prefill KV states:

1. Exact token-prefix matching from index 0:
   A request reuses cached KV blocks ONLY for the longest contiguous token
   prefix that matches a non-expired cached prompt starting at token 0.
   Even a single changed token at index 0 invalidates the ENTIRE prefix.
2. Block-aligned KV reuse:
   Cached KV states are reused in fixed-size page blocks (default 16 tokens),
   subject to a minimum cacheable prefix length and a TTL window.
3. Pricing & latency impact:
   - Cached input tokens get a 10x input price discount ($0.30 vs $3.00 / 1M).
   - Cached prefill runs 8x faster than uncached prefill (0.02 vs 0.16 ms/tok).
4. Prefix-diff diagnostics:
   Reports the exact token index, prompt section (`SYSTEM`, `TOOLS`, or
   `MESSAGES[i]`), and diff snippet where the current turn first diverged
   from the closest cached prompt.

Do NOT modify this file during the exercise. Fix `prompt_builder.py` instead.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

_TOKEN_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*|\d+|[\u4e00-\u9fff]|[^\sA-Za-z0-9_\u4e00-\u9fff]"
)


def tokenize(text: str) -> List[str]:
    """Deterministically split text into BPE-like lexical tokens."""
    return _TOKEN_RE.findall(text)


@dataclass(frozen=True)
class ServingPricing:
    """Cost and latency parameters for the simulated LLM serving engine."""

    input_price_per_mtok: float = 3.00
    cache_read_price_per_mtok: float = 0.30
    base_overhead_ms: float = 80.0
    uncached_prefill_ms_per_tok: float = 0.16
    cached_prefill_ms_per_tok: float = 0.02
    block_size: int = 16
    min_cache_tokens: int = 64
    ttl_seconds: float = 300.0


@dataclass(frozen=True)
class BuiltPrompt:
    """Structured prompt payload emitted by PromptBuilder."""

    system_prompt: str
    tools_block: str
    messages: List[Dict[str, str]]

    def rendered_text(self) -> str:
        """Flatten all sections into a single readable string for inspection."""
        msg_lines = [f"[{m['role']}] {m['content']}" for m in self.messages]
        return (
            f"=== SYSTEM ===\n{self.system_prompt}\n\n"
            f"=== TOOLS ===\n{self.tools_block}\n\n"
            f"=== MESSAGES ===\n" + "\n".join(msg_lines)
        )


@dataclass(frozen=True)
class SectionSpan:
    """Token range [start, end) occupied by a logical section of the prompt."""

    name: str
    start: int
    end: int


@dataclass(frozen=True)
class TurnMetrics:
    """Serving telemetry recorded for a single LLM inference turn."""

    turn_number: int
    total_input_tokens: int
    cached_tokens: int
    uncached_tokens: int
    cache_hit_rate: float
    ttft_ms: float
    uncached_ttft_ms: float
    input_cost_usd: float
    uncached_cost_usd: float
    first_diff_token: Optional[int]
    diff_section: Optional[str]
    diff_detail: str


@dataclass
class _CacheEntry:
    tokens: Tuple[str, ...]
    last_used_epoch: float
    turn_number: int


def render_prompt_tokens(prompt: BuiltPrompt) -> Tuple[List[str], List[SectionSpan]]:
    """Serialize a BuiltPrompt into the engine's canonical wire token stream.

    Wire layout (from token index 0):
        1. SYSTEM   : <|system|> ...system_prompt... <|end|>
        2. TOOLS    : <|tools|>  ...tools_block...   <|end|>
        3. MESSAGES : <|msg|> <role> : ...content... <|end|>  (for each message)

    Because prefix KV caching matches strictly from index 0, any mutation in
    SYSTEM invalidates TOOLS and MESSAGES; any mutation in TOOLS invalidates
    MESSAGES; any mutation in MESSAGES[k] invalidates MESSAGES[k..end].
    """
    tokens: List[str] = []
    spans: List[SectionSpan] = []

    sys_start = len(tokens)
    tokens.append("<|system|>")
    tokens.extend(tokenize(prompt.system_prompt))
    tokens.append("<|end|>")
    spans.append(SectionSpan("SYSTEM", sys_start, len(tokens)))

    tools_start = len(tokens)
    tokens.append("<|tools|>")
    tokens.extend(tokenize(prompt.tools_block))
    tokens.append("<|end|>")
    spans.append(SectionSpan("TOOLS", tools_start, len(tokens)))

    for idx, msg in enumerate(prompt.messages):
        msg_start = len(tokens)
        role = str(msg.get("role", ""))
        content = str(msg.get("content", ""))
        tokens.extend(["<|msg|>", role, ":"])
        tokens.extend(tokenize(content))
        tokens.append("<|end|>")
        spans.append(SectionSpan(f"MESSAGES[{idx}]", msg_start, len(tokens)))

    return tokens, spans


def longest_common_prefix_len(a: Sequence[str], b: Sequence[str]) -> int:
    """Return length of the longest exact matching token prefix starting at 0."""
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def _locate_section(spans: Sequence[SectionSpan], token_idx: int) -> str:
    for span in spans:
        if span.start <= token_idx < span.end:
            return span.name
    return spans[-1].name if spans else "UNKNOWN"


def _format_snippet(tokens: Sequence[str], center: int, window: int = 8) -> str:
    lo = max(0, center - 2)
    hi = min(len(tokens), center + window)
    return " ".join(tokens[lo:hi])


class PrefixKVCacheEngine:
    """Simulates an Automatic Prefix Caching (APC) KV cache serving engine."""

    def __init__(self, pricing: Optional[ServingPricing] = None) -> None:
        self.pricing = pricing or ServingPricing()
        self._entries: List[_CacheEntry] = []

    def clear(self) -> None:
        """Evict all cached KV prefixes."""
        self._entries.clear()

    @property
    def active_entries(self) -> int:
        return len(self._entries)

    def _evict_expired(self, now_epoch: float) -> None:
        ttl = self.pricing.ttl_seconds
        self._entries = [
            entry
            for entry in self._entries
            if (now_epoch - entry.last_used_epoch) <= ttl
        ]

    def serve(
        self,
        prompt: BuiltPrompt,
        turn_number: int,
        now_epoch: float,
    ) -> TurnMetrics:
        """Process one prompt request against the prefix KV cache and return telemetry."""
        self._evict_expired(now_epoch)
        curr_tokens, spans = render_prompt_tokens(prompt)
        total_tokens = len(curr_tokens)

        best_entry: Optional[_CacheEntry] = None
        best_lcp = 0
        for entry in self._entries:
            lcp = longest_common_prefix_len(entry.tokens, curr_tokens)
            if lcp > best_lcp or (best_entry is None and lcp == best_lcp):
                best_lcp = lcp
                best_entry = entry

        p = self.pricing
        aligned_lcp = (best_lcp // p.block_size) * p.block_size
        # At least 1 token must still go through prefill to produce the first logit.
        max_reusable = max(0, total_tokens - 1)
        if aligned_lcp >= p.min_cache_tokens:
            cached_tokens = min(aligned_lcp, max_reusable)
        else:
            cached_tokens = 0
        uncached_tokens = total_tokens - cached_tokens
        hit_rate = (cached_tokens / total_tokens) if total_tokens > 0 else 0.0

        ttft_ms = (
            p.base_overhead_ms
            + uncached_tokens * p.uncached_prefill_ms_per_tok
            + cached_tokens * p.cached_prefill_ms_per_tok
        )
        uncached_ttft_ms = (
            p.base_overhead_ms + total_tokens * p.uncached_prefill_ms_per_tok
        )
        input_cost_usd = (
            uncached_tokens * p.input_price_per_mtok / 1_000_000.0
            + cached_tokens * p.cache_read_price_per_mtok / 1_000_000.0
        )
        uncached_cost_usd = total_tokens * p.input_price_per_mtok / 1_000_000.0

        if best_entry is None:
            first_diff: Optional[int] = None
            diff_section: Optional[str] = "COLD_CACHE"
            diff_detail = "cold cache (first request in session)"
        elif best_lcp >= total_tokens:
            first_diff = None
            diff_section = "EXACT_MATCH"
            diff_detail = f"exact match with turn {best_entry.turn_number}"
        else:
            first_diff = best_lcp
            diff_section = _locate_section(spans, best_lcp)
            prev_snip = _format_snippet(best_entry.tokens, best_lcp)
            curr_snip = _format_snippet(curr_tokens, best_lcp)
            diff_detail = (
                f"diverged from turn {best_entry.turn_number} at token {best_lcp} "
                f"({diff_section}): prev='{prev_snip}' vs curr='{curr_snip}'"
            )

        if best_entry is not None and cached_tokens > 0:
            best_entry.last_used_epoch = now_epoch

        if total_tokens >= p.min_cache_tokens:
            self._entries.append(
                _CacheEntry(
                    tokens=tuple(curr_tokens),
                    last_used_epoch=now_epoch,
                    turn_number=turn_number,
                )
            )

        return TurnMetrics(
            turn_number=turn_number,
            total_input_tokens=total_tokens,
            cached_tokens=cached_tokens,
            uncached_tokens=uncached_tokens,
            cache_hit_rate=hit_rate,
            ttft_ms=round(ttft_ms, 2),
            uncached_ttft_ms=round(uncached_ttft_ms, 2),
            input_cost_usd=round(input_cost_usd, 6),
            uncached_cost_usd=round(uncached_cost_usd, 6),
            first_diff_token=first_diff,
            diff_section=diff_section,
            diff_detail=diff_detail,
        )
