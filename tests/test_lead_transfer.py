"""Exercise voluntary lead transfers with local protocol fixtures and fake quotas."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from autoswarm import cli, engine, platform
from autoswarm.records import Records, SwarmError, read_json, write_json

if __package__:
    from .autoswarm_test_support import cleanup_temporary
else:
    from autoswarm_test_support import cleanup_temporary


FIXTURE = Path(__file__).parent.resolve() / "fixtures/provider.py"
GEMINI = "gemini-4-neon-xhigh"
THIRD_PARTY = "claude-opus-5-high"
CLAUDE = "claude-code/opus/high"


def quota(left):
    return {"five_hour": {"left": left, "reset": int(time.time()) + 3000}, "weekly": None, "stale": False}


class LeadTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.records = Records(self.root / "state")
        self.path = self.records.home / "config.json"
        self.brief = self.root / "brief.txt"
        self.brief.write_text("Check remaining work. 不要重复写入。", encoding="utf-8")
        self.submit = ("--input", str(self.brief))
        self.role = {"id": "lead", "fallback": "ask", "models": [
            {"tool": "lead"}, {"tool": "codex", "family": "sol"},
            {"tool": "claude", "model": "opus", "effort": "high"},
            {"tool": "agy", "model": GEMINI}, {"tool": "agy", "model": THIRD_PARTY},
        ]}
        self.config = {
            "providers": {key: {"command": [sys.executable, str(FIXTURE), key]}
                          for key in ("codex", "claude-code", "antigravity")},
            "dispatch": {"roles": [self.role], "limits": {"codex": {"stop_5h": 9, "stop_weekly": 6}},
                         "tools": {key: {"enabled": True, "billing": "plan"} for key in ("codex", "claude", "agy")}},
        }
        self.inputs = {
            "codex": {"models": ["gpt-6.2-sol"], "pools": {"codex": quota(8.5)}},
            "claude": {"models": [], "pools": {"claude": quota(75)}},
            "agy": {"models": [GEMINI, THIRD_PARTY], "pools": {"gemini": quota(65), "3p": quota(87)}},
        }
        write_json(self.path, self.config)
        env = {k: v for k, v in os.environ.items() if not k.startswith("AUTOSWARM_")
               and k not in {"CODEX_THREAD_ID", "CLAUDE_SESSION_ID", "CLAUDECODE"}}
        environment = patch.dict(os.environ, env, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        reader = patch("autoswarm.dispatch_inputs.read", return_value=self.inputs)
        self.read = reader.start()
        self.addCleanup(reader.stop)

    def tearDown(self):
        calls = list(self.records.calls())
        for _, task in calls:
            engine.cancel(self.records, task["call_id"])
        deadline = time.monotonic() + 10
        while any(platform.running(read_json(path / "handle.json")) for path, _ in calls) and time.monotonic() < deadline:
            time.sleep(.01)
        cleanup_temporary(self.temp, deadline)

    def dispatch(self, *args):
        return cli.dispatch(cli.parse_args(list(args)), self.records)

    def transfer(self, *args):
        return self.dispatch("lead-transfer", "--cwd", str(self.root), *args)

    def assert_error(self, code, *args):
        with self.assertRaises(SwarmError) as caught:
            self.dispatch(*args)
        self.assertEqual(caught.exception.code, code)

    def test_default_asks_every_time_and_starts_only_with_a_brief(self):
        os.environ["CODEX_THREAD_ID"] = "external-session"
        preview = self.transfer()
        self.assertEqual(preview["transfer_mode"], "ask")
        self.assertEqual(preview["source"]["five_hour"]["left"], 8.5)
        self.assertEqual((preview["source"]["stop_5h"], preview["source"]["stop_weekly"]), (9, 6))
        self.assertEqual(preview["source"]["reason"], "below_limit")
        self.assertEqual(preview["candidates"][0]["provider"], "claude-code")
        self.assertTrue(preview["confirmation_required"])
        self.assertEqual(preview["confirmation_choice"], CLAUDE)
        self.assertFalse(self.transfer("--confirmed", CLAUDE)["started"])
        self.assertFalse(self.transfer(*self.submit)["started"])
        self.assertEqual(list(self.records.calls()), [])
        new = self.transfer("--confirmed", preview["confirmation_choice"], *self.submit)
        self.assertTrue(new["started"])
        self.assertEqual(new["role"], "lead")
        self.assertEqual(new["return_mode"], "wait")
        self.assertEqual(new["parent"]["session_id"], "external-session")
        self.assertEqual(new["requested_selection"], {"model": "opus", "effort": "high"})
        task = self.records.require(new["call_id"])[1]
        self.assertEqual(task["lead_transfer_from"], ["codex"])
        self.assertEqual(task["prompt"], self.brief.read_text(encoding="utf-8"))
        self.assertIsNone(task["native_session_id"])
        receipt, = self.dispatch("wait", new["call_id"])
        self.assertEqual(receipt["outcome"], "completed", receipt)
        self.assertIn("[AutoSwarm lead]", receipt["content"])
        self.assertTrue(self.transfer(*self.submit)["confirmation_required"])

    def test_off_never_probes_or_starts_even_with_confirmation(self):
        self.role["transfer_mode"] = "off"
        write_json(self.path, self.config)
        result = self.transfer("--confirmed", CLAUDE, *self.submit)
        self.assertEqual(result["reason"], "off")
        self.assertFalse(result["started"])
        self.read.assert_not_called()
        self.assertEqual(list(self.records.calls()), [])

    def test_no_candidate_keeps_both_fallback_choices(self):
        os.environ["CODEX_THREAD_ID"] = "host"
        self.config["dispatch"]["tools"]["claude"]["billing"] = "metered"
        self.inputs["agy"]["pools"]["gemini"]["stale"] = True
        self.inputs["agy"]["pools"]["3p"] = quota(0)
        for fallback in ("lead", "ask"):
            self.role["fallback"] = fallback
            write_json(self.path, self.config)
            result = self.transfer("--confirmed", CLAUDE, *self.submit)
            self.assertEqual(result["reason"], "no_candidate")
            self.assertTrue(result["fallback"])
            self.assertEqual(result["decision"], fallback)
            self.assertEqual([row["reason"] for row in result["candidates"]],
                             ["source_pool", "source_pool", "metered", "stale", "below_limit"])
            self.assertNotIn("claude", self.read.call_args.args[1])
        self.assertEqual(list(self.records.calls()), [])

    def test_invalid_source_and_changed_settings_do_not_send_the_brief(self):
        self.assert_error("unknown_source", "lead-transfer", *self.submit)
        os.environ["CODEX_THREAD_ID"] = "host"
        self.assert_error("source_mismatch", "lead-transfer", "--from-pool", "claude", *self.submit)
        self.role.update(transfer_mode="auto", models=[{"tool": "claude", "model": "opus"}])
        write_json(self.path, self.config)
        self.assertEqual(self.transfer()["reason"], "preview")
        self.assertIn("codex", self.read.call_args.args[1])  # absent from the candidate list
        self.inputs["codex"]["pools"]["codex"]["five_hour"]["reset"] = time.time() - 1
        self.assertEqual(self.transfer(*self.submit)["reason"], "stale")
        self.inputs["codex"]["pools"].clear()
        self.assertEqual(self.transfer("--confirmed", CLAUDE, *self.submit)["reason"], "unknown_quota")
        self.inputs["codex"]["pools"]["codex"] = quota(50)

        def change_mode(*args):
            self.role["transfer_mode"] = "off"
            write_json(self.path, self.config)
            return self.inputs

        self.read.side_effect = change_mode
        self.assert_error("dispatch_changed", "lead-transfer", *self.submit)
        self.role["transfer_mode"] = "ask"
        self.config["dispatch"]["tools"]["codex"]["billing"] = "metered"
        write_json(self.path, self.config)
        self.assertEqual(self.transfer("--confirmed", CLAUDE, *self.submit)["reason"], "metered")
        self.assertEqual(list(self.records.calls()), [])

    def test_confirmation_is_bound_to_the_previewed_model_and_effort(self):
        os.environ["CODEX_THREAD_ID"] = "host"
        choice = self.transfer()["confirmation_choice"]
        self.inputs["claude"]["pools"]["claude"] = quota(0)
        changed = self.transfer("--confirmed", choice, *self.submit)
        self.assertEqual(changed["reason"], "choice_changed")
        self.assertTrue(changed["confirmation_required"])
        self.assertEqual(changed["confirmation_choice"], "antigravity/" + GEMINI)
        self.inputs["claude"]["pools"]["claude"] = quota(35)
        self.role["models"][2]["effort"] = "medium"
        self.role["transfer_mode"] = "auto"
        write_json(self.path, self.config)
        changed = self.transfer("--confirmed", choice, *self.submit)
        self.assertEqual(changed["reason"], "choice_changed")
        self.assertEqual(changed["confirmation_choice"], "claude-code/opus/medium")
        self.assertEqual(list(self.records.calls()), [])

    def test_unidentified_host_specifies_pool_and_parallel_submissions_share_one_new_lead(self):
        self.role["transfer_mode"] = "auto"
        write_json(self.path, self.config)
        args = ("--from-pool", "gemini", *self.submit)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.transfer(*args), range(2)))
        self.assertCountEqual([item["started"] for item in results], [True, False])
        self.assertEqual(results[0]["call_id"], results[1]["call_id"])
        self.assertTrue(any(item.get("already_started") for item in results))
        self.assertEqual(len(list(self.records.calls())), 1)
        self.assertEqual(self.dispatch("wait", results[0]["call_id"])[0]["outcome"], "completed")

    def test_managed_lead_keeps_workspace_approval_policy_and_read_only_access(self):
        self.config["providers"]["codex"]["args"] = ["--sandbox=read-only"]
        write_json(self.path, self.config)
        source = engine.start_call(self.records, "codex", f"gate:{self.root / 'done'}\nPrivate original",
                                   self.root, role="lead", return_mode="wait", delegate_approvals=False)
        os.environ["AUTOSWARM_CALL_ID"] = source["call_id"]
        self.assert_error("workspace_mismatch", "lead-transfer", "--cwd", str(self.root.parent))
        self.assert_error("source_mismatch", "lead-transfer", "--from-pool", "3p")
        self.assert_error("not_owner", "--controller", source["controller_id"], "lead-transfer")
        new = self.dispatch("lead-transfer", "--confirmed", CLAUDE, *self.submit)
        self.assertEqual(new["controller_id"], source["agent_id"])
        self.assertEqual(new["workspace"], str(self.root))
        self.assertFalse(new["delegate_approvals"])
        task = self.records.require(new["call_id"])[1]
        self.assertEqual(task["permission"], "plan")
        self.assertNotIn("Private original", task["prompt"])
        self.assertEqual(self.dispatch("wait", new["call_id"])[0]["outcome"], "completed")
        (self.root / "done").touch()
        self.dispatch("wait", source["call_id"])
        self.assert_error("stale_call", "lead-transfer")

    def test_relay_skips_the_whole_pool_history_and_can_use_other_agy_pool(self):
        self.role.update(transfer_mode="auto")
        self.config["dispatch"]["tools"]["claude"]["enabled"] = False
        write_json(self.path, self.config)
        self.inputs["codex"]["pools"]["codex"] = quota(55)
        self.brief.write_text(f"gate:{self.root / 'done'}\nReview changes", encoding="utf-8")
        first = self.transfer("--from-pool", "codex", *self.submit)
        self.assertEqual(first["requested_selection"]["model"], GEMINI)
        os.environ["AUTOSWARM_CALL_ID"] = first["call_id"]
        self.assert_error("source_mismatch", "lead-transfer", "--from-pool", "3p")
        self.brief.write_text("Complete the review", encoding="utf-8")
        second = self.transfer(*self.submit)
        self.assertEqual(second["source"]["pool"], "gemini")
        self.assertEqual(second["requested_selection"]["model"], THIRD_PARTY)
        self.assertEqual(second["controller_id"], first["agent_id"])
        self.assertEqual(self.records.require(second["call_id"])[1]["lead_transfer_from"], ["codex", "gemini"])
        self.assertEqual(self.dispatch("wait", second["call_id"])[0]["outcome"], "completed")
        (self.root / "done").touch()
        self.assertEqual(self.dispatch("wait", first["call_id"])[0]["outcome"], "completed")

    def test_resumed_lead_keeps_the_original_transfer_history(self):
        self.inputs["codex"]["pools"]["codex"] = quota(45)
        first = self.transfer("--from-pool", "codex", "--confirmed", CLAUDE, *self.submit)
        self.assertEqual(first["provider"], "claude-code")
        self.assertEqual(self.dispatch("wait", first["call_id"])[0]["outcome"], "completed")
        resumed = engine.resume(self.records, first["call_id"], f"gate:{self.root / 'done'}\nMore work",
                                return_mode="wait")
        os.environ["AUTOSWARM_CALL_ID"] = resumed["call_id"]
        new = self.transfer("--confirmed", "antigravity/" + GEMINI, *self.submit)
        self.assertEqual(new["source"]["pool"], "claude")
        self.assertEqual(new["controller_id"], first["agent_id"])
        self.assertEqual(new["requested_selection"]["model"], GEMINI)
        self.assertEqual(self.records.require(new["call_id"])[1]["lead_transfer_from"], ["codex", "claude"])
        self.assertEqual(self.dispatch("wait", new["call_id"])[0]["outcome"], "completed")
        (self.root / "done").touch()
        self.assertEqual(self.dispatch("wait", resumed["call_id"])[0]["outcome"], "completed")

    def test_unsafe_replacement_settings_are_rejected(self):
        self.config["providers"]["claude-code"]["args"] = ["--dangerously-skip-permissions"]
        write_json(self.path, self.config)
        self.assert_error("unsupported_permission", "lead-transfer", "--from-pool", "codex",
                          "--confirmed", CLAUDE, "--cwd", str(self.root), *self.submit)
        self.assertEqual(list(self.records.calls()), [])

    def test_worker_cannot_claim_to_be_the_host_or_override_its_role(self):
        source = engine.start_call(self.records, "codex", f"gate:{self.root / 'done'}\nWork",
                                   self.root, role="ordinary", return_mode="wait")
        os.environ["AUTOSWARM_CALL_ID"] = source["call_id"]
        self.assert_error("not_lead", "lead-transfer", "--from-pool", "codex", "--confirmed", CLAUDE, *self.submit)
        del os.environ["AUTOSWARM_CALL_ID"]
        os.environ["CODEX_THREAD_ID"] = "fixture-session"
        deadline = time.monotonic() + 10
        while not engine.inspect_call(self.records, source["call_id"])["native_session_id"]:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        self.assert_error("not_lead", "lead-transfer", "--confirmed", CLAUDE, *self.submit)
        self.read.assert_not_called()
        self.assertEqual(len(list(self.records.calls())), 1)
        (self.root / "done").touch()
        self.dispatch("wait", source["call_id"])
