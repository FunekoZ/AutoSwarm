"""Quota failures require explicit, current native events, even at EOF."""
import io
import json
import tempfile
import unittest
from types import SimpleNamespace

from autoswarm.native import Native, Output
from autoswarm.records import Records


class QuotaSignalTests(unittest.TestCase):
    def native(self, provider):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        task = {"provider": provider, "call_id": "call_a"}
        native = Native(Records(home.name), task, SimpleNamespace(stdin=io.BytesIO()), Output(session_id="s"), lambda _: None)
        self.addCleanup(native.close)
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
