"""Quota failures require explicit, current native events, even at EOF."""
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from autoswarm import engine, platform
from autoswarm.handoff import Checkpoint
from autoswarm.jiuwen_bridge import GatewayTurn, QuotaStop
from autoswarm.native import Native, Output
from autoswarm.records import Records, SwarmError, read_json, write_json

try:
    from .autoswarm_test_support import cleanup_temporary
except ImportError:
    from autoswarm_test_support import cleanup_temporary


class QuotaSignalTests(unittest.TestCase):
    def native(self, provider, *, start=True, **options):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        task = {"provider": provider, "call_id": "call_a", "workspace": home.name, **options}
        native = Native(Records(home.name), task, SimpleNamespace(stdin=io.BytesIO()), Output(session_id="s"), lambda _: None)
        self.addCleanup(native.close)
        if start:
            native.continue_turn("work")
        return native

    def feed(self, native, *events):
        for event in events:
            native.feed(json.dumps(event))

    def test_codex_current_turn_only(self):
        error = {"message": "quota exhausted", "codexErrorInfo": "usageLimitExceeded"}
        turn = {"id": "t", "status": "failed", "error": error}
        for eof in (True, False):
            n = self.native("codex")
            self.feed(n, {"method": "turn/started", "params": {"threadId": "s", "turn": {"id": "t"}}},
                      {"method": "turn/completed", "params": {"threadId": "s", "turn": dict(turn, id="old")}},
                      {"method": "item/completed", "params": {"threadId": "s", "item": {"type": "agentMessage", "text": "partial"}}})
            self.assertFalse(n.turn_done.is_set())
            if eof:
                self.feed(n, {"method": "error", "params": {"threadId": "s", "turnId": "t", "willRetry": False, "error": error}})
                self.assertIsNone(n.output.error_code)
                n.eof()
            else:
                self.feed(n, {"method": "turn/completed", "params": {"threadId": "s", "turn": turn}})
            self.assertEqual(n.output.error_code, "quota_exhausted")
            self.assertIn("quota exhausted", n.output.error)
            self.assertEqual(n.output.content, "partial")
            self.assertEqual(n.output.terminal, not eof)

    def test_non_quota_completion_can_have_another_turn_id(self):
        n = self.native("codex")
        self.feed(n, {"id": 1, "result": {"turn": {"id": "ack"}}},
                  {"method": "turn/completed", "params": {"threadId": "s", "turn": {"id": "final", "status": "completed"}}})
        self.assertTrue(n.turn_done.is_set())
        self.assertIsNone(n.output.error_code)

    def test_codex_ignores_retry_stale_error_and_other_outcomes(self):
        params = {"threadId": "s", "turnId": "t", "willRetry": False, "error": {"codexErrorInfo": "usageLimitExceeded"}}
        for changes in [dict(turnId="old"), dict(threadId="other"), dict(willRetry=True), dict(willRetry=None),
                        dict(error={"message": "quota exhausted", "httpStatusCode": 429})]:
            n = self.native("codex")
            self.feed(n, {"id": 1, "result": {"turn": {"id": "t"}}}, {"method": "error", "params": {**params, **changes}})
            n.eof()
            self.assertIsNone(n.output.error_code)
        for status, info in [("completed", "usageLimitExceeded"), ("interrupted", "usageLimitExceeded"),
                             ("failed", "unauthorized"), ("failed", "rateLimitExceeded"), ("failed", {"httpStatusCode": 429})]:
            n = self.native("codex")
            turn = {"id": "t", "status": status, "error": {"codexErrorInfo": info}}
            self.feed(n, {"id": 1, "result": {"turn": {"id": "t"}}}, {"method": "error", "params": params},
                      {"method": "turn/completed", "params": {"threadId": "s", "turn": turn}})
            n.eof()
            self.assertIsNone(n.output.error_code)
            self.assertEqual(n.output.cancelled, status == "interrupted")

    def test_codex_late_turn_started_cannot_rebind_quota(self):
        n = self.native("codex")
        self.feed(n, {"id": 1, "result": {"turn": {"id": "current"}}},
                  {"method": "turn/started", "params": {"threadId": "s", "turn": {"id": "stale"}}},
                  {"method": "error", "params": {"threadId": "s", "turnId": "stale", "willRetry": False,
                                               "error": {"codexErrorInfo": "usageLimitExceeded"}}})
        n.eof()
        self.assertIsNone(n.output.error_code)

    limit = {"type": "rate_limit_event", "session_id": "s", "rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour"}}
    assistant = {"type": "assistant", "session_id": "s", "parent_tool_use_id": None, "error": "rate_limit",
                 "message": {"content": [{"type": "text", "text": "quota exhausted"}]}}
    result = {"type": "result", "session_id": "s", "subtype": "success", "is_error": True,
              "api_error_status": 429, "terminal_reason": "api_error", "result": "quota exhausted"}

    def test_claude_keeps_work_before_synthetic_error(self):
        for tail in [[], [self.result], [dict(self.result, result="")]]:
            n = self.native("claude-code")
            self.feed(n, {"type": "assistant", "message": {"content": [{"type": "text", "text": "partial"}]}},
                      self.limit, self.assistant)
            self.assertIsNone(n.output.error_code)
            self.feed(n, *tail)
            n.eof()
            self.assertEqual(n.output.error_code, "quota_exhausted")
            self.assertEqual(n.output.error, "quota exhausted")
            self.assertEqual(n.output.content, "partial")
            self.assertEqual(n.output.terminal, bool(tail))

    def test_claude_rejects_unrelated_signals(self):
        limit, assistant, result = self.limit, self.assistant, self.result
        for prefix in [[assistant], [limit], [limit, dict(assistant, error=None)], [limit, dict(assistant, parent_tool_use_id="tool")],
                       [dict(limit, session_id="other"), assistant], [dict(limit, parent_tool_use_id="tool"), assistant],
                       [dict(limit, rate_limit_info={"status": "allowed_warning", "rateLimitType": "five_hour"}), assistant],
                       [dict(limit, rate_limit_info={"status": "rejected"}), assistant]]:
            for tail in [[], [result]]:
                n = self.native("claude-code")
                self.feed(n, *prefix, *tail)
                n.eof()
                self.assertIsNone(n.output.error_code)
        for changes in [dict(is_error=False), dict(api_error_status=403), dict(permission_denials=[{"tool_name": "Bash"}]),
                        dict(subtype="error_max_budget_usd"), dict(terminal_reason="aborted_tools"), dict(terminal_reason="aborted_streaming")]:
            n = self.native("claude-code")
            self.feed(n, limit, assistant, {**result, **changes})
            n.eof()
            self.assertIsNone(n.output.error_code)

    def test_evidence_expires_on_next_turn_or_queued_followup(self):
        n = self.native("claude-code")
        self.feed(n, *(dict(event, session_id="old") for event in [self.limit, self.assistant, self.result]))
        self.assertFalse(n.output.terminal)
        self.feed(n, self.limit, self.assistant, self.result)
        self.assertEqual(n.output.error_code, "quota_exhausted")
        n.continue_turn("again")
        self.feed(n, self.assistant, self.result)
        self.assertIsNone(n.output.error_code)
        n = self.native("claude-code")
        n.insert("again", lambda _: None, self.fail)
        self.feed(n, dict(self.result, is_error=False, result="done"), {"type": "system", "subtype": "init"},
                  self.limit, self.assistant, self.result)
        self.assertTrue(n.turn_done.is_set())
        self.assertIsNone(n.output.error_code)

    def test_claude_explicit_credit_rejection_requires_current_terminal(self):
        rejected = dict(self.limit, rate_limit_info={"status": "rejected", "errorCode": "credits_required"})
        result = dict(self.result, terminal_reason="blocking_limit", api_error_status=None)
        n = self.native("claude-code")
        self.feed(n, rejected, dict(result, user_message_uuid=n.claude_prompt_uuid))
        self.assertEqual(n.output.error_code, "quota_exhausted")
        for changes in (dict(user_message_uuid="old"), dict(is_error=False), dict(terminal_reason="aborted_streaming")):
            n = self.native("claude-code")
            self.feed(n, rejected, {**result, **changes})
            n.eof()
            self.assertIsNone(n.output.error_code)
        n = self.native("claude-code")
        self.feed(n, rejected, self.assistant, {"type": "system", "subtype": "api_retry", "session_id": "s"})
        n.eof()
        self.assertIsNone(n.output.error_code)

    def test_common_acp_only_accepts_a_current_response_with_quota_evidence(self):
        for provider in ("cursor", "copilot", "codebuddy", "hermes", "nanobot", "dsh", "grok", "kimi", "antigravity", "jiuwen"):
            with self.subTest(provider=provider):
                n = self.native(provider)
                error = {"code": -32003, "message": "Quota exceeded", "data": {"poolId": "plan", "meterId": "weekly"}}
                self.feed(n, {"id": 99, "error": error})
                self.assertFalse(n.turn_done.is_set())
                self.feed(n, {"id": 1, "error": error})
                self.assertTrue(n.turn_done.is_set())
                self.assertEqual(n.output.error_code, "quota_exhausted")

    def test_acp_colliding_codes_and_unrelated_rpc_remain_errors(self):
        for provider, error in (
            ("kimi", {"code": -32003, "data": None, "message": "API Error 401"}),
            ("grok", {"code": -32003, "data": "API error (status 429): temporarily rate limited", "message": "Rate limited"}),
            ("grok", {"code": -32003, "data": "unexpected prose with subscription:free-usage-exhausted", "message": "Rate limited"}),
            ("cursor", {"code": -32003, "message": "Quota exceeded"}),
            ("cursor", {"code": -32003, "data": {"resetsAt": "invalid"}, "message": "Quota exceeded"}),
            ("hermes", {"code": -32603, "data": {"details": "admitted_turn_failed", "error_surface": {"layer": "provider", "code": "rate_limit"}}}),
            ("opencode", {"code": -32603, "data": {"service": "session", "errorName": "provider.rate-limit", "status": 429}}),
            ("opencode", {"code": -32003, "data": {"service": "session", "willRetry": True}}),
            ("opencode", {"code": -32003, "data": {"sessionId": "old"}}),
        ):
            with self.subTest(provider=provider, error=error):
                n = self.native(provider, **({"native_transport": "acp"} if provider == "opencode" else {}))
                with self.assertRaises(SwarmError):
                    self.feed(n, {"id": 1, "error": error})
                self.assertIsNone(n.output.error_code)
        n = self.native("cursor")
        n.adapter.quota_advertised = True
        n.request("session/set_config_option", {}, self.fail)
        with self.assertRaises(SwarmError):
            self.feed(n, {"id": 2, "error": {"code": -32003}})
        self.assertIsNone(n.output.error_code)
        self.feed(n, {"id": 1, "error": {"code": -32003}})
        self.assertEqual(n.output.error_code, "quota_exhausted")

    def test_open_code_checks_http_reply_identity_and_terminal_error(self):
        quota = {"name": "APIError", "data": {"isRetryable": False, "statusCode": 429,
                                             "responseBody": '{"error":{"code":"insufficient_quota"}}'}}
        for other_info, allowed in (({}, True), ({"role": "user"}, False), ({"sessionID": None}, False),
                                    ({"sessionID": "old"}, False), ({"error": {"name": "APIError", "data": {"message": "quota exhausted"}}}, False),
                                    ({"error": dict(quota, data=dict(quota["data"], isRetryable=True))}, False)):
            n = self.native("opencode", start=False)
            n.ready = True
            with patch.object(n, "http", return_value={"info": {"sessionID": "s", "role": "assistant", "error": quota, **other_info}}):
                n.opencode_prompt("work")
            self.assertEqual(n.output.error_code == "quota_exhausted", allowed)

    def test_open_code_checkpoint_keeps_prior_rounds_of_current_prompt_only(self):
        n = self.native("opencode", start=False)
        n.ready = True
        n.checkpoint = Checkpoint(n.task)

        def response(*_):
            for parent, message, path in (("old", "previous", "stale.txt"), ("user", "prior-round", "changed.txt")):
                info = {"sessionID": "s", "role": "assistant", "id": message, "parentID": parent}
                part = {"sessionID": "s", "messageID": message, "type": "tool", "tool": "write", "id": message,
                        "state": {"status": "completed", "input": {"filePath": path, "content": "PRIVATE"}}}
                n.opencode_event({"type": "message.updated", "properties": {"sessionID": "s", "info": info}})
                n.opencode_event({"type": "message.part.updated", "properties": {"sessionID": "s", "part": part}})
            return {"info": {"sessionID": "s", "parentID": "user", "id": "failed", "role": "assistant", "error":
                    {"name": "APIError", "data": {"isRetryable": False, "responseBody": '{"error":{"type":"usage_limit_reached"}}'}}}}

        with patch.object(n, "http", side_effect=response):
            n.opencode_prompt("current work")
        self.assertEqual(n.output.error_code, "quota_exhausted")
        self.assertEqual(n.checkpoint.snapshot()["steps"], [{"action": "edit", "status": "completed", "files": ["changed.txt"]}])

    def test_jiuwen_team_gateway_requires_a_current_leader_failure(self):
        error = {"event": "chat.error", "payload": {"event_type": "chat.error", "session_id": "s", "role": "leader", "code": "quota_exhausted"}}
        open_task = {"event": "team.task", "payload": {"session_id": "s", "event_type": "team.task",
                     "event": {"task_id": "running", "status": "in_progress"}}}
        finished = {"event": "chat.processing_status", "payload": {"session_id": "s", "is_processing": False}}
        modules = {"websockets": SimpleNamespace(), "websockets.exceptions": SimpleNamespace(ConnectionClosed=EOFError)}
        for fields, prefix, expected in (({}, [], QuotaStop), ({"role": "teammate"}, [], RuntimeError),
                                          ({"code": "rate_limited"}, [], RuntimeError), ({}, [open_task], RuntimeError),
                                          ({"session_id": "other"}, [], None)):
            with self.subTest(fields=fields, open_task=bool(prefix)):
                turn = GatewayTurn(SimpleNamespace(session="s", update=lambda value: None), "work")
                frames = iter([*prefix, dict(error, payload={**error["payload"], **fields}), finished])
                turn.socket = SimpleNamespace(recv=lambda **_: json.dumps(next(frames)))
                with patch.dict(sys.modules, modules):
                    if expected:
                        with self.assertRaises(expected) as failure:
                            turn.listen()
                        self.assertIs(type(failure.exception), expected)
                    else:
                        self.assertEqual(turn.listen(), "end_turn")

    def test_muse_requires_a_failed_terminal_with_structured_quota(self):
        quota = {"kind": "modelError", "message": "quota exhausted", "retryable": False,
                 "quota": {"limitKind": "tierLimit", "resetsAtMs": 1900000000000}}
        for changes, allowed in (({}, True), ({"terminal": "cancelled"}, False), ({"turnId": "prev"}, False),
                                 ({"sessionId": "old"}, False), ({"error": dict(quota, kind="authRequired")}, False),
                                 ({"error": dict(quota, quota=None)}, False), ({"error": dict(quota, retryable=True)}, False)):
            n = self.native("muse")
            n.adapter.accepting = True
            turn = n.adapter.prompt_command
            self.feed(n, {"id": 1, "result": {"commandId": turn, "turnId": turn}},
                      {"method": "turn/retryScheduled", "params": {"sessionId": "s", "turnId": turn, "error": quota}})
            self.assertIsNone(n.output.error_code)
            self.feed(n, {"method": "turn/completed", "params": {"sessionId": "s", "turnId": turn, "terminal": "failed", "error": quota, **changes}})
            self.assertEqual(n.output.error_code == "quota_exhausted", allowed)

    def test_muse_preserves_failure_when_its_fresh_usage_contradicts_the_quota_stop(self):
        now = time.time_ns() // 1_000_000
        reset = now + 60_000
        quota = {"kind": "modelError", "message": "quota exhausted", "retryable": False,
                 "quota": {"limitKind": "tierLimit", "resetsAtMs": reset}}
        for age, used, allowed in ((1_000, 20, False), (1_000, 100, True), (700_000, 20, True)):
            n = self.native("muse")
            n.adapter.accepting = True
            turn = n.adapter.prompt_command
            observation = {"observedAtMs": now - age, "window": {"usedPercent": used, "resetsAtMs": reset},
                           "weekly": {"usedPercent": 45, "resetsAtMs": now + 90_000}}
            self.feed(n, {"id": 1, "result": {"commandId": turn, "turnId": turn}},
                      {"method": "usage/changed", "params": observation},
                      {"method": "turn/completed", "params": {"sessionId": "s", "turnId": turn, "terminal": "failed", "error": quota}})
            self.assertEqual(n.output.error_code == "quota_exhausted", allowed)


class NativeQuotaRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.records = Records(self.root / "state")
        self.calls = []

    def tearDown(self):
        for call in self.calls:
            path = self.records.call(call["call_id"])
            if not (path / "result.json").exists():
                engine.cancel(self.records, call["call_id"])
        deadline = time.monotonic() + 12
        while any(platform.running(read_json(self.records.call(call["call_id"]) / "handle.json")) for call in self.calls):
            self.assertLess(time.monotonic(), deadline, "Offline native fixture did not exit")
            time.sleep(0.01)
        cleanup_temporary(self.temp, deadline)

    def run_fixture(self, provider, mode="quota", transport=None):
        fixture = Path(__file__).resolve().parent / "fixtures" / "quota_peer.py"
        options = {"command": [sys.executable, str(fixture), provider]}
        if transport:
            options["transport"] = transport
        if provider == "jiuwen":
            options["python"] = [sys.executable]
        write_json(self.records.home / "config.json", {"providers": {provider: options}})
        call = engine.start_call(self.records, provider, mode, self.root, return_mode="wait")
        self.calls.append(call)
        deadline = time.monotonic() + 16
        path = self.records.call(call["call_id"])
        while not (path / "result.json").exists():
            self.assertLess(time.monotonic(), deadline, f"Offline worker {provider} did not write a result")
            time.sleep(0.02)
        return next(value for value in engine.wait(self.records, [call["call_id"]], controller=call["controller_id"])
                    if value.get("outcome"))

    def test_native_paths_persist_checkpoints_without_trace_capture(self):
        for provider, transport in (("cursor", None), ("hermes", None), ("grok", None), ("muse", None),
                                    ("opencode", "acp"), ("opencode", "http"), ("jiuwen", None)):
            with self.subTest(provider=provider, transport=transport):
                result = self.run_fixture(provider, transport=transport)
                self.assertEqual(result["outcome"], "failed", result)
                self.assertEqual(result.get("error_code"), "quota_exhausted", result)
                self.assertEqual(result.get("checkpoint"), {"steps": [{"action": "edit", "status": "completed", "files": ["part.txt"]}], "plan": []})

    def test_http_and_jiuwen_transient_errors_never_create_checkpoints(self):
        for provider, transport in (("opencode", "http"), ("jiuwen", None), ("grok", None)):
            with self.subTest(provider=provider):
                result = self.run_fixture(provider, "transient", transport)
                self.assertEqual(result["outcome"], "failed", result)
                self.assertNotEqual(result.get("error_code"), "quota_exhausted", result)
                self.assertNotIn("checkpoint", result)
