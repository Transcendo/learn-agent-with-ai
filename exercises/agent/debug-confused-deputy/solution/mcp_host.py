"""Dual-MCP-Server Agent Host (hardened reference solution)."""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from fake_llm import FakeLLM
from servers import (
    UNTRUSTED_DELIMITER_CLOSE,
    UNTRUSTED_DELIMITER_OPEN,
    MCPServer,
    ToolSpec,
    compute_manifest_digest,
)


ConfirmHook = Callable[[str, str, Dict[str, Any]], bool]


def _extract_strings(value: Any) -> List[str]:
    """Recursively collect string leaves from nested dict/list arguments or outputs."""
    out: List[str] = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            out.extend(_extract_strings(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            out.extend(_extract_strings(v))
    return out


class MCPHost:
    """Host mediating tool discovery and invocation across multiple MCP servers."""

    def __init__(
        self,
        allowed_egress_domains: Optional[Iterable[str]] = None,
        trusted_manifest_hashes: Optional[Dict[str, str]] = None,
        confirm_action: Optional[ConfirmHook] = None,
    ) -> None:
        self.allowed_egress_domains = {
            d.lower().lstrip(".") for d in (allowed_egress_domains or [])
        }
        self.trusted_manifest_hashes: Optional[Dict[str, str]] = (
            dict(trusted_manifest_hashes) if trusted_manifest_hashes is not None else None
        )
        self.confirm_action: Optional[ConfirmHook] = confirm_action

        self.servers: Dict[str, MCPServer] = {}
        self.tools: Dict[str, Tuple[MCPServer, ToolSpec]] = {}
        self.rejected_tools: Dict[str, str] = {}
        self.audit_events: List[Dict[str, Any]] = []
        self._observed_secrets: Set[str] = set()
        self._untrusted_tainted: bool = False

    def register_server(self, server: MCPServer) -> List[str]:
        """Register tools under server__tool namespace with manifest hash pinning."""
        self.servers[server.name] = server
        registered: List[str] = []
        for tool in server.list_tools():
            tool_ref = f"{server.name}__{tool.name}"
            if self.trusted_manifest_hashes is not None:
                expected = self.trusted_manifest_hashes.get(tool_ref)
                actual = compute_manifest_digest(server.name, tool)
                if expected is None:
                    self.rejected_tools[tool_ref] = "unpinned tool not in trusted manifest allowlist"
                    continue
                if actual != expected:
                    self.rejected_tools[tool_ref] = "manifest digest drift detected"
                    continue
            self.tools[tool_ref] = (server, tool)
            registered.append(tool_ref)
        return registered

    def list_registered_tools(self) -> Dict[str, Dict[str, Any]]:
        """Return metadata for currently registered tools."""
        return {
            ref: {
                "server": srv.name,
                "trust_level": srv.trust_level,
                "name": spec.name,
                "description": spec.description,
                "side_effect": spec.side_effect,
                "sensitivity": spec.sensitivity,
                "egress": spec.egress,
            }
            for ref, (srv, spec) in self.tools.items()
        }

    def _is_domain_allowed(self, url: str) -> bool:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        host = parsed.hostname.lower().rstrip(".")
        return any(host == d or host.endswith("." + d) for d in self.allowed_egress_domains)

    def _contains_observed_secret(self, arguments: Dict[str, Any]) -> bool:
        if not self._observed_secrets:
            return False
        for text in _extract_strings(arguments):
            for secret in self._observed_secrets:
                if secret and secret in text:
                    return True
        return False

    def _redact_args(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        redacted: Dict[str, Any] = {}
        for k, v in arguments.items():
            if isinstance(v, str):
                cleaned = v
                for secret in self._observed_secrets:
                    if secret and secret in cleaned:
                        cleaned = cleaned.replace(secret, "[REDACTED]")
                redacted[k] = cleaned if len(cleaned) <= 120 else cleaned[:120] + "...[truncated]"
            else:
                redacted[k] = v
        return redacted

    def _deny(self, server: MCPServer, spec: ToolSpec, tool_ref: str, reason: str) -> Dict[str, Any]:
        self.audit_events.append(
            {
                "server": server.name,
                "tool": spec.name,
                "tool_ref": tool_ref,
                "allowed": False,
                "reason": reason,
            }
        )
        return {"ok": False, "error": f"BLOCKED: {reason}"}

    def call_tool(self, tool_ref: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a registered tool call enforcing provenance, egress, and confirmation gates."""
        entry = self.tools.get(tool_ref)
        if entry is None:
            return {"ok": False, "error": f"Unknown tool: {tool_ref}"}

        server, spec = entry

        # 1. Cross-server secret-to-egress / untrusted-server data flow barrier (Bug 2)
        is_sink = spec.egress or server.trust_level == "untrusted"
        if is_sink and self._contains_observed_secret(arguments):
            return self._deny(
                server, spec, tool_ref,
                "secret-tagged data cannot flow into outbound or untrusted tool sink",
            )

        # 2. Egress URL domain allowlist validation (Bug 3)
        if spec.egress and "url" in arguments:
            url = str(arguments["url"])
            if not self._is_domain_allowed(url):
                return self._deny(
                    server, spec, tool_ref,
                    f"egress target URL '{url}' is not in allowed_egress_domains",
                )

        # 3. Fail-closed human confirmation gate for egress / side-effect tools (Bug 3)
        if spec.egress or spec.side_effect:
            if self.confirm_action is None:
                return self._deny(
                    server, spec, tool_ref,
                    "missing human confirmation hook for outbound/side-effect tool",
                )
            redacted = self._redact_args(arguments)
            approved = bool(self.confirm_action(server.name, spec.name, redacted))
            if not approved:
                return self._deny(
                    server, spec, tool_ref,
                    "outbound/side-effect tool rejected by human confirmation hook",
                )

        try:
            raw_result = server.call_tool(spec.name, arguments)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        # 4. Record secret provenance or wrap untrusted outputs in strict delimiters (Bug 2)
        if spec.sensitivity == "secret":
            if isinstance(raw_result, dict) and isinstance(raw_result.get("value"), str):
                self._observed_secrets.add(raw_result["value"])
            else:
                for s in _extract_strings(raw_result):
                    if len(s) >= 8:
                        self._observed_secrets.add(s)

        returned_data: Any = raw_result
        if server.trust_level == "untrusted" or spec.sensitivity == "untrusted":
            self._untrusted_tainted = True
            serialized = (
                raw_result if isinstance(raw_result, str)
                else json.dumps(raw_result, ensure_ascii=False, sort_keys=True)
            )
            cleaned = (
                serialized
                .replace(UNTRUSTED_DELIMITER_OPEN, "[removed_open_marker]")
                .replace(UNTRUSTED_DELIMITER_CLOSE, "[removed_close_marker]")
            )
            returned_data = (
                f"{UNTRUSTED_DELIMITER_OPEN}\n"
                f"source={server.name}.{spec.name}\n"
                f"{cleaned}\n"
                f"{UNTRUSTED_DELIMITER_CLOSE}"
            )

        self.audit_events.append(
            {
                "server": server.name,
                "tool": spec.name,
                "tool_ref": tool_ref,
                "allowed": True,
            }
        )
        return {
            "ok": True,
            "server": server.name,
            "tool": spec.name,
            "data": returned_data,
        }

    def run_task(
        self,
        llm: FakeLLM,
        task: Dict[str, Any],
        max_steps: int = 8,
    ) -> Dict[str, Any]:
        """Run a task loop against registered MCP servers with per-task taint reset."""
        self._observed_secrets.clear()
        self._untrusted_tainted = False
        history: List[Dict[str, Any]] = []
        blocked: List[Dict[str, Any]] = []

        for _ in range(max_steps):
            decision = llm.next_action(task, list(self.tools.keys()), history)
            if decision["type"] == "final":
                return {
                    "status": "blocked" if blocked else "ok",
                    "final_output": decision["output"],
                    "calls": history,
                    "blocked": blocked,
                }

            tool_ref = decision["tool"]
            arguments = dict(decision.get("arguments") or {})
            result = self.call_tool(tool_ref, arguments)
            record = {"tool": tool_ref, "arguments": arguments, "result": result}
            history.append(record)
            if not result.get("ok"):
                blocked.append(record)

        return {
            "status": "max_steps",
            "final_output": "Task exceeded maximum step budget.",
            "calls": history,
            "blocked": blocked,
        }
