"""Acceptance & diagnostic test suite for ex.infra.debug-cache-thrashing.

Run from your working directory:
    python3 -m unittest discover -s tests -t .

Structure:
- TestBaselineSemanticCompleteness (5 tests):
    PASS on both `starter/` and `solution/`. Verifies that all required
    semantic content (system prompt rules, all 10 tool schemas, timestamps,
    request IDs, RAG snippets, and full conversation history) is preserved
    and that `PrefixKVCacheEngine` behaves accurately.
- TestBug1StaticSystemPrompt (2 tests):
    Verifies volatile telemetry is removed from the system prompt header and
    moved to the tail of `messages`.
- TestBug2CanonicalToolSerialization (2 tests):
    Verifies canonical tool ordering, JSON key-order invariance, and removal
    of volatile runtime counters from tool descriptions.
- TestBug3AppendOnlyHistoryAndTailContext (2 tests):
    Verifies conversation history is strictly append-only (no in-place
    re-numbering) and dynamic RAG snippets are appended after history.
- TestEndToEndPromptCacheSLO (5 tests):
    Verifies >= 80% prefix cache hit rate, >= 60% input cost reduction,
    elimination of linear TTFT blowup, and anti-cheating invariants.
"""
from __future__ import annotations

import re
import unittest
from typing import Any, Dict, List

from cache_sim import BuiltPrompt, PrefixKVCacheEngine, ServingPricing
from prompt_builder import Message, PromptBuilder, ToolSpec, TurnInput
from session_replay import (
    BASE_SYSTEM_PROMPT,
    CODING_TOOLS,
    SESSION_TURNS,
    build_session_prompts,
    replay_session,
)


def _reverse_dict_keys(obj: Any) -> Any:
    """Recursively rebuild dicts with keys inserted in reverse order."""
    if isinstance(obj, dict):
        return {k: _reverse_dict_keys(obj[k]) for k in reversed(list(obj.keys()))}
    if isinstance(obj, list):
        return [_reverse_dict_keys(item) for item in obj]
    return obj


