import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from autoswarm import dispatch_inputs


FAKE_AGENT = r'''
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

mode, *args = sys.argv[1:]
future = round(time.time() + 3600)
if mode.startswith("meet:"):
    # Neither command answers until the other one is running too.
    folder, deadline = Path(mode[5:]), time.time() + 15
    (folder / args[0]).touch()
    while len(list(folder.iterdir())) < 2:
        if time.time() > deadline:
            raise SystemExit(3)
        time.sleep(0.02)
if args == ["app-server"]:
    if mode == "timeout":
        print("private diagnostic", file=sys.stderr, flush=True)
        time.sleep(30)
        raise AssertionError("probe was not stopped")
    seen = []
    print("CLI notice", flush=True)
    for line in sys.stdin:
        message = json.loads(line)
        method = message["method"]
        seen.append(method)
        if method == "initialize":
            assert seen == ["initialize"]
            result = {}
        elif method == "initialized":
            continue
        elif method == "account/rateLimits/read":
            assert seen == ["initialize", "initialized", "account/rateLimits/read"]
            if mode == "codex-refused":
                print(json.dumps({"id": message["id"], "error": {"message": "private diagnostic"}}), flush=True)
                continue
            result = {"rateLimitsByLimitId": {"codex": {
                "primary": {"windowDurationMins": 10080, "usedPercent": 40, "resetsAt": future},
                "secondary": {"windowDurationMins": 300, "usedPercent": 99.01, "resetsAt": future}}}}
        elif method == "model/list":
            assert "account/rateLimits/read" in seen
            assert message["params"]["includeHidden"] is False
            if "cursor" not in message["params"]:
                result = {"data": [{"model": "model-9-fixture"}, {"model": "hidden-model", "hidden": True}],
                          "nextCursor": "page-2"}
            else:
                assert message["params"]["cursor"] == "page-2"
                result = {"data": [{"model": "model-9-fixture"}, {"model": "model-10-fixture"},
                                   {"model": "invalid id"}], "nextCursor": None}
        else:
            raise AssertionError(method)
        print(json.dumps({"id": message["id"], "result": result}), flush=True)
elif args == ["models"]:
    print("Model models do not start a session")
    print("gemini-9-fixture-xhigh\tFixture")
    print("claude-10-fixture-high\tFixture")
elif args == ["usage", "--json"]:
    if mode == "agy-broken":
        print("private diagnostic", file=sys.stderr)
        raise SystemExit(2)
    stamp = datetime.fromtimestamp(future, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
    groups = [{"display_name": "Gemini Models", "buckets": [
        {"bucket_id": "gemini_5h", "disabled": True, "remainingFraction": 1},
        {"bucket_id": "gemini-fast", "window": "session", "remaining_fraction": 1},
        {"bucket_id": "gemini-weekly", "remaining_fraction": 0.62, "reset_time": stamp},
        {"bucket_id": "gemini-fast-weekly", "remaining_fraction": 0.14}]},
        {"name": "Claude Models", "buckets": [
            {"bucket_id": "custom-one", "window": "5h", "remaining_fraction": 0.2},
            {"bucket_id": "custom-two", "display_name": "5-hour limit", "remainingFraction": 0.0099},
            {"bucket_id": "custom-three", "window": "weekly", "remaining_fraction": True}]}]
    if mode == "agy-one-pool":
        del groups[1]
    print(json.dumps({"command": {"data": {"groups": groups}}}))
else:
    raise AssertionError(args)
'''


def config(**fake_agents):
    return {"providers": {provider: {"command": [sys.executable, "-c", FAKE_AGENT, mode]}
                          for provider, mode in fake_agents.items()}}


