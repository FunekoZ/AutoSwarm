"""Exercise role handoff through the CLI and detached offline providers."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from autoswarm import cli, engine, platform
from autoswarm.records import Records, SwarmError, read_json, write_json

if __package__:
    from .autoswarm_test_support import cleanup_temporary
else:
    from autoswarm_test_support import cleanup_temporary


FIXTURE = Path(__file__).parent.resolve() / "fixtures/provider.py"
REQUEST = "fixture:quota-after-write"
REPLACEMENT = {"model": "fixture-opus", "effort": "xhigh"}
GEMINI = "gemini-4-neon-xhigh"
THIRD_PARTY = "claude-opus-5-high"


def snapshot(claude_left=60):
    reset = int(time.time()) + 3600
    return {tool: {"models": [model], "pools": {tool: {
        "five_hour": {"left": left, "reset": reset}, "weekly": None, "stale": False,
    }}, "error": ""} for tool, model, left in (
        ("codex", "gpt-6.2-sol", 70), ("claude", REPLACEMENT["model"], claude_left),
    )}


class RoleHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.records = Records(self.root / "state")
        self.config_path = self.records.home / "config.json"
        self.config = {
            "providers": {provider: {"command": [sys.executable, str(FIXTURE), provider]}
                          for provider in ("codex", "claude-code")},
            "dispatch": {
                "tools": {tool: {"enabled": True, "billing": "plan", "models_off": []}
                          for tool in ("codex", "claude")},
                "roles": [{"id": "ordinary", "name": "Ordinary", "pick": "order", "fallback": "ask", "models": [
                    {"tool": "codex", "family": "sol", "effort": "high"},
                    {"tool": "claude", **REPLACEMENT},
                ]}],
            },
        }
        self.config["providers"]["codex"]["args"] = ["--sandbox=read-only"]
        write_json(self.config_path, self.config)
        env = {key: value for key, value in os.environ.items() if not key.startswith("AUTOSWARM_")
               and key not in {"CODEX_THREAD_ID", "CLAUDE_SESSION_ID", "CLAUDECODE", "CODEX_WINDOWS_REGISTERED_CORE"}}
        environment = patch.dict(os.environ, env, clear=True)
        inputs = patch("autoswarm.dispatch_inputs.read", return_value=snapshot())
        environment.start()
        self.read = inputs.start()
        self.addCleanup(inputs.stop)
        self.addCleanup(environment.stop)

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

    def run_role(self, *options):
        return self.dispatch("run", "--role", "ordinary", "--no-parent", "--cwd", str(self.root),
                             "--delegate-approvals", "off", *options, REQUEST)

    def owned(self, source, command, *args):
        return self.dispatch("--controller", source["controller_id"], command, source["call_id"], *args)

    def configure_chain(self, *agy_models, read_only=False):
        # Each CLI reports a healthy quota snapshot even after its native session stops.
        if not read_only:
            self.config["providers"]["codex"].pop("args")
        for provider in ("codex", "claude-code"):
            self.config["providers"][provider]["command"].append("quota-on-handoff")
        if agy_models:
            self.config["providers"]["antigravity"] = {
                "command": [sys.executable, str(FIXTURE), "antigravity", "quota-on-handoff"]}
            settings = self.config["dispatch"]
            settings["tools"]["agy"] = {"enabled": True, "billing": "plan"}
            settings["roles"][0]["models"].extend({"tool": "agy", "model": model} for model in agy_models)
            pool = self.read.return_value["codex"]["pools"]["codex"]
            self.read.return_value["agy"] = {"models": list(agy_models), "pools": {"gemini": pool, "3p": pool}}
        write_json(self.config_path, self.config)

    def assert_chain_brief(self, brief):
        for text in (REQUEST, "Assignment:", "progress.txt", "claude.txt"):
            self.assertEqual(brief.count(text), 1, brief)
        self.assertNotIn("PRIVATE_", brief)

    def assert_takeover(self, receipt):
        self.assertEqual(receipt["outcome"], "completed", receipt)
        original, replacement = receipt["handoff_from"], receipt["call_id"]
        self.assertNotEqual(original, replacement)
        old = self.dispatch("inspect", original)
        new = self.dispatch("inspect", replacement)
        self.assertEqual(old["provider"], "codex")
        self.assertEqual(old["result"]["error_code"], "quota_exhausted")
        self.assertEqual(old["handoff_to"], replacement)
        self.assertEqual(new["handoff_from"], original)
        self.assertEqual(new["provider"], "claude-code")
        self.assertEqual(old["role"], new["role"])
        self.assertEqual(new["role"], "ordinary")
        self.assertEqual(new["workspace"], str(self.root))
        self.assertEqual(new["requested_selection"], REPLACEMENT)
        self.assertFalse(new["delegate_approvals"])
        self.assertEqual(self.records.require(original)[1]["native_options"]["sandbox"], "read-only")
        argv = self.records.require(replacement)[1]["command"]
        for flag, value in (("--permission-mode", "plan"), ("--model", REPLACEMENT["model"]),
                            ("--effort", REPLACEMENT["effort"])):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertEqual({task["call_id"] for _, task in self.records.calls()}, {original, replacement})
        self.assertEqual((self.root / "progress.txt").read_text(encoding="utf-8"), "first step\nchecked\n")

    def test_foreground_role_run_returns_the_replacements_result(self):
        self.assert_takeover(self.run_role())

    def test_foreground_continues_after_two_quota_stops(self):
        self.configure_chain(GEMINI)
        # The CLI subprocess uses the real quota readers, bypassing the in-process mock.
        sample = self.root / "sample.json"
        write_json(sample, {"rate_limits": {
            "five_hour": {"used_percentage": 40, "resets_at": int(time.time()) + 3600}}})
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.root), "AUTOSWARM_CLAUDE_QUOTA_FILE": str(sample)}
        response = subprocess.run(
            [sys.executable, "-m", "autoswarm", "--home", str(self.records.home), "run", "--role", "ordinary",
             "--no-parent", "--cwd", str(self.root), "--delegate-approvals", "off", REQUEST],
            env=env, capture_output=True, encoding="utf-8", timeout=35)
        self.assertEqual(response.returncode, 0, response.stdout + response.stderr)
        final = json.loads(response.stdout)["data"]
        self.assertEqual(final["outcome"], "completed", final)
        self.assertEqual(final["provider"], "antigravity")
        last = self.records.require(final["call_id"])[1]
        self.assertEqual(last["model"], GEMINI)
        self.assertEqual(last["role"], "ordinary")
        self.assertFalse(last["delegate_approvals"])
        self.assert_chain_brief(last["prompt"])
        middle = self.dispatch("inspect", final["handoff_from"])
        self.assertEqual(middle["provider"], "claude-code")
        self.assertEqual(middle["result"]["error_code"], "quota_exhausted")
        self.assertEqual(middle["handoff_to"], final["call_id"])
        self.assertEqual((self.root / "progress.txt").read_text(encoding="utf-8"), "first step\nchecked\n")
        self.assertEqual(len(list(self.records.calls())), 3)

    def test_exhausted_chain_returns_to_lead_without_reusing_an_earlier_pool(self):
        self.configure_chain()
        source = self.run_role("--background")
        stopped, = self.owned(source, "wait")
        self.assertEqual(stopped["provider"], "claude-code")
        self.assertEqual(stopped["error_code"], "quota_exhausted")
        handoff = stopped["handoff"]
        self.assertEqual(handoff["decision"], "lead")
        self.assertTrue(handoff["continue_in_lead"])
        self.assertEqual(set(handoff["exhausted_pools"]), {"codex", "claude"})
        self.assertFalse(handoff["started"])
        self.assertIn("## ordinary ", handoff["instructions"])
        self.assert_chain_brief(handoff["brief"])
        self.assertEqual(self.owned(source, "wait"), [stopped])
        self.assertEqual(len(list(self.records.calls())), 2)

    def test_wait_any_steps_through_separate_antigravity_pools(self):
        self.configure_chain(THIRD_PARTY, GEMINI)
        source = current = self.run_role("--background")
        for count, model in enumerate((REPLACEMENT["model"], THIRD_PARTY, GEMINI), 1):
            stopped, = self.owned(current, "wait", "--peek")
            self.assertEqual(stopped.get("error_code"), "quota_exhausted", stopped)
            self.assertEqual(len(list(self.records.calls())), count)
            started, = self.owned(current, "wait", "--any")
            self.assertEqual(started.get("kind"), "handoff_started", started)
            self.assertEqual(started["handoff_from"], current["call_id"])
            task = self.records.require(started["call_id"])[1]
            self.assertEqual(task["model"], model)
            current = started
        self.assert_chain_brief(task["prompt"])
        self.assertIn("third-party.txt", task["prompt"])
        result, = self.owned(current, "wait")
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.owned(source, "wait"), [result])
        self.assertEqual(len(list(self.records.calls())), 4)

    def test_concurrent_waits_on_different_hops_share_the_final_worker(self):
        self.configure_chain(GEMINI)
        source = self.run_role("--background")
        middle, = self.owned(source, "wait", "--any")
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(lambda call: self.owned(call, "wait"), (source, middle))
        self.assertEqual(first, second)
        result, = first
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(result["handoff_from"], middle["call_id"])
        self.assertEqual(len(list(self.records.calls())), 3)

    def test_correction_to_original_worker_blocks_the_next_handoff(self):
        self.configure_chain(GEMINI)
        source = self.run_role("--background")
        middle, = self.owned(source, "wait", "--any")
        self.owned(middle, "wait", "--peek")

        def amend(config, tools):
            self.assertEqual(tools, ["agy"])
            self.owned(source, "send", "Stop work on the original request.")
            return self.read.return_value

        self.read.side_effect = amend
        stopped, = self.owned(middle, "wait")
        self.assertIn("review_required", stopped["handoff"])
        self.assertNotIn("brief", stopped["handoff"])
        self.assertEqual(len(list(self.records.calls())), 2)

    def test_second_handoff_rechecks_role_and_preserves_read_only_restriction(self):
        self.configure_chain(GEMINI, read_only=True)
        source = self.run_role("--background")
        middle, = self.owned(source, "wait", "--any")
        role = self.config["dispatch"]["roles"][0]
        role["enabled"] = False
        write_json(self.config_path, self.config)
        paused, = self.owned(middle, "wait")
        self.assertEqual(paused["handoff"]["error_code"], "role_disabled")
        self.assertFalse(paused["handoff"]["started"])
        role["enabled"] = True
        write_json(self.config_path, self.config)
        stopped, = self.owned(middle, "wait")
        self.assertEqual(stopped["provider"], "claude-code")
        self.assertEqual(stopped["handoff"]["decision"], "ask")
        self.assertFalse(stopped["handoff"]["started"])
        self.assertIn("unsupported_permission", [c["reason"] for c in stopped["handoff"]["candidates"]])
        self.assertEqual(len(list(self.records.calls())), 2)

    @unittest.skipUnless(os.name == "nt", "Windows npm command shims")
    def test_windows_shim_and_exit_after_quota_signal(self):
        shim = self.root / "codex shim.cmd"
        shim.write_text(f'@echo off\n"{sys.executable}" "{FIXTURE}" codex quota-eof %*\n', encoding="utf-8")
        self.config["providers"]["codex"]["command"] = [str(shim)]
        write_json(self.config_path, self.config)
        self.assert_takeover(self.run_role())

    def test_manual_only_and_explicit_subscription_approval(self):
        self.config["dispatch"]["tools"]["claude"]["billing"] = "metered"
        write_json(self.config_path, self.config)
        source = self.run_role("--background", "--no-auto-handoff")
        events = self.owned(source, "wait")
        self.assertEqual(next(e for e in events if e.get("outcome"))["error_code"], "quota_exhausted")
        self.assertEqual(len(list(self.records.calls())), 1)
        args = ("--agent", "claude-code", "--model", REPLACEMENT["model"], "--effort", REPLACEMENT["effort"])
        with self.assertRaises(SwarmError) as denied:
            self.owned(source, "handoff", *args)
        self.assertEqual(denied.exception.code, "metered")
        new = self.owned(source, "handoff", *args, "--allow-metered")
        result, = self.owned(new, "wait", "--call-events-only")
        self.assert_takeover(result)

    def test_correction_during_quota_read_keeps_checkpoint_for_review(self):
        source = self.run_role("--background")
        self.owned(source, "wait", "--peek")
        def amend(config, tools):
            self.assertEqual(tools, ["claude"])
            self.owned(source, "send", "Do not continue the original request.")
            return snapshot()
        self.read.side_effect = amend
        events = self.owned(source, "wait")
        stopped = next(event for event in events if event.get("outcome"))
        self.assertIn("review_required", stopped["handoff"])
        self.assertNotIn("brief", stopped["handoff"])
        self.assertEqual(len(list(self.records.calls())), 1)

    def test_disabled_or_deleted_role_preserves_checkpoint_until_reenabled(self):
        source = self.run_role("--background")
        saved_role, = self.config["dispatch"]["roles"]
        for edited_role, reason in (
            (dict(saved_role, enabled=False, fallback="lead"), "role_disabled"),
            (dict(saved_role, id="unrelated", name="ordinary"), "unknown_role"),
        ):
            with self.subTest(reason=reason):
                self.config["dispatch"]["roles"] = [edited_role]
                write_json(self.config_path, self.config)
                self.read.reset_mock()
                stopped, = self.owned(source, "wait")
                self.assertEqual(stopped["outcome"], "failed")
                self.assertEqual(stopped["error_code"], "quota_exhausted")
                self.assertIn("checkpoint", stopped)
                self.assertEqual(stopped["handoff"]["error_code"], reason)
                self.assertFalse(stopped["handoff"]["started"])
                self.assertNotIn("handoff_to", self.dispatch("inspect", source["call_id"]))
                self.assertEqual(len(list(self.records.calls())), 1)
                self.read.assert_not_called()
        self.config["dispatch"]["roles"] = [dict(saved_role, enabled=True)]
        write_json(self.config_path, self.config)
        resumed, = self.owned(source, "wait")
        self.assert_takeover(resumed)

    def test_unavailable_replacement_returns_lead_with_the_original_role(self):
        self.config["dispatch"]["roles"][0]["fallback"] = "lead"
        self.config["dispatch"]["tools"]["claude"]["enabled"] = False
        write_json(self.config_path, self.config)
        decision = self.run_role()["handoff"]
        self.assertEqual(decision["decision"], "lead")
        self.assertTrue(decision["fallback"])
        self.assertFalse(decision["started"])
        self.assertIn("## ordinary ", decision["instructions"])
        self.assertIn("progress.txt", decision["brief"])
        self.assertEqual(len(list(self.records.calls())), 1)

    def test_unsafe_target_permissions_cannot_be_activated_by_handoff(self):
        self.config["providers"]["codex"].pop("args")
        self.config["providers"]["claude-code"]["args"] = ["--dangerously-skip-permissions"]
        write_json(self.config_path, self.config)
        result = self.run_role()
        self.assertEqual(result["handoff"]["error_code"], "unsupported_permission")
        self.assertEqual(len(list(self.records.calls())), 1)

    def test_multiple_wait_preserves_other_results(self):
        source = self.run_role("--background")
        other = self.dispatch("--controller", source["controller_id"], "run", "--agent", "codex",
                              "--background", "--no-parent", "--cwd", str(self.root), "another task")
        events = self.owned(source, "wait", other["call_id"])
        self.assertTrue(any(e.get("outcome") == "completed" and e["call_id"] == other["call_id"] for e in events))
        new, = [e for e in events if e.get("kind") == "handoff_started"]
        self.assertEqual(new["handoff_from"], source["call_id"])
        result, = self.owned(new, "wait", "--call-events-only")
        self.assertEqual(result["outcome"], "completed")

    def test_passive_views_do_not_start_handoff_and_concurrent_waits_share_one(self):
        source = self.run_role("--background")
        original = source["call_id"]
        for view, options in (("wait", ("--peek",)), ("wait", ("--call-events-only",)), ("receive", ())):
            with self.subTest(view=view, options=options):
                stopped, = self.owned(source, view, *options)
                self.assertEqual(stopped["error_code"], "quota_exhausted", stopped)
                self.assertEqual(stopped["call_id"], original)
        preview = self.owned(source, "handoff")
        self.assertFalse(preview["started"])
        self.assertIn("progress.txt", preview["brief"])
        self.assertFalse(self.dispatch("inspect", original).get("handoff_to"))
        self.assertEqual(len(list(self.records.calls())), 1)

        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(lambda _: self.owned(source, "wait"), range(2))
        received, = first
        self.assertEqual(second, [received])
        self.assertEqual(self.owned(source, "wait"), [received])
        self.assert_takeover(received)

    def test_wait_any_emits_replacement_id_for_follow_up(self):
        source = self.run_role("--background")
        events = self.owned(source, "wait", "--any")
        started, = [event for event in events if event.get("kind") == "handoff_started"]
        self.assertEqual(started["handoff_from"], source["call_id"])
        received, = self.owned({**source, "call_id": started["call_id"]}, "wait")
        self.assert_takeover(received)

    def test_quota_and_metered_policy_block_automatic_and_named_handoff(self):
        source = self.run_role("--background")
        self.owned(source, "wait", "--peek")
        self.config["dispatch"]["limits"] = {"claude": {"stop_5h": 5}}
        for billing, left, stale, code, decision in (
            ("plan", 0, False, "below_limit", "lead"),
            ("plan", 0, True, "below_limit", "ask"),
            ("plan", 3, False, "below_limit", "ask"),
            ("plan", None, False, "unknown_quota", "ask"),
            ("metered", 60, False, "metered", "ask"),
        ):
            with self.subTest(billing=billing, left=left, stale=stale):
                self.config["dispatch"]["tools"]["claude"]["billing"] = billing
                write_json(self.config_path, self.config)
                self.read.return_value = snapshot(left)
                if left is None:
                    self.read.return_value["claude"]["pools"] = {}
                elif stale:
                    self.read.return_value["claude"]["pools"]["claude"]["stale"] = True
                stopped, = self.owned(source, "wait")
                self.assertEqual(stopped["call_id"], source["call_id"])
                self.assertEqual(stopped["error_code"], "quota_exhausted")
                self.assertEqual(stopped["handoff"]["decision"], decision)
                with self.assertRaises(SwarmError) as rejected:
                    self.owned(source, "handoff", "--agent", "claude-code", "--model", REPLACEMENT["model"])
                self.assertEqual(rejected.exception.code, code)
                self.assertFalse(self.dispatch("inspect", source["call_id"]).get("handoff_to"))
                self.assertEqual(len(list(self.records.calls())), 1)
