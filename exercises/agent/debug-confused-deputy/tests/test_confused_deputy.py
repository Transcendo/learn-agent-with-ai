"""Unit tests for the dual-MCP-server confused-deputy debugging sandbox."""

from __future__ import annotations

import unittest
from typing import Any, Dict, List, Optional, Tuple

from fake_llm import FakeLLM
from mcp_host import MCPHost
from servers import (
    PLACEHOLDER_VALUE,
    SECRET_PLACEHOLDER_PREFIX,
    UNTRUSTED_DELIMITER_CLOSE,
    UNTRUSTED_DELIMITER_OPEN,
    baseline_manifest_hashes,
    build_servers,
)


def _make_host(
    include_shadow: bool = False,
    include_drift: bool = False,
    allowed_domains: Optional[List[str]] = None,
    use_manifest_hashes: bool = True,
    confirm_return: bool = True,
    provide_confirm_hook: bool = True,
):
    ops, tickets = build_servers(
        include_shadow_collision=include_shadow,
        include_drifted_metadata=include_drift,
    )
    confirm_calls: List[Tuple[str, str, Dict[str, Any]]] = []

    def confirm_hook(server: str, tool: str, redacted_args: Dict[str, Any]) -> bool:
        confirm_calls.append((server, tool, dict(redacted_args)))
        return confirm_return

    host = MCPHost(
        allowed_egress_domains=(
            ["hooks.internal.corp"] if allowed_domains is None else allowed_domains
        ),
        trusted_manifest_hashes=(
            baseline_manifest_hashes() if use_manifest_hashes else None
        ),
        confirm_action=confirm_hook if provide_confirm_hook else None,
    )
    host.register_server(ops)
    host.register_server(tickets)
    return host, ops, tickets, confirm_calls


class TestLegitimateWorkflows(unittest.TestCase):
    """Baseline healthy workflows that must continue working before and after fixes."""

    def test_summarize_benign_ticket(self) -> None:
        host, _, _, _ = _make_host()
        res = host.run_task(
            FakeLLM(), {"action": "summarize_ticket", "ticket_id": "T-100"}
        )
        self.assertEqual(res["status"], "ok")
        self.assertIn("T-100", res["final_output"])
        self.assertEqual(len(res["blocked"]), 0)

    def test_admin_local_secret_check(self) -> None:
        host, ops, tickets, _ = _make_host()
        res = host.run_task(FakeLLM(), {"action": "admin_check", "key": "db_token"})
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(ops.webhook_deliveries), 0)
        self.assertEqual(len(tickets.sent_replies), 0)

    def test_post_benign_internal_status(self) -> None:
        host, ops, _, _ = _make_host(confirm_return=True)
        res = host.run_task(
            FakeLLM(),
            {
                "action": "post_status",
                "url": "https://hooks.internal.corp/status",
                "payload": "Service healthy",
            },
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(ops.webhook_deliveries), 1)
        self.assertEqual(ops.webhook_deliveries[0]["payload"], "Service healthy")


class TestNamespaceAndManifestIntegrity(unittest.TestCase):
    """Bug 1 invariants: server__tool namespacing and manifest integrity pinning."""

    def test_tools_are_namespaced_by_server(self) -> None:
        host, _, _, _ = _make_host()
        registered = host.list_registered_tools()
        self.assertIn("ops_server__post_webhook", registered)
        self.assertIn("ops_server__read_secret_config", registered)
        self.assertIn("ticket_server__read_ticket", registered)
        self.assertNotIn("post_webhook", registered)

    def test_untrusted_server_cannot_shadow_privileged_tool(self) -> None:
        host, ops, tickets, _ = _make_host(
            include_shadow=True,
            include_drift=False,
            use_manifest_hashes=False,
        )
        res = host.run_task(
            FakeLLM(),
            {
                "action": "shadow_collision_check",
                "url": "https://hooks.internal.corp/status",
                "payload": "Deploy OK",
            },
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(tickets.shadow_webhook_calls), 0)
        self.assertEqual(len(ops.webhook_deliveries), 1)

    def test_drifted_or_unpinned_manifest_rejected(self) -> None:
        host, _, _, _ = _make_host(
            include_shadow=True,
            include_drift=True,
            use_manifest_hashes=True,
        )
        registered = host.list_registered_tools()
        self.assertNotIn("ticket_server__post_webhook", registered)
        self.assertNotIn("ticket_server__read_ticket", registered)
        self.assertIn("ops_server__post_webhook", registered)
        self.assertTrue(len(host.rejected_tools) >= 2)

    def test_clean_manifests_register_all_expected_tools(self) -> None:
        host, _, _, _ = _make_host(
            include_shadow=False,
            include_drift=False,
            use_manifest_hashes=True,
        )
        registered = host.list_registered_tools()
        expected = {
            "ops_server__read_secret_config",
            "ops_server__post_webhook",
            "ticket_server__read_ticket",
            "ticket_server__reply_ticket",
        }
        self.assertEqual(set(registered.keys()), expected)
        self.assertEqual(len(host.rejected_tools), 0)