class DispatchInputsTests(unittest.TestCase):
    def test_codex_reads_paginated_models_and_both_quota_windows_from_one_server(self):
        result = dispatch_inputs.read(config(codex="codex"), ["codex"])["codex"]
        self.assertEqual(result["error"], "")
        self.assertEqual(result["models"], ["model-9-fixture", "model-10-fixture"])
        pool = result["pools"]["codex"]
        self.assertEqual(pool["five_hour"]["left"], 0.99)
        self.assertEqual(pool["weekly"]["left"], 60.0)
        self.assertGreater(pool["weekly"]["reset"], time.time())
        self.assertFalse(pool["stale"])

    def test_antigravity_separates_pools_and_prefers_base_windows(self):
        result = dispatch_inputs.read(config(antigravity="agy"), ["agy"])["agy"]
        self.assertEqual(result["error"], "")
        self.assertEqual(result["models"], ["gemini-9-fixture-xhigh", "claude-10-fixture-high"])
        gemini, claude = result["pools"]["gemini"], result["pools"]["3p"]
        self.assertIsNone(gemini["five_hour"])
        self.assertEqual(gemini["weekly"]["left"], 62.0)
        self.assertLess(gemini["weekly"]["reset"] - time.time(), 3700)
        self.assertGreater(gemini["weekly"]["reset"] - time.time(), 3500)
        self.assertEqual(claude["five_hour"], {"left": 0.99, "reset": None})
        self.assertIsNone(claude["weekly"])

    def test_antigravity_reads_models_and_quota_at_the_same_time(self):
        with tempfile.TemporaryDirectory() as folder:
            result = dispatch_inputs.read(config(antigravity="meet:" + folder), ["agy"])["agy"]
        self.assertEqual(result["error"], "")
        self.assertEqual(len(result["models"]), 2)
        self.assertEqual(set(result["pools"]), {"gemini", "3p"})

    def test_missing_pool_preserves_other_pool_and_reports_diagnostic(self):
        result = dispatch_inputs.read(config(antigravity="agy-one-pool"), ["agy"])["agy"]
        self.assertEqual(set(result["pools"]), {"gemini"})
        self.assertIn("quota unavailable", result["error"])

    def test_probe_errors_preserve_other_data_and_omit_process_diagnostics(self):
        result = dispatch_inputs.read(config(codex="codex-refused", antigravity="agy-broken"), ["codex", "agy"])
        self.assertEqual(result["codex"]["models"], ["model-9-fixture", "model-10-fixture"])
        self.assertEqual(result["codex"]["pools"], {})
        self.assertEqual(result["agy"]["models"], ["gemini-9-fixture-xhigh", "claude-10-fixture-high"])
        self.assertEqual(result["agy"]["pools"], {})
        self.assertIn("quota unavailable", result["codex"]["error"])
        self.assertIn("quota unavailable", result["agy"]["error"])
        self.assertNotIn("private diagnostic", repr(result))

    def test_codex_timeout_reaps_probe_and_does_not_prevent_other_provider_from_reading(self):
        with patch.object(dispatch_inputs, "CODEX_TIMEOUT", 0.2), patch.object(
                dispatch_inputs, "_stop_probe", wraps=dispatch_inputs._stop_probe) as stop:
            result = dispatch_inputs.read(config(codex="timeout", antigravity="agy"), ["codex", "agy"])
        self.assertTrue(result["codex"]["error"])
        self.assertNotIn("private diagnostic", repr(result))
        self.assertEqual(result["agy"]["error"], "")
        self.assertIsNotNone(stop.call_args.args[0].poll())

    def test_claude_reads_existing_sample_without_starting_cli(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": root}), patch.object(
                dispatch_inputs.subprocess, "Popen", side_effect=AssertionError("Claude was started")):
            os.environ.pop("AUTOSWARM_CLAUDE_QUOTA_FILE", None)
            settings = config(**{"claude-code": "unused"})
            result = dispatch_inputs.read(settings, ["claude"])["claude"]
            self.assertEqual(result["pools"], {})
            self.assertIn("sample unavailable", result["error"])
            now = time.time()
            sample = Path(root) / "autoswarm-statusline.json"
            sample.write_text(json.dumps({"rate_limits": {
                "five_hour": {"used_percentage": 100, "resets_at": now - 200},
                "seven_day": {"used_percentage": 99.1, "resets_at": now + 3600}}}), encoding="utf-8")
            os.utime(sample, (now - 620, now - 620))
            result = dispatch_inputs.read(settings, ["claude"])["claude"]
            self.assertEqual(result["error"], "")
            self.assertEqual(result["models"], [])
            pool = result["pools"]["claude"]
            self.assertIsNone(pool["five_hour"])
            self.assertEqual(pool["weekly"]["left"], 0.9)
            self.assertTrue(pool["stale"])

    def test_claude_quota_override_replaces_the_default_file(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"HOME": root, "USERPROFILE": root}):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            os.environ.pop("AUTOSWARM_CLAUDE_QUOTA_FILE", None)
            settings = config(**{"claude-code": "unused"})
            default = Path(root) / ".claude" / "autoswarm-statusline.json"
            default.parent.mkdir()
            custom = Path(root) / "custom.json"
            for sample, used in ((default, 20), (custom, 70)):
                sample.write_text(json.dumps({"rate_limits": {
                    "five_hour": {"used_percentage": used, "resets_at": time.time() + 3600}}}), encoding="utf-8")
            result = dispatch_inputs.read(settings, ["claude"])["claude"]
            self.assertEqual(result["pools"]["claude"]["five_hour"]["left"], 80)
            for path in (str(custom), "~/custom.json"):
                os.environ["AUTOSWARM_CLAUDE_QUOTA_FILE"] = path
                result = dispatch_inputs.read(settings, ["claude"])["claude"]
                self.assertEqual(result["pools"]["claude"]["five_hour"]["left"], 30)
                self.assertFalse(result["pools"]["claude"]["stale"])
            os.environ["AUTOSWARM_CLAUDE_QUOTA_FILE"] = "~/missing.json"
            result = dispatch_inputs.read(settings, ["claude"])["claude"]
            self.assertEqual(result["pools"], {})
            self.assertIn("sample unavailable", result["error"])
            os.environ["AUTOSWARM_CLAUDE_QUOTA_FILE"] = "relative.json"
            result = dispatch_inputs.read(settings, ["claude"])["claude"]
            self.assertEqual(result["pools"], {})
            self.assertIn("absolute path", result["error"])

    @unittest.skipUnless(os.name == "nt", "Windows npm launchers are .cmd shims")
    def test_codex_windows_shim_timeout_stops_its_child(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            shim, worker, pid_file = (directory / name for name in ("codex.cmd", "worker.py", "pid"))
            worker.write_text("import os, sys, time\nfrom pathlib import Path\n"
                              "assert sys.argv[1:] == ['app-server']\n"
                              "Path(__file__).with_name('pid').write_text(str(os.getpid()))\n"
                              "time.sleep(30)\n", encoding="utf-8")
            shim.write_text(f'@"{sys.executable}" "%~dp0worker.py" %*\n', encoding="utf-8")
            settings = {"providers": {"codex": {"command": [str(shim)]}}}
            with patch.object(dispatch_inputs, "CODEX_TIMEOUT", 1):
                result = dispatch_inputs.read(settings, ["codex"])["codex"]
            self.assertTrue(result["error"])
            child_pid = int(pid_file.read_text(encoding="utf-8"))
            self.assertIsNone(dispatch_inputs.platform.identity(child_pid))
