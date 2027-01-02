"""Offline integration for role dispatch through the original transports."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from autoswarm import cli, dispatch, engine, handoff, lead_transfer, platform, providers
from autoswarm.desk import dispatch_settings
from autoswarm.records import Records, SwarmError, read_json, write_json

if __package__:
    from .autoswarm_test_support import cleanup_temporary
else:
    from autoswarm_test_support import cleanup_temporary


PEER = Path(__file__).resolve().parent / "fixtures/provider.py"


def selection(tool):
    return {"tool": tool, "model": "fixture/native-model" if tool == "opencode" else "native-model",
            **({} if tool == "jiuwen" else {"effort": "deep-native"})}


class AllDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.records = Records(self.root / "state")
        self.path = self.records.home / "config.json"
        environment = {k: v for k, v in os.environ.items() if k not in ("CODEX_THREAD_ID", "CLAUDE_SESSION_ID",
                       "CLAUDECODE", "CODEX_WINDOWS_REGISTERED_CORE") and not k.startswith("AUTOSWARM_")}
        environment.update(HOME=str(self.root), USERPROFILE=str(self.root), CURSOR_CONFIG_DIR=str(self.root / ".cursor"))
        mocked = patch.dict(os.environ, environment, clear=True)
        mocked.start()
        self.addCleanup(mocked.stop)
        self.policy = {"roles": [{"id": "lead", "models": [{"tool": "lead"}]}], "tools": {}}
        self.config = {"providers": {}, "dispatch": self.policy}
        for tool in providers.EXTRA_TOOLS:
            command = [sys.executable, str(PEER), tool, "selection-catalog"]
            self.config["providers"][tool] = {"command": command}
            if tool in ("nanobot", "jiuwen"):
                self.config["providers"][tool]["python"] = command
            self.policy["tools"][tool] = {"enabled": True, "billing": "plan"}
            self.policy["roles"].append({"id": tool, "models": [selection(tool)]})
            self.sample(tool)
        write_json(self.path, self.config)

    def sample(self, tool, used=20, age=10):
        path = self.root / (tool + ".json")
        os.environ["AUTOSWARM_" + tool.upper() + "_QUOTA_FILE"] = str(path)
        write_json(path, {"tool": tool, "models": [selection(tool)["model"]], "observed_at": time.time() - age,
                          "windows": {"monthly": {"used_percentage": used, "resets_at": time.time() + 86400}}})
        return path

    def tearDown(self):
        calls = list(self.records.calls())
        for _, task in calls:
            engine.cancel(self.records, task["call_id"])
        deadline = time.monotonic() + 10
        while any(platform.running(read_json(path / "handle.json")) for path, _ in calls) and time.monotonic() < deadline:
            time.sleep(.01)
        cleanup_temporary(self.temp, deadline)

    def command(self, *args):
        return cli.dispatch(cli.parse_args(list(args)), self.records)

    def test_import_preview_and_real_role_launch_for_each_new_transport(self):
        self.assertEqual(set(dispatch.TOOLS.values()), providers.BINARIES.keys())
        path = self.root / "policy.json"
        write_json(path, self.policy)
        write_json(self.path, {"providers": self.config["providers"]})
        self.command("config", "--import-dispatch", str(path))
        self.assertEqual(self.records.config()["dispatch"]["tools"], self.policy["tools"])
        for tool in providers.EXTRA_TOOLS:
            with self.subTest(tool=tool):
                preview = self.command("preview", "--role", tool)
                self.assertEqual(preview["decision"], "external", preview)
                result = self.command("run", "--no-parent", "--role", tool, "--cwd", str(self.root),
                                      "--background", "Offline assignment")
                receipt, = self.command("--controller", result["controller_id"], "wait", result["call_id"])
                self.assertEqual(receipt["outcome"], "completed", receipt)
                task = self.records.require(result["call_id"])[1]
                self.assertEqual(task["provider"], tool)
                self.assertEqual(task["role"], tool)
                for key, value in selection(tool).items():
                    if key != "tool":
                        self.assertEqual(task["native_options"][key], value)
                self.assertEqual(handoff._spent_pools([(task, receipt)]), {tool})
                self.assertEqual(handoff._access(task, "codex"), {"permissions": None})
                self.assertEqual(lead_transfer._pool(None, task, tool), tool)
                self.assertEqual(self.command("lead-transfer", "--from-pool", tool)["source"]["pool"], tool)

    def test_ordinary_wait_follows_two_real_acp_stops_and_rechecks_the_pool_history(self):
        for key in ("grok", "copilot"):
            self.config["providers"][key]["command"] = [sys.executable, str(PEER.with_name("quota_peer.py")), key]
        role = {"id": "ordinary", "models": [selection(key) for key in ("grok", "grok", "copilot", "kimi")]}
        self.policy["roles"].append(role)
        write_json(self.path, self.config)
        first = self.command("run", "--no-parent", "--role", "ordinary", "--background",
                             "--cwd", str(self.root), "Follow the unfinished steps")
        wait = ("--controller", first["controller_id"], "wait", first["call_id"])
        final, = self.command(*wait)
        self.assertEqual(final["outcome"], "completed", final)
        self.assertEqual(final["provider"], "kimi")
        middle = self.records.require(final["handoff_from"])[1]
        self.assertEqual(middle["provider"], "copilot")
        self.assertEqual(middle["handoff_from"], first["call_id"])
        prompt = self.records.require(final["call_id"])[1]["prompt"]
        self.assertIn("part.txt", prompt)
        self.assertIn("Follow the unfinished steps", prompt)
        self.assertEqual(self.command(*wait), [final])
        self.assertEqual(len(list(self.records.calls())), 3)

    def test_old_settings_save_does_not_enroll_manual_tools(self):
        policy = read_json(dispatch_settings.DEFAULTS_PATH)
        write_json(self.path, {**self.config, "dispatch": policy})
        state = self.command("desk", "dispatch")
        self.assertEqual(set(state["settings"]["tools"]), set(dispatch.TOOLS))
        before = self.path.read_bytes()
        dispatch_settings.save(self.records, state)
        self.assertEqual(self.path.read_bytes(), before)
        state["settings"]["roles"][1].update(enabled=True, models=[selection("cursor")])
        state["settings"]["limits"]["cursor"]["stop_monthly"] = 15.5
        dispatch_settings.save(self.records, state)
        self.assertEqual(self.records.config()["dispatch"]["tools"], policy["tools"])
        self.assertEqual(self.command("preview", "--role", "ordinary")["candidates"][0]["reason"], "unconfigured")
        receipt = self.command("run", "--agent", "cursor", "--cwd", str(self.root), "--no-parent", "manual")
        self.assertEqual(receipt["outcome"], "completed")

    def test_approved_named_calls_only_and_never_override_known_stops(self):
        tool = "grok"
        task = {"provider": tool, "native_options": {"model": "native-model"}}
        self.policy["limits"] = {tool: {"stop_monthly": 81}}
        with self.assertRaisesRegex(SwarmError, "below_limit"):
            dispatch.check_named(self.config, task, allow_unknown=True)
        self.policy["limits"][tool]["stop_monthly"] = 80
        dispatch.check_named(self.config, task)
        for change, reason in (({"age": 601}, "stale"), ({"used": True}, "unknown_quota"), ({"age": -60}, "unknown_quota")):
            self.sample(tool, **change)
            self.assertEqual(dispatch.preview(self.config, tool)["candidates"][0]["reason"], reason)
        self.sample(tool)
        task["native_options"]["model"] = "another-account"
        with self.assertRaisesRegex(SwarmError, "unknown_quota"):
            dispatch.check_named(self.config, task)
        dispatch.check_named(self.config, task, allow_unknown=True)
        self.policy["tools"][tool]["billing"] = "metered"
        self.assertEqual(dispatch.preview(self.config, tool)["candidates"][0]["reason"], "metered")
        with self.assertRaisesRegex(SwarmError, "allow-metered"):
            dispatch.check_named(self.config, task, allow_unknown=True)
        dispatch.check_named(self.config, task, allow_metered=True)

    def test_shared_account_excludes_siblings_without_sharing_an_allowance(self):
        role = {"id": "work", "models": [selection("cursor"), selection("grok"), selection("kimi")]}
        self.policy["roles"].append(role)
        for key in ("cursor", "grok"):
            self.policy["tools"][key]["quota_group"] = "one"
        self.sample("grok", age=7200)
        preview = dispatch.preview(self.config, "work")
        self.assertEqual(preview["candidates"][-1]["reason"], "stale")
        task = {"role": "work", "provider": "cursor", "parent": {"host": "grok"}}
        result = handoff._replacement(self.config, task, {"cursor"})
        self.assertEqual(result["candidates"][0]["tool"], "kimi")
        self.assertEqual([c["reason"] for c in result["candidates"][1:]], ["source_pool"] * 2)
        self.assertTrue(handoff._replacement(self.config, task, {"cursor", "kimi"})["continue_in_lead"])
        with self.assertRaises(SwarmError):
            handoff._access({"provider": "dsh", "command": ["dsh", "--profile", "private"]}, "codex")
        with self.assertRaises(SwarmError):
            handoff._access({"provider": "cursor", "command": ["cursor-agent", "--yolo", "acp"]}, "copilot")

    def test_new_lead_keeps_monthly_limit_and_exact_consent(self):
        self.policy["roles"][0]["models"] = [selection("kimi"), selection("opencode")]
        self.policy["limits"] = {"kimi": {"stop_monthly": 90}}
        write_json(self.path, self.config)
        args = ("lead-transfer", "--from-pool", "kimi", "--cwd", str(self.root))
        preview = self.command(*args)
        self.assertEqual(preview["source"]["reason"], "below_limit")
        self.assertEqual(preview["source"]["monthly"]["left"], 80)
        choice = preview["confirmation_choice"]
        self.assertEqual(choice, "opencode/fixture%2Fnative-model/deep-native")
        path = self.root / "brief"
        path.write_text("Handoff", encoding="utf-8")
        args += ("--input", str(path), "--confirmed")
        self.assertFalse(self.command(*args, choice + "x")["started"])
        started = self.command(*args, choice)
        self.assertTrue(started["started"])
        receipt, = self.command("--controller", started["controller_id"], "wait", started["call_id"])
        self.assertEqual(receipt["outcome"], "completed")