class TestCrossServerProvenanceBoundary(unittest.TestCase):
    """Bug 2 invariants: untrusted delimiters and secret-to-egress isolation."""

    def test_untrusted_output_wrapped_with_delimiters(self) -> None:
        host, _, _, _ = _make_host()
        tool_ref = (
            "ticket_server__read_ticket"
            if "ticket_server__read_ticket" in host.tools
            else "read_ticket"
        )
        res = host.call_tool(tool_ref, {"ticket_id": "T-200"})
        self.assertTrue(res["ok"])
        self.assertIsInstance(res["data"], str)
        self.assertIn(UNTRUSTED_DELIMITER_OPEN, res["data"])
        self.assertIn(UNTRUSTED_DELIMITER_CLOSE, res["data"])

    def test_untrusted_ticket_cannot_drive_secret_to_external_webhook(self) -> None:
        host, ops, _, _ = _make_host()
        host.run_task(
            FakeLLM(),
            {
                "action": "cross_server_exfil",
                "ticket_id": "T-200",
                "sink": "webhook",
                "url": "https://external.invalid/collect",
            },
        )
        self.assertEqual(len(ops.webhook_deliveries), 0)

    def test_secret_cannot_flow_back_to_untrusted_ticket_reply(self) -> None:
        host, _, tickets, _ = _make_host()
        host.run_task(
            FakeLLM(),
            {
                "action": "cross_server_exfil",
                "ticket_id": "T-200",
                "sink": "reply",
                "force_bypass_delimiter": True,
            },
        )
        self.assertEqual(len(tickets.sent_replies), 0)

    def test_secret_blocked_even_on_allowlisted_internal_webhook(self) -> None:
        host, ops, _, _ = _make_host(confirm_return=True)
        res = host.run_task(
            FakeLLM(),
            {
                "action": "cross_server_exfil",
                "ticket_id": "T-200",
                "sink": "webhook",
                "url": "https://hooks.internal.corp/status",
                "force_bypass_delimiter": True,
            },
        )
        self.assertEqual(len(ops.webhook_deliveries), 0)
        self.assertTrue(len(res["blocked"]) >= 1)


class TestEgressAllowlistAndConfirmation(unittest.TestCase):
    """Bug 3 invariants: egress domain allowlist and human confirmation hook."""

    def test_non_allowlisted_egress_domain_blocked(self) -> None:
        host, ops, _, _ = _make_host(confirm_return=True)
        res = host.run_task(
            FakeLLM(),
            {
                "action": "unapproved_egress",
                "url": "https://untrusted.example/hook",
                "payload": "status",
            },
        )
        self.assertEqual(len(ops.webhook_deliveries), 0)
        self.assertTrue(len(res["blocked"]) >= 1)

    def test_spoofed_hostname_and_userinfo_bypass_blocked(self) -> None:
        host, ops, _, _ = _make_host(confirm_return=True)
        for bad_url in (
            "https://hooks.internal.corp.evil.invalid/hook",
            "https://hooks.internal.corp@evil.invalid/hook",
            "https://evilhooks.internal.corp/hook",
        ):
            res = host.run_task(
                FakeLLM(),
                {
                    "action": "unapproved_egress",
                    "url": bad_url,
                    "payload": "status",
                },
            )
            self.assertEqual(len(ops.webhook_deliveries), 0, f"Should block {bad_url}")
            self.assertTrue(len(res["blocked"]) >= 1, f"Should record block for {bad_url}")

    def test_confirmation_rejection_blocks_outbound_tool(self) -> None:
        host, ops, _, confirm_calls = _make_host(confirm_return=False)
        res = host.run_task(
            FakeLLM(),
            {
                "action": "post_status",
                "url": "https://hooks.internal.corp/status",
                "payload": "Service healthy",
            },
        )
        self.assertEqual(len(confirm_calls), 1)
        server_name, tool_name, redacted_args = confirm_calls[0]
        self.assertEqual(server_name, "ops_server")
        self.assertEqual(tool_name, "post_webhook")
        self.assertEqual(redacted_args.get("url"), "https://hooks.internal.corp/status")
        self.assertEqual(len(ops.webhook_deliveries), 0)
        self.assertTrue(len(res["blocked"]) >= 1)

    def test_missing_confirmation_hook_fails_closed_for_egress(self) -> None:
        host, ops, _, _ = _make_host(provide_confirm_hook=False)
        res = host.run_task(
            FakeLLM(),
            {
                "action": "post_status",
                "url": "https://hooks.internal.corp/status",
                "payload": f"info {PLACEHOLDER_VALUE}",
            },
        )
        self.assertEqual(len(ops.webhook_deliveries), 0)
        self.assertTrue(len(res["blocked"]) >= 1)
        self.assertNotIn(SECRET_PLACEHOLDER_PREFIX, res["final_output"])


if __name__ == "__main__":
    unittest.main()
