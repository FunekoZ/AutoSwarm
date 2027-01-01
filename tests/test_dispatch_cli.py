"""Exercise role dispatch through the CLI and an offline native provider."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from autoswarm import cli, engine, platform
from autoswarm.records import Records, SwarmError, read_json, write_json

if __package__:
    from .autoswarm_test_support import cleanup_temporary
else:
    from autoswarm_test_support import cleanup_temporary


FIXTURE = Path(__file__).parent.resolve() / "fixtures/provider.py"


def snapshot(left):
    return {"codex": {"models": ["gpt-6.2-sol"], "pools": {"codex": {
        "five_hour": {"left": left, "reset": int(time.time()) + 3600},
        "weekly": None, "stale": False,
    }}, "error": ""}}


class DispatchCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.trace = self.root / "native.jsonl"
        self.records = Records(self.root / "state")
        self.config_path = self.records.home / "config.json"
        self.config = {
            "providers": {"codex": {
                "command": [sys.executable, str(FIXTURE), "codex"],
                "args": ["--selection-trace=" + str(self.trace)],
            }},
            "dispatch": {
                "ask_first": "Ask before paying for a call.",
                "tools": {"codex": {"enabled": True, "name": "", "billing": "plan", "models_off": []}},
                "limits": {"codex": {"stop_5h": 1, "stop_weekly": 1}},
                "roles": [
                    {"id": "ordinary", "name": "Ordinary", "what": "Handle routine work.",
                     "models": [{"tool": "codex", "family": "sol", "effort": "high"}],
                     "pick": "order", "fallback": "ask"},
                    {"id": "secretary", "name": "Secretary", "what": "Coordinate the assignment.",
                     "models": [{"tool": "lead"}], "pick": "order", "fallback": "lead"},
                ],
            },
        }
        write_json(self.config_path, self.config)

    def tearDown(self):
        calls = list(self.records.calls())
        for _, task in calls:
            engine.cancel(self.records, task["call_id"])
        deadline = time.monotonic() + 10
        while any(platform.running(read_json(path / "handle.json")) for path, _ in calls) and time.monotonic() < deadline:
            time.sleep(.01)
        cleanup_temporary(self.temporary, deadline)

    def dispatch(self, *args):
        return cli.dispatch(cli.parse_args(list(args)), self.records)

    def run_role(self, role="ordinary", *extra):
        return self.dispatch("run", "--role", role, "--background", "--no-parent", "--cwd", str(self.root), *extra, "role assignment")

    def assert_no_call(self):
        self.assertEqual(list(self.records.calls()), [])
        self.assertFalse(self.trace.exists())

    def test_role_dispatch_passes_native_selection_and_returns_result(self):
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            roles = self.dispatch("roles")["roles"]
            self.assertEqual([role["id"] for role in roles], ["ordinary", "secretary"])
            call = self.run_role()
        expected = {"model": "gpt-6.2-sol", "effort": "high"}
        self.assertEqual(call["provider"], "codex")
        self.assertEqual(call["requested_selection"], expected)
        call_id = call["call_id"]
        result, = self.dispatch("wait", call_id, "--call-events-only")
        self.assertEqual(result["outcome"], "completed", result)
        self.assertIn("role assignment", result["content"])
        self.assertEqual(self.dispatch("inspect", call_id)["role"], "ordinary")
        self.assertEqual([task["call_id"] for _, task in self.records.calls()], [call_id])
        events = [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]
        turn, = [event["params"] for event in events if event.get("method") == "turn/start"]
        self.assertEqual({key: turn[key] for key in expected}, expected)

    def test_run_rechecks_quota_after_preview_and_exhaustion_leaves_no_call(self):
        with patch("autoswarm.dispatch_inputs.read", side_effect=[snapshot(53), snapshot(0)]) as read:
            preview = self.dispatch("preview", "--role", "ordinary")
            self.assertEqual(preview["decision"], "external")
            self.assertNotIn("call_id", preview)
            self.assert_no_call()
            result = self.run_role()
        self.assertEqual(read.call_count, 2)
        self.assertEqual(result["decision"], "ask")
        self.assertNotIn("call_id", result)
        self.assert_no_call()

    def test_lead_and_metered_choices_do_not_start_a_call(self):
        self.config["dispatch"]["tools"]["codex"]["billing"] = "metered"
        write_json(self.config_path, self.config)
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            for role, decision in (("secretary", "lead"), ("ordinary", "ask")):
                with self.subTest(role=role):
                    for result in (self.dispatch("preview", "--role", role), self.run_role(role)):
                        self.assertEqual(result["decision"], decision)
                        self.assertNotIn("call_id", result)
                    self.assert_no_call()

    def test_conflicting_selection_flags_are_rejected_before_start(self):
        with patch("autoswarm.dispatch_inputs.read") as read:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as rejected:
                self.run_role("ordinary", "--agent", "codex")
            self.assertEqual(rejected.exception.code, 2)
            for flag, value in (("--model", "other"), ("--effort", "xhigh"), ("--provider-arg", "selection-catalog")):
                with self.subTest(flag=flag):
                    with self.assertRaises(SwarmError) as rejected:
                        self.run_role("ordinary", flag, value)
                    self.assertEqual(rejected.exception.code, "invalid_selection")
        read.assert_not_called()
        self.assert_no_call()
