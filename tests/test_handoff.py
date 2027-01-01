"""Exercise the CLI and detached runners with local protocol peers only."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from autoswarm.handoff import Checkpoint, _access
from autoswarm.records import Records, SwarmError, write_json

if __package__:
    from .autoswarm_test_support import cleanup_temporary
else:
    from autoswarm_test_support import cleanup_temporary


FIXTURE = Path(__file__).parent / "fixtures/provider.py"
REQUEST = "fixture:quota-after-write"


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(lambda: cleanup_temporary(tmp, time.monotonic() + 10))
        self.root = Path(tmp.name).resolve()
        self.records = Records(self.root / "state")
        providers = {name: {"command": [sys.executable, str(FIXTURE), name]} for name in ("codex", "claude-code")}
        write_json(self.records.home / "config.json", {"providers": providers})
        self.env = os.environ.copy()
        for key in ("AUTOSWARM_PARENT", "AUTOSWARM_CALL_ID", "CODEX_THREAD_ID"):
            self.env.pop(key, None)

    def cli(self, *args, error=False):
        response = subprocess.run([sys.executable, "-m", "autoswarm", "--home", str(self.records.home), *args],
                                  env=self.env, capture_output=True, encoding="utf-8", timeout=35)
        self.assertEqual(response.returncode, 1 if error else 0, response.stdout + response.stderr)
        return json.loads(response.stdout)["error" if error else "data"]

    def source(self, provider, prompt, *args):
        data = self.cli("run", "--agent", provider, "--cwd", str(self.root), *args, prompt)
        # A failed worker can also send its controller a diagnostic.
        return next(event for event in data if "outcome" in event) if isinstance(data, list) else data

    def check_handoff(self, source, target, *args):
        old = self.source(source, REQUEST, *args)
        self.assertEqual(old["outcome"], "failed", old)
        self.assertEqual(old.get("error_code"), "quota_exhausted", old)
        controller = ["--controller", old["controller_id"]]
        handoff = [*controller, "handoff", old["call_id"]]
        brief = self.cli(*handoff)["brief"]
        self.assertIn(REQUEST, brief)
        self.assertIn("progress.txt", brief)
        self.assertEqual(old["checkpoint"]["steps"][0]["status"], "completed")
        if "--provider-arg=quota-eof" in args:
            self.assertEqual(old["exit_code"], 1)
            if source == "codex":
                self.assertIn("unconfirmed", brief)
                self.assertIn("Verify the work", brief)
        self.assertNotIn("PRIVATE_", brief)
        self.assertEqual(len(list(self.records.calls())), 1)

        new_id = self.cli(*handoff, "--agent", target)["call_id"]
        self.assertNotEqual(new_id, old["call_id"])
        result, = self.cli(*controller, "wait", new_id, "--call-events-only")
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(result["provider"], target)
        self.assertEqual(result["handoff_from"], old["call_id"])
        self.assertEqual(self.cli("inspect", old["call_id"])["handoff_to"], new_id)
        _, task = self.records.require(new_id)
        self.assertIsNone(task["native_session_id"])
        self.assertEqual(task["prompt"], brief)
        self.assertEqual(self.cli(*handoff, "--agent", target)["call_id"], new_id)
        self.assertEqual(len(list(self.records.calls())), 2)
        self.assertEqual((self.root / "progress.txt").read_text(encoding="utf-8"), "first step\nchecked\n")

    def test_codex_to_claude_after_file_change(self):
        self.check_handoff("codex", "claude-code")

    def test_claude_to_codex_after_write_result(self):
        self.check_handoff("claude-code", "codex")

    def test_codex_killed_before_final_turn(self):
        self.check_handoff("codex", "claude-code", "--provider-arg=quota-eof")

    def test_claude_killed_before_result(self):
        self.check_handoff("claude-code", "codex", "--provider-arg=quota-eof")

    def test_simultaneous_requests_get_one_replacement_and_retire_the_source(self):
        old = self.source("codex", REQUEST)
        ctx = ["--controller", old["controller_id"]]
        cmd = [*ctx, "handoff", old["call_id"], "--agent", "claude-code"]
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(lambda _: self.cli(*cmd), range(2))
        self.assertEqual(a["call_id"], b["call_id"])
        self.assertEqual(sum(bool(i.get("already_started")) for i in (a, b)), 1)
        self.assertEqual(self.cli(*ctx, "wait", a["call_id"], "--call-events-only")[0]["outcome"], "completed")
        self.assertEqual(self.cli(*ctx, "resume", old["call_id"], "continue", error=True)["code"], "handed_off")
        self.assertEqual(len(list(self.records.calls())), 2)

    def test_wrong_controller_and_cancelled_or_denied_work_are_blocked(self):
        old = self.source("codex", REQUEST)
        other = self.source("codex", "something else")
        directory = self.records.call(old["call_id"])
        cmd = ["handoff", old["call_id"], "--agent", "claude-code"]
        def blocked(owner, code):
            self.assertEqual(self.cli("--controller", owner, *cmd, error=True)["code"], code)
        blocked(other["controller_id"], "not_owner")
        write_json(directory / "approvals/approval_test/decision.json", {"decision": "deny"})
        blocked(old["controller_id"], "approval_denied")
        write_json(directory / "cancel.json", {"call_id": old["call_id"]})
        blocked(old["controller_id"], "not_quota_exhausted")
        self.assertEqual(len(list(self.records.calls())), 2)

    def test_read_only_constraints_cannot_silently_disappear(self):
        self.assertEqual(_access({"command": ["--permission-mode=plan"]}, "codex")["permission"], "read-only")
        self.assertEqual(_access({"native_options": {"sandbox": "read-only"}}, "claude-code")["permission"], "plan")
        with self.assertRaises(SwarmError):
            _access({"permission": "read-only"}, "opencode")

    def test_checkpoint_tracks_only_scoped_operations(self):
        tracker = Checkpoint({"workspace": str(self.root), "provider": "claude-code"})
        def event(block):
            tracker.observe({"session_id": "s", "message": {"content": [block]}}, "s", None)
        for i in range(16):
            event({"type": "tool_use", "name": "Edit", "id": str(i), "input": {"file_path": f"{i}.txt"}})
        event({"type": "tool_result", "tool_use_id": "14", "is_error": True, "content": "PRIVATE_LOG"})
        event({"type": "tool_use", "id": "file", "name": "Write", "input": {"file_path": "../PRIVATE_FILE"}})
        saved = tracker.snapshot()
        self.assertEqual(len(saved["steps"]), 12)
        self.assertNotIn("PRIVATE", str(saved))
        self.assertEqual(saved["steps"][-3]["status"], "failed")
        self.assertEqual(saved["steps"][-2]["status"], "unconfirmed")

    def test_ordinary_failure_and_quota_text_do_not_allow_handoff(self):
        for prompt, outcome in (("fail", "failed"), ("usageLimitExceeded", "completed")):
            with self.subTest(prompt=prompt):
                old = self.source("codex", prompt)
                self.assertEqual(old["outcome"], outcome)
                error = self.cli("--controller", old["controller_id"], "handoff", old["call_id"],
                                 "--agent", "claude-code", error=True)
                self.assertEqual(error["code"], "not_quota_exhausted")
        self.assertEqual(len(list(self.records.calls())), 2)