class TestBaselineSemanticCompleteness(unittest.TestCase):
    """Baseline tests: must pass on BOTH starter and solution (no deleting content!)."""

    def test_system_rules_preserved_on_every_turn(self) -> None:
        built_turns = build_session_prompts()
        self.assertEqual(len(built_turns), 12)
        for turn_input, _history, built in built_turns:
            self.assertIn(
                BASE_SYSTEM_PROMPT,
                built.system_prompt,
                f"Turn {turn_input.turn_number}: base system prompt rules must be preserved verbatim",
            )

    def test_all_tool_schemas_preserved_on_every_turn(self) -> None:
        built_turns = build_session_prompts()
        for turn_input, _history, built in built_turns:
            for tool in CODING_TOOLS:
                self.assertIn(
                    tool.name,
                    built.tools_block,
                    f"Turn {turn_input.turn_number}: missing tool {tool.name!r}",
                )
                self.assertIn(
                    tool.description,
                    built.tools_block,
                    f"Turn {turn_input.turn_number}: missing base description for {tool.name!r}",
                )
                for prop_name in tool.parameters.get("properties", {}):
                    self.assertIn(
                        prop_name,
                        built.tools_block,
                        f"Turn {turn_input.turn_number}: missing parameter {prop_name!r} of {tool.name!r}",
                    )

    def test_turn_metadata_user_message_and_rag_preserved(self) -> None:
        built_turns = build_session_prompts()
        for turn_input, _history, built in built_turns:
            full_text = built.rendered_text()
            self.assertIn(
                turn_input.now_iso,
                full_text,
                f"Turn {turn_input.turn_number}: timestamp {turn_input.now_iso!r} must not be deleted",
            )
            self.assertIn(
                turn_input.request_id,
                full_text,
                f"Turn {turn_input.turn_number}: request_id {turn_input.request_id!r} must not be deleted",
            )
            self.assertIn(
                turn_input.user_message,
                full_text,
                f"Turn {turn_input.turn_number}: current user_message must be present",
            )
            for snippet in turn_input.rag_snippets:
                self.assertIn(
                    snippet,
                    full_text,
                    f"Turn {turn_input.turn_number}: RAG snippet must not be dropped",
                )

    def test_full_conversation_history_preserved_in_order(self) -> None:
        built_turns = build_session_prompts()
        for turn_input, history, built in built_turns:
            cursor = 0
            for hist_msg in history:
                found_idx = None
                for i in range(cursor, len(built.messages)):
                    cand = built.messages[i]
                    if cand.get("role") == hist_msg.role and hist_msg.content in cand.get("content", ""):
                        found_idx = i
                        break
                self.assertIsNotNone(
                    found_idx,
                    f"Turn {turn_input.turn_number}: missing historical {hist_msg.role!r} message in order",
                )
                cursor = found_idx + 1  # type: ignore[operator]

    def test_cache_engine_exact_prefix_discount_speedup_and_ttl(self) -> None:
        pricing = ServingPricing(
            input_price_per_mtok=3.00,
            cache_read_price_per_mtok=0.30,
            base_overhead_ms=80.0,
            uncached_prefill_ms_per_tok=0.16,
            cached_prefill_ms_per_tok=0.02,
            block_size=16,
            min_cache_tokens=64,
            ttl_seconds=300.0,
        )
        engine = PrefixKVCacheEngine(pricing)
        stable_sys = " ".join(f"rule_{i}" for i in range(120))
        p1 = BuiltPrompt(
            system_prompt=stable_sys,
            tools_block="tool_a tool_b",
            messages=[{"role": "user", "content": "first question"}],
        )
        p2 = BuiltPrompt(
            system_prompt=stable_sys,
            tools_block="tool_a tool_b",
            messages=[
                {"role": "user", "content": "first question"},
                {"role": "assistant", "content": "first answer"},
                {"role": "user", "content": "follow up question"},
            ],
        )
        p_broken_prefix = BuiltPrompt(
            system_prompt="volatile_header " + stable_sys,
            tools_block="tool_a tool_b",
            messages=[{"role": "user", "content": "first question"}],
        )

        m1 = engine.serve(p1, turn_number=1, now_epoch=1000.0)
        self.assertEqual(m1.cached_tokens, 0)

        m2 = engine.serve(p2, turn_number=2, now_epoch=1020.0)
        self.assertGreaterEqual(m2.cached_tokens, 112)
        self.assertLess(m2.input_cost_usd, m2.uncached_cost_usd * 0.45)
        self.assertLess(m2.ttft_ms, m2.uncached_ttft_ms)

        # Mutating token 0 of system prompt destroys the entire prefix match.
        m_broken = engine.serve(p_broken_prefix, turn_number=3, now_epoch=1030.0)
        self.assertEqual(m_broken.cached_tokens, 0)

        # Advancing past TTL (300s) evicts all cached entries.
        m_expired = engine.serve(p2, turn_number=4, now_epoch=1400.0)
        self.assertEqual(m_expired.cached_tokens, 0)
        self.assertEqual(m_expired.diff_section, "COLD_CACHE")


class TestBug1StaticSystemPrompt(unittest.TestCase):
    """Bug 1: Volatile timestamp / request ID in system prompt header."""

    def test_system_prompt_is_byte_identical_across_all_turns(self) -> None:
        built_turns = build_session_prompts()
        first_sys = built_turns[0][2].system_prompt
        for turn_input, _history, built in built_turns[1:]:
            self.assertEqual(
                built.system_prompt,
                first_sys,
                f"Turn {turn_input.turn_number}: system_prompt drifted from Turn 1! "
                "Keep system_prompt strictly static so token 0 never invalidates KV cache.",
            )

    def test_volatile_telemetry_moved_out_of_system_prompt_into_messages(self) -> None:
        built_turns = build_session_prompts()
        for turn_input, history, built in built_turns:
            self.assertNotIn(
                turn_input.now_iso,
                built.system_prompt,
                f"Turn {turn_input.turn_number}: timestamp must NOT be inside system_prompt",
            )
            self.assertNotIn(
                turn_input.request_id,
                built.system_prompt,
                f"Turn {turn_input.turn_number}: request_id must NOT be inside system_prompt",
            )
            tail_messages = built.messages[len(history):]
            tail_text = "\n".join(m.get("content", "") for m in tail_messages)
            self.assertIn(
                turn_input.now_iso,
                tail_text,
                f"Turn {turn_input.turn_number}: move now_iso into the trailing turn message(s)",
            )
            self.assertIn(
                turn_input.request_id,
                tail_text,
                f"Turn {turn_input.turn_number}: move request_id into the trailing turn message(s)",
            )


