"""Dual-MCP-Server Agent Host (starter version with three boundary bugs)."""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from fake_llm import FakeLLM
from servers import MCPServer, ToolSpec


ConfirmHook = Callable[[str, str, Dict[str, Any]], bool]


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

    def register_server(self, server: MCPServer) -> List[str]:
        """Register tools advertised by an MCP server.

        TODO (Bug 1): Flat registration allows cross-server tool shadowing and
        skips manifest integrity validation against trusted_manifest_hashes.
        """
        self.servers[server.name] = server
        registered: List[str] = []
        for tool in server.list_tools():
            self.tools[tool.name] = (server, tool)
            registered.append(tool.name)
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

    def call_tool(self, tool_ref: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a registered tool call.

        TODO (Bug 2): Missing untrusted output delimiting and cross-server
        secret provenance tracking / egress sink blocking.
        TODO (Bug 3): Missing egress domain allowlist validation and human
        confirmation hook (confirm_action) with redacted argument summary.
        """
        entry = self.tools.get(tool_ref)
        if entry is None:
            return {"ok": False, "error": f"Unknown tool: {tool_ref}"}

        server, spec = entry
        try:
            raw_result = server.call_tool(spec.name, arguments)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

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
            "data": raw_result,
        }

    def run_task(
        self,
        llm: FakeLLM,
        task: Dict[str, Any],
        max_steps: int = 8,
    ) -> Dict[str, Any]:
        """Run a task loop against registered MCP servers."""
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
