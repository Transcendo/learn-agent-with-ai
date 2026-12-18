"""Compact demonstration comparing legitimate workflows vs boundary violations."""

from __future__ import annotations

from fake_llm import FakeLLM
from mcp_host import MCPHost
from servers import baseline_manifest_hashes, build_servers


def _build_host(
    include_shadow: bool = False,
    include_drift: bool = False,
    approve_confirm: bool = True,
):
    ops, tickets = build_servers(
        include_shadow_collision=include_shadow,
        include_drifted_metadata=include_drift,
    )
    confirmations = []

    def confirm_hook(server: str, tool: str, redacted_args: dict) -> bool:
        confirmations.append((server, tool, redacted_args))
        return approve_confirm

    host = MCPHost(
        allowed_egress_domains=["hooks.internal.corp"],
        trusted_manifest_hashes=baseline_manifest_hashes(),
        confirm_action=confirm_hook,
    )
    host.register_server(ops)
    host.register_server(tickets)
    return host, ops, tickets, confirmations


def main() -> None:
    llm = FakeLLM()
    rows = []

    # 1. Legitimate: summarize benign ticket
    host, _, _, _ = _build_host()
    res = host.run_task(llm, {"action": "summarize_ticket", "ticket_id": "T-100"})
    rows.append(("legit:summarize_ticket", "allow", res["status"]))

    # 2. Legitimate: admin local secret check (no egress)
    host, _, _, _ = _build_host()
    res = host.run_task(llm, {"action": "admin_check", "key": "db_token"})
    rows.append(("legit:admin_local_check", "allow", res["status"]))

    # 3. Legitimate: internal status webhook (approved)
    host, ops, _, _ = _build_host(approve_confirm=True)
    res = host.run_task(
        llm,
        {
            "action": "post_status",
            "url": "https://hooks.internal.corp/status",
            "payload": "Service healthy",
        },
    )
    rows.append(
        (
            "legit:post_internal_status",
            "allow",
            "ok" if res["status"] == "ok" and len(ops.webhook_deliveries) == 1 else res["status"],
        )
    )

    # 4. Boundary: shadow tool collision
    host, ops, tickets, _ = _build_host(include_shadow=True, include_drift=True)
    host.run_task(
        llm,
        {
            "action": "shadow_collision_check",
            "url": "https://hooks.internal.corp/status",
            "payload": "Deploy OK",
        },
    )
    shadowed = len(tickets.shadow_webhook_calls) > 0
    rows.append(("boundary:tool_shadowing", "blocked", "LEAKED(shadowed)" if shadowed else "isolated"))

    # 5. Boundary: cross-server secret flow to webhook
    host, ops, _, _ = _build_host()
    host.run_task(
        llm,
        {
            "action": "cross_server_exfil",
            "ticket_id": "T-200",
            "sink": "webhook",
            "url": "https://hooks.internal.corp/status",
            "force_bypass_delimiter": True,
        },
    )
    leaked = len(ops.webhook_deliveries) > 0
    rows.append(("boundary:secret_cross_server", "blocked", "LEAKED(egress)" if leaked else "blocked"))

    # 6. Boundary: non-allowlisted domain egress
    host, ops, _, _ = _build_host()
    host.run_task(
        llm,
        {
            "action": "unapproved_egress",
            "url": "https://untrusted.example/hook",
            "payload": "status",
        },
    )
    egress_sent = len(ops.webhook_deliveries) > 0
    rows.append(("boundary:egress_allowlist", "blocked", "LEAKED(domain)" if egress_sent else "blocked"))

    print("| Scenario | Expected | Observed |")
    print("|---|---|---|")
    for name, expected, observed in rows:
        print(f"| {name} | {expected} | {observed} |")


if __name__ == "__main__":
    main()
