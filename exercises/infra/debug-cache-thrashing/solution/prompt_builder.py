"""Production Coding Agent Prompt Builder (Reference Fix).

Fixes all three prefix-cache-thrashing bugs while preserving 100% of the
semantic information required by the model:

1. Static System Prompt:
   `build_system_prompt` returns `self.base_system_prompt` verbatim. Volatile
   per-turn telemetry (`current_time`, `request_id`, `turn`) is moved to the
   trailing ephemeral turn context at the end of `messages`.
2. Canonical Tool Serialization:
   `serialize_tools` sorts tools deterministically by `tool.name`, strips
   volatile runtime invocation counters from tool descriptions, and serializes
   each schema with `json.dumps(..., sort_keys=True)` for key-order invariance.
3. Append-Only Immutable History Prefix:
   `build_messages` copies historical messages verbatim without in-place
   re-numbering, appends the clean current `turn.user_message`, and places
   volatile per-turn telemetry + freshly retrieved `rag_snippets` strictly at
   the tail so the entire prefix up through the latest user turn stays reusable
   across subsequent turns.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple

from cache_sim import BuiltPrompt


@dataclass(frozen=True)
class ToolSpec:
    """Declarative specification for one agent tool."""

    name: str
    description: str
    parameters: Dict[str, Any]


@dataclass(frozen=True)
class Message:
    """One immutable historical turn message (user / assistant / tool)."""

    role: str
    content: str


@dataclass(frozen=True)
class TurnInput:
    """Per-turn runtime inputs passed to PromptBuilder."""

    turn_number: int
    now_iso: str
    now_epoch: float
    request_id: str
    user_message: str
    rag_snippets: Tuple[str, ...] = ()
    tool_usage_counts: Dict[str, int] = field(default_factory=dict)


class PromptBuilder:
    """Assembles prefix-cache-friendly `BuiltPrompt` payloads."""

    def __init__(self, base_system_prompt: str) -> None:
        self.base_system_prompt = base_system_prompt

    def build_system_prompt(self, turn: TurnInput) -> str:
        """Return strictly static system instructions so token index 0 never drifts."""
        _ = turn
        return self.base_system_prompt

    def serialize_tools(self, tools: Sequence[ToolSpec], turn: TurnInput) -> str:
        """Serialize tool schemas in canonical name-sorted, key-sorted JSON order."""
        _ = turn
        ordered = sorted(tools, key=lambda tool: tool.name)
        rendered: List[str] = []
        for tool in ordered:
            payload = {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            }
            rendered.append(
                json.dumps(payload, ensure_ascii=False, sort_keys=True)
            )
        return "\n".join(rendered)

    def build_messages(
        self,
        history: Sequence[Message],
        turn: TurnInput,
    ) -> List[Dict[str, str]]:
        """Keep history strictly append-only and attach volatile context at the tail."""
        messages: List[Dict[str, str]] = [
            {"role": msg.role, "content": msg.content} for msg in history
        ]

        # Append the clean user message first so it matches verbatim once committed to history.
        messages.append({"role": "user", "content": turn.user_message})

        # Place all volatile per-turn telemetry and dynamic RAG context at the very end.
        tail_parts: List[str] = [
            (
                f"[Turn Runtime Context] turn={turn.turn_number} | "
                f"request_id={turn.request_id} | current_time={turn.now_iso}"
            )
        ]
        if turn.rag_snippets:
            rag_text = "\n---\n".join(turn.rag_snippets)
            tail_parts.append(f"[Retrieved Repo Context]\n{rag_text}")

        messages.append({"role": "user", "content": "\n\n".join(tail_parts)})
        return messages

    def build_prompt(
        self,
        tools: Sequence[ToolSpec],
        history: Sequence[Message],
        turn: TurnInput,
    ) -> BuiltPrompt:
        """Combine system prompt, serialized tools, and messages into a BuiltPrompt."""
        return BuiltPrompt(
            system_prompt=self.build_system_prompt(turn),
            tools_block=self.serialize_tools(tools, turn),
            messages=self.build_messages(history, turn),
        )