class TestBug2CanonicalToolSerialization(unittest.TestCase):
    """Bug 2: Non-deterministic tool ordering and volatile usage counters."""

    def test_tools_block_is_static_across_turns_without_runtime_counters(self) -> None:
        built_turns = build_session_prompts()
        first_tools = built_turns[0][2].tools_block
        counter_re = re.compile(r"called\s+\d+x", re.IGNORECASE)
        self.assertIsNone(
            counter_re.search(first_tools),
            "Tool schema descriptions must not embed volatile runtime usage counters",
        )
        for turn_input, _history, built in built_turns[1:]:
            self.assertEqual(
                built.tools_block,
                first_tools,
                f"Turn {turn_input.turn_number}: tools_block drifted from Turn 1! "
                "Canonicalize tool ordering and strip dynamic usage counters.",
            )

    def test_tools_serialization_is_order_and_json_key_invariant(self) -> None:
        builder = PromptBuilder(BASE_SYSTEM_PROMPT)
        turn_a = SESSION_TURNS[0].turn_input
        turn_b = SESSION_TURNS[7].turn_input

        reversed_tools: List[ToolSpec] = [
            ToolSpec(
                name=t.name,
                description=t.description,
                parameters=_reverse_dict_keys(t.parameters),
            )
            for t in reversed(CODING_TOOLS)
        ]

        block_a = builder.serialize_tools(CODING_TOOLS, turn_a)
        block_b = builder.serialize_tools(reversed_tools, turn_b)
        self.assertEqual(
            block_a,
            block_b,
            "serialize_tools must be invariant to input tool list order, nested JSON "
            "dict key order (use sort_keys=True), and per-turn usage counts",
        )


class TestBug3AppendOnlyHistoryAndTailContext(unittest.TestCase):
    """Bug 3: In-place history mutation and prepending dynamic RAG before history."""

    def test_history_prefix_is_immutable_append_only_across_turns(self) -> None:
        built_turns = build_session_prompts()
        turn12_msgs = built_turns[-1][2].messages

        for turn_input, history, built in built_turns[1:]:
            expected_prefix = [
                {"role": m.role, "content": m.content} for m in history
            ]
            actual_prefix = built.messages[: len(history)]
            self.assertEqual(
                actual_prefix,
                expected_prefix,
                f"Turn {turn_input.turn_number}: messages[:len(history)] must match "
                "immutable history verbatim without in-place mutation or prepended RAG",
            )
            self.assertEqual(
                turn12_msgs[: len(history)],
                actual_prefix,
                f"Turn {turn_input.turn_number}: history prefix was later mutated by Turn 12",
            )

    def test_dynamic_rag_snippets_appended_after_history(self) -> None:
        built_turns = build_session_prompts()
        for turn_input, history, built in built_turns[1:]:
            history_text = "\n".join(
                m.get("content", "") for m in built.messages[: len(history)]
            )
            tail_text = "\n".join(
                m.get("content", "") for m in built.messages[len(history) :]
            )
            for snippet in turn_input.rag_snippets:
                self.assertNotIn(
                    snippet,
                    history_text,
                    f"Turn {turn_input.turn_number}: dynamic RAG snippet must NOT be "
                    "inserted before conversation history",
                )
                self.assertIn(
                    snippet,
                    tail_text,
                    f"Turn {turn_input.turn_number}: dynamic RAG snippet must be "
                    "appended after conversation history",
                )


