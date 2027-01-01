"""Synthetic ACP peers only. No assumption that a particular agy build forwards ErrorInfo."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from autoswarm.handoff import Checkpoint
from autoswarm.native import Native, Output
from autoswarm.records import Records, SwarmError


class AntigravityTests(unittest.TestCase):
    def native(self, provider="antigravity", *, prompt=True):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        task = {"provider": provider, "call_id": "call_a", "workspace": str(Path(home.name).resolve())}
        n = Native(Records(home.name), task, SimpleNamespace(stdin=io.BytesIO()), Output(session_id="s"), lambda _: None)
        self.addCleanup(n.close)
        n.checkpoint = Checkpoint(task)
        n.adapter.accepting = True
        if prompt:
            n.continue_turn("work")
        return n

    def failure(self, n, data, *, code=-32603, request=1, **fields):
        error = {"code": code, "message": "QUOTA_EXHAUSTED", "data": data}
        n.feed(json.dumps({"jsonrpc": "2.0", "id": request, "error": error, **fields}))

    def update(self, n, update_type, session="s", **values):
        n.feed(json.dumps({"method": "session/update", "params": {
            "sessionId": session, "update": {"sessionUpdate": update_type, **values}}}))

    def test_explicit_quota_on_current_prompt(self):
        info = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "QUOTA_EXHAUSTED"}
        for data in [{"reason": "usage_limit_reached"}, {"details": [info]}, {"reason": "MODEL_QUOTA_EXHAUSTED"}]:
            n = self.native()
            self.failure(n, data, request=99)
            self.assertFalse(n.turn_done.is_set())
            self.failure(n, data)
            self.assertEqual(n.output.error_code, "quota_exhausted")
            self.assertTrue(n.turn_done.is_set())
            n.continue_turn("next")
            self.failure(n, data)  # Duplicate response to the previous prompt.
            self.assertFalse(n.turn_done.is_set())
            self.assertIsNone(n.output.error_code)

    def test_generic_rpc_failures_and_auth_are_preserved(self):
        quota = {"reason": "QUOTA_EXHAUSTED"}
        rate_limit = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "RATE_LIMIT_EXCEEDED"}
        for data, code in [(None, 429), ("QUOTA_EXHAUSTED", -32603), ({"reason": "RATE_LIMIT_EXCEEDED"}, 429),
                           ({"reason": "RESOURCE_EXHAUSTED"}, 429), ({"details": [quota]}, -32603),
                           (dict(quota, details=[rate_limit]), 429), (dict(quota, category="auth"), -32603),
                           ({"rawOutput": quota}, -32603), (dict(quota, sessionId="old"), -32603),
                           (dict(quota, willRetry=True), -32603), (dict(quota, category="auth"), -32000)]:
            with self.subTest(data=data):
                n = self.native()
                with self.assertRaises(SwarmError) as failure:
                    self.failure(n, data, code=code)
                self.assertEqual(failure.exception.code, "native_auth_required" if code == -32000 else "native_rpc_error")
                self.assertIsNone(n.output.error_code)

    def test_no_quota_on_setup_other_agent_or_interrupted_prompt(self):
        setup = self.native(prompt=False)
        setup.request("session/new", {}, setup.adapter.started)
        interrupted = self.native()
        interrupted.adapter.interrupt()
        approval = self.native()
        approval.adapter.permissions.add("approval")
        message = self.native()
        message.task["message_only"] = True
        for n in [setup, self.native("kimi"), interrupted, approval, message]:
            with self.assertRaises(SwarmError) as failure:
                self.failure(n, {"reason": "QUOTA_EXHAUSTED"})
            self.assertEqual(failure.exception.code, "native_rpc_error")

    def test_checkpoint_is_scoped_to_prompt_and_only_keeps_plan_status_and_paths(self):
        n = self.native(prompt=False)
        self.update(n, "tool_call", toolCallId="old", kind="edit")
        n.continue_turn("work")
        self.update(n, "tool_call", session="other", toolCallId="other", kind="edit")
        self.update(n, "plan", entries=[{"content": "Check changes", "status": "pending", "note": "PRIVATE"}])
        locations = [{"path": str(n.checkpoint.workspace / "progress.txt")}, {"path": "../PRIVATE"}]
        self.update(n, "tool_call", toolCallId="t", title="PRIVATE", rawInput={"command": "PRIVATE"},
                    locations=locations, kind="edit")
        self.update(n, "tool_call_update", toolCallId="t", status="completed", content=["PRIVATE"],
                    rawOutput={"reason": "QUOTA_EXHAUSTED"})
        self.update(n, "agent_message_chunk", content={"type": "text", "text": "QUOTA_EXHAUSTED"})
        n.feed(json.dumps({"id": 1, "result": {"stopReason": "end_turn"}}))
        self.update(n, "tool_call_update", toolCallId="t", status="failed")
        self.assertIsNone(n.output.error_code)
        self.assertEqual(n.checkpoint.snapshot(), {
            "steps": [{"action": "edit", "status": "completed", "files": ["progress.txt"]}],
            "plan": [{"step": "Check changes", "status": "pending"}]})
