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

from autoswarm import platform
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
        config = self.records.config()
        config["providers"][source]["command"].extend(args)
        write_json(self.records.home / "config.json", config)
        old = self.source(source, REQUEST)
        if "quota-hold-stdout" in args:
            pid = int((self.root / "quota-survivor.pid").read_text(encoding="ascii"))
            self.assertIsNotNone(platform.identity(pid), "the runner waited for the pipe to close")
        self.assertEqual(old["outcome"], "failed", old)
        self.assertEqual(old.get("error_code"), "quota_exhausted", old)
        controller = ["--controller", old["controller_id"]]
        handoff = [*controller, "handoff", old["call_id"]]
        brief = self.cli(*handoff)["brief"]
        self.assertIn(REQUEST, brief)
        self.assertIn("progress.txt", brief)
        self.assertEqual(old["checkpoint"]["steps"][0]["status"], "completed")
        if "quota-eof" in args:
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
        self.check_handoff("codex", "claude-code", "quota-eof")

    def test_claude_killed_before_result(self):
        self.check_handoff("claude-code", "codex", "quota-eof")

    def test_codex_with_inherited_stdout(self):
        self.check_handoff("codex", "claude-code", "quota-eof", "quota-hold-stdout")

    def test_claude_with_inherited_stdout(self):
        self.check_handoff("claude-code", "codex", "quota-eof", "quota-hold-stdout")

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

    def test_resumed_assignment_cannot_replay_superseded_instructions(self):
        first = self.source("codex", "Publish the release")
        ctx = ["--controller", first["controller_id"]]
        changed = self.cli(*ctx, "resume", first["call_id"], "Keep it private. Only update tests.")
        last = self.cli(*ctx, "resume", changed["call_id"], "--background", REQUEST)
        stopped, = self.cli(*ctx, "wait", last["call_id"], "--call-events-only")
        self.assertEqual(stopped["error_code"], "quota_exhausted")
        cmd = [*ctx, "handoff", stopped["call_id"]]
        preview = self.cli(*cmd)
        self.assertIn("checkpoint", preview)
        self.assertNotIn("Publish", str(preview))
        self.assertEqual(self.cli(*cmd, "--agent", "claude-code", error=True)["code"], "assignment_changed")

    def test_parent_correction_is_checked_even_after_failed_delivery(self):
        old = self.source("codex", REQUEST)
        ctx = ["--controller", old["controller_id"]]
        update = self.cli(*ctx, "send", old["call_id"], "Stop editing and report only.")
        self.assertEqual(update["delivery"]["state"], "needs_attention")
        error = self.cli(*ctx, "handoff", old["call_id"], "--agent", "claude-code", error=True)
        self.assertEqual(error["code"], "assignment_changed")
        self.assertEqual(len(list(self.records.calls())), 1)

    def test_custom_tool_restrictions_are_not_dropped(self):
        old = self.source("claude-code", REQUEST, "--provider-arg=--disallowedTools=Edit,Write,Bash")
        error = self.cli("--controller", old["controller_id"], "handoff", old["call_id"],
                         "--agent", "codex", error=True)
        self.assertEqual(error["code"], "unsupported_permission")
        self.assertEqual(len(list(self.records.calls())), 1)

    def test_read_only_handoff_requires_a_supported_target(self):
        old = self.source("codex", REQUEST, "--provider-arg=--sandbox=read-only")
        ctx = ["--controller", old["controller_id"]]
        cmd = [*ctx, "handoff", old["call_id"], "--agent"]
        config = self.records.config()
        config["providers"]["cursor"] = {"command": [sys.executable, str(FIXTURE), "cursor", "no-modes"]}
        write_json(self.records.home / "config.json", config)
        self.assertEqual(self.cli(*cmd, "cursor", error=True)["code"], "unsupported_permission")
        config["providers"]["claude-code"]["args"] = ["--dangerously-skip-permissions"]
        write_json(self.records.home / "config.json", config)
        self.assertEqual(self.cli(*cmd, "claude-code", error=True)["code"], "unsupported_permission")
        del config["providers"]["claude-code"]["args"]
        write_json(self.records.home / "config.json", config)
        new = self.cli(*cmd, "claude-code")
        self.assertEqual(self.cli(*ctx, "wait", new["call_id"], "--call-events-only")[0]["outcome"], "completed")
        task = self.records.require(new["call_id"])[1]
        self.assertEqual(task["command"][-2:], ["--permission-mode", "plan"])

    def test_native_answer_or_cancellation_requires_review(self):
        old = self.source("claude-code", REQUEST)
        cmd = ["--controller", old["controller_id"], "handoff", old["call_id"]]
        decision = self.records.call(old["call_id"]) / "approvals/approval_test/decision.json"
        for response in ({"answers": {"Target?": "Private only"}}, {"action": "cancel"}):
            write_json(decision, {"response": response, "actor": "user"})
            preview = self.cli(*cmd)
            self.assertIn("review_required", preview)
            self.assertNotIn("Private only", str(preview))
            self.assertEqual(self.cli(*cmd, "--agent", "codex", error=True)["code"], "assignment_changed")

    def failed_auth(self):
        trace = self.root / "antigravity.jsonl"
        config = self.records.config()
        config["providers"]["antigravity"] = {
            "command": [sys.executable, str(FIXTURE), "antigravity", "auth-required", f"--selection-trace={trace}"]
        }
        write_json(self.records.home / "config.json", config)
        old = self.source("codex", REQUEST)
        ctx = ["--controller", old["controller_id"]]
        cmd = [*ctx, "handoff", old["call_id"]]
        brief = self.cli(*cmd)["brief"]
        failed_id = self.cli(*cmd, "--agent", "antigravity")["call_id"]
        failed, = self.cli(*ctx, "wait", failed_id, "--call-events-only")
        self.assertEqual(failed["outcome"], "failed", failed)
        self.assertEqual(failed["error_code"], "native_auth_required")
        self.assertEqual(failed["diagnostics"]["phase"], "session")
        methods = [json.loads(line).get("method") for line in trace.read_text(encoding="utf-8").splitlines()]
        self.assertNotIn("session/prompt", methods)
        return ctx, cmd, brief, failed

    def test_parent_correction_to_failed_replacement_requires_review(self):
        ctx, cmd, _, failed = self.failed_auth()
        self.cli(*ctx, "send", failed["call_id"], "Wait until I confirm.")
        self.assertIn("review_required", self.cli(*cmd))
        self.assertEqual(self.cli(*cmd, "--agent", "claude-code", error=True)["code"], "assignment_changed")

    def test_auth_failure_before_prompt_allows_one_new_replacement(self):
        ctx, cmd, brief, failed = self.failed_auth()
        failed_id = failed["call_id"]
        self.assertEqual(self.cli(*cmd).get("brief"), brief)
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(lambda _: self.cli(*cmd, "--agent", "claude-code"), range(2))
        new_id = a["call_id"]
        self.assertNotEqual(new_id, failed_id)
        self.assertEqual(b["call_id"], new_id)
        self.assertEqual(sum(bool(i.get("already_started")) for i in (a, b)), 1)
        result, = self.cli(*ctx, "wait", new_id, "--call-events-only")
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(result["handoff_from"], failed["handoff_from"])
        self.assertEqual(self.cli("inspect", failed["handoff_from"])["handoff_to"], new_id)
        self.assertEqual(self.cli("inspect", failed_id)["result"], failed)
        self.assertEqual(len(list(self.records.calls())), 3)

    def test_failure_after_accepting_prompt_does_not_allow_replacement(self):
        # Exit after reading the prompt, before returning a native session ID.
        peer = """import json, sys
request = json.loads(sys.stdin.readline())
print(json.dumps({"type": "control_response", "response": {
    "request_id": request["request_id"], "subtype": "success"
}}), flush=True)
raise SystemExit(23 if json.loads(sys.stdin.readline())["type"] == "user" else 24)
"""
        config = self.records.config()
        config["providers"]["claude-code"]["command"] = [sys.executable, "-c", peer]
        write_json(self.records.home / "config.json", config)
        old = self.source("codex", REQUEST)
        ctx = ["--controller", old["controller_id"]]
        cmd = [*ctx, "handoff", old["call_id"]]
        failed_id = self.cli(*cmd, "--agent", "claude-code")["call_id"]
        failed, = self.cli(*ctx, "wait", failed_id, "--call-events-only")
        self.assertEqual(failed["outcome"], "failed", failed)
        self.assertEqual(failed["exit_code"], 23)
        self.assertIsNone(failed["native_session_id"])
        self.assertEqual(self.cli(*cmd, "--agent", "codex")["call_id"], failed_id)
        self.assertEqual(len(list(self.records.calls())), 2)