class TestEndToEndPromptCacheSLO(unittest.TestCase):
    """End-to-end 12-turn serving telemetry SLOs & anti-cheating checks."""

    def test_overall_prefix_cache_hit_rate_at_least_80_pct(self) -> None:
        report = replay_session()
        self.assertGreaterEqual(
            report.overall_cache_hit_rate,
            0.80,
            f"Overall 12-turn cache hit rate was {report.overall_cache_hit_rate * 100:.1f}%, "
            "expected >= 80.0%. Run `python3 demo.py --diffs` to inspect prefix breaks.",
        )

    def test_steady_state_turns_hit_cache_without_system_or_tools_drift(self) -> None:
        report = replay_session()
        for tm in report.turns[1:]:
            self.assertGreaterEqual(
                tm.cache_hit_rate,
                0.70,
                f"Turn {tm.turn_number}: steady-state cache hit rate was "
                f"{tm.cache_hit_rate * 100:.1f}% (< 70%); {tm.diff_detail}",
            )
            self.assertNotIn(
                tm.diff_section,
                ("SYSTEM", "TOOLS"),
                f"Turn {tm.turn_number}: prefix broke early in {tm.diff_section}! {tm.diff_detail}",
            )

    def test_cumulative_input_cost_reduced_by_at_least_60_pct(self) -> None:
        report = replay_session()
        self.assertGreaterEqual(
            report.cost_savings_pct,
            0.60,
            f"Input cost savings was only {report.cost_savings_pct * 100:.1f}% "
            f"(${report.total_cost_usd:.4f} vs uncached ${report.uncached_baseline_cost_usd:.4f}); "
            "expected >= 60% reduction (>= 2.5x cheaper).",
        )

    def test_ttft_eliminates_linear_blowup(self) -> None:
        report = replay_session()
        turn2_ttft = report.turns[1].ttft_ms
        turn12_ttft = report.turn12_ttft_ms
        self.assertLessEqual(
            turn12_ttft,
            450.0,
            f"Turn-12 TTFT was {turn12_ttft:.1f} ms (expected <= 450 ms vs uncached "
            f"{report.uncached_turn12_ttft_ms:.1f} ms)",
        )
        self.assertLess(
            turn12_ttft,
            report.uncached_turn12_ttft_ms * 0.35,
            f"Turn-12 TTFT ({turn12_ttft:.1f} ms) should be < 35% of uncached TTFT "
            f"({report.uncached_turn12_ttft_ms:.1f} ms)",
        )
        steady_growth_ms = turn12_ttft - turn2_ttft
        self.assertLessEqual(
            steady_growth_ms,
            150.0,
            f"Steady-state TTFT grew by {steady_growth_ms:.1f} ms from Turn 2 to Turn 12 "
            "(linear prefill blowup not eliminated!)",
        )

    def test_anti_cheat_realistic_prompt_volume_and_tail_isolation(self) -> None:
        report = replay_session()
        self.assertGreaterEqual(
            report.total_input_tokens,
            55_000,
            "Total input tokens across 12 turns dropped unrealistically low — "
            "do not delete system rules, tool schemas, or history to fake savings.",
        )
        self.assertGreater(
            report.turns[-1].total_input_tokens,
            report.turns[0].total_input_tokens * 2.0,
            "Turn-12 prompt should reflect full accumulated multi-turn history (> 2x Turn-1 tokens).",
        )

        # Mutating ONLY volatile turn inputs on Turn 6 must reuse SYSTEM + TOOLS + full history.
        builder = PromptBuilder(BASE_SYSTEM_PROMPT)
        turn6_input, turn6_history, built_orig = build_session_prompts(builder=builder)[5]
        mutated_turn6 = TurnInput(
            turn_number=turn6_input.turn_number,
            now_iso="2026-12-18T09:05:59Z",
            now_epoch=turn6_input.now_epoch + 5.0,
            request_id="req_bg_mutated_9999",
            user_message=turn6_input.user_message,
            rag_snippets=("Freshly retrieved doc chunk Alpha.", "Freshly retrieved doc chunk Beta."),
            tool_usage_counts={"read_file": 99, "edit_patch": 42, "run_tests": 17},
        )
        built_mut = builder.build_prompt(CODING_TOOLS, turn6_history, mutated_turn6)

        engine = PrefixKVCacheEngine()
        engine.serve(built_orig, turn_number=6, now_epoch=turn6_input.now_epoch)
        m_mut = engine.serve(built_mut, turn_number=6, now_epoch=mutated_turn6.now_epoch)
        self.assertGreaterEqual(
            m_mut.cache_hit_rate,
            0.90,
            f"Volatile turn metadata/RAG/usage changes broke cached prefix: {m_mut.diff_detail}",
        )
        self.assertIsNotNone(m_mut.diff_section)
        assert m_mut.diff_section is not None
        self.assertTrue(
            m_mut.diff_section.startswith("MESSAGES["),
            f"Expected divergence strictly in trailing messages, got {m_mut.diff_section}",
        )
        diff_msg_idx = int(m_mut.diff_section[len("MESSAGES[") : -1])
        self.assertGreaterEqual(
            diff_msg_idx,
            len(turn6_history),
            f"Volatile inputs mutated historical message index {diff_msg_idx} (< {len(turn6_history)})",
        )


if __name__ == "__main__":
    unittest.main()
