"""Production Coding Agent Prompt Builder (v2.14.0 — BUGGY STARTER).

This module assembles the full LLM prompt payload (`BuiltPrompt`) for each
turn of a multi-turn Coding Agent session:
  1. `build_system_prompt(turn)` -> system instructions
  2. `serialize_tools(tools, turn)` -> tool schema declarations
  3. `build_messages(history, turn)` -> conversation history + current turn

Production incident context (see `incident_log.txt`):
After shipping v2.14.0, Prompt Cache hit rate collapsed to 0.0%, cumulative
input cost spiked ~4x above budget, and Turn-12 TTFT grew linearly to ~2s.

Your task:
Diagnose and fix the prefix-cache-thrashing bugs in THIS file without
deleting any semantic information (system rules, all tool schemas, timestamp,
request ID, RAG context, and full conversation history must all remain present
in the rendered prompt).
"""
from __future__ import annotations

import hashlib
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


def _dynamic_tool_tiebreaker(tool_name: str, turn_number: int) -> str:
    """Deterministic stand-in for an unordered registry / hash-seed tie-breaker."""
    raw = f"{turn_number}:{tool_name}".encode("utf-8")
    return hashlib.md5(raw).hexdigest()


class PromptBuilder:
    """Assembles `BuiltPrompt` payloads for each Coding Agent inference turn."""

    def __init__(self, base_system_prompt: str) -> None:
        self.base_system_prompt = base_system_prompt

    def build_system_prompt(self, turn: TurnInput) -> str:
        """Build the system prompt block for this turn."""
        # Inject live turn metadata at the top so the model knows current time and trace ID.
        telemetry_header = (
            f"turn={turn.turn_number} | request_id={turn.request_id} | "
            f"current_time={turn.now_iso}"
        )
        return f"{telemetry_header}\n\n{self.base_system_prompt}"

    def serialize_tools(self, tools: Sequence[ToolSpec], turn: TurnInput) -> str:
        """Serialize tool definitions into the prompt's tool declaration block."""
        # Surface frequently used tools first and display live usage counts per session.
        counts = turn.tool_usage_counts
        ordered = sorted(
            tools,
            key=lambda tool: (
                -counts.get(tool.name, 0),
                _dynamic_tool_tiebreaker(tool.name, turn.turn_number),
            ),
        )
        rendered: List[str] = []
        for tool in ordered:
            used = counts.get(tool.name, 0)
            payload = {
                "name": tool.name,
                "description": f"{tool.description} (called {used}x this session)",
                "parameters": tool.parameters,
            }
            rendered.append(json.dumps(payload, ensure_ascii=False))
        return "\n".join(rendered)

    def build_messages(
        self,
        history: Sequence[Message],
        turn: TurnInput,
    ) -> List[Dict[str, str]]:
        """Build the ordered message list for this turn."""
        messages: List[Dict[str, str]] = []

        # Prepend freshly retrieved repository RAG context before conversation history.
        if turn.rag_snippets:
            rag_text = "\n---\n".join(turn.rag_snippets)
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"[Retrieved Repo Context | turn={turn.turn_number}]\n"
                        f"{rag_text}"
                    ),
                }
            )

        # Annotate every message with its index relative to the current total message count.
        total_messages = len(history) + 1
        for idx, msg in enumerate(history, start=1):
            messages.append(
                {
                    "role": msg.role,
                    "content": f"[Message {idx} of {total_messages}] {msg.content}",
                }
            )

        messages.append(
            {
                "role": "user",
                "content": (
                    f"[Message {total_messages} of {total_messages}] "
                    f"{turn.user_message}"
                ),
            }
        )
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
