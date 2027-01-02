"""Check Desk quota and usage against simulated snapshots and local logs."""
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from autoswarm import cli, providers
from autoswarm.desk import quota
from autoswarm.records import Records, write_json


NOW = datetime(2026, 6, 19, 12).timestamp()
DAY = 86400


def codex_usage(stamp, input_tokens, output_tokens, cumulative):
    return {"timestamp": stamp, "payload": {"type": "token_count", "info": {
        "last_token_usage": {"input_tokens": input_tokens, "cached_input_tokens": 8, "output_tokens": output_tokens},
        "total_token_usage": {"total_tokens": cumulative},
    }}}


class DeskQuotaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.records = Records(self.root / "state")
        env = {"CODEX_HOME": str(self.root / "codex-profile"), "CLAUDE_CONFIG_DIR": str(self.root / "claude-profile"),
               "GEMINI_HOME": str(self.root / ".gemini")}
        for mock in (patch.dict(os.environ, env), patch.object(Path, "home", return_value=self.root),
                     patch.object(quota.time, "time", return_value=NOW)):
            mock.start()
            self.addCleanup(mock.stop)
        inputs = patch("autoswarm.dispatch_inputs.read")
        self.inputs = inputs.start()
        self.addCleanup(inputs.stop)

    def configure(self, tools, **limits):
        write_json(self.records.home / "config.json", {"dispatch": {"tools": tools, "limits": limits}})

    def log(self, relative, *rows, mtime=NOW):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        os.utime(path, (mtime, mtime))
        return path

    def test_pools_use_dispatch_thresholds_and_show_same_cycle_average(self):
        plan = {"enabled": True, "billing": "plan"}
        self.configure({"codex": plan, "agy": plan, "claude": {"enabled": True, "billing": "metered"}},
                       codex={"stop_5h": 5})
        self.inputs.return_value = {
            "codex": {"pools": {"codex": {"five_hour": {"left": 4.5, "reset": NOW + 7200}, "stale": False}}},
            "agy": {"pools": {
                "gemini": {"five_hour": {"left": 44, "reset": NOW + 3600}, "stale": True},
                "3p": {"weekly": {"left": 75, "reset": NOW + 6 * DAY}, "stale": False},
            }},
        }
        report = cli.dispatch(cli.parse_args(["desk", "quota"]), self.records)
        self.assertEqual(report["checked_at"], NOW)
        self.inputs.assert_called_once_with(self.records.config(), ["codex", "agy"])
        codex, gemini, third_party, claude = report["pools"][:4]
        self.assertEqual([item["id"] for item in report["pools"]], ["codex", "gemini", "3p", "claude", *providers.EXTRA_TOOLS])
        self.assertEqual(codex["status"], "below_limit")
        self.assertEqual(codex["limits"], {"stop_5h": 5, "stop_weekly": 1})
        self.assertEqual(codex["five_hour"]["left"], 4.5)
        self.assertAlmostEqual(codex["five_hour"]["percent_per_hour"], 95.5 / 3)
        self.assertEqual(gemini["status"], "stale")
        self.assertIsNone(gemini["five_hour"]["percent_per_hour"])
        self.assertEqual(third_party["status"], "available")
        self.assertAlmostEqual(third_party["weekly"]["percent_per_hour"], 25 / 24)
        self.assertEqual(claude["status"], "metered")
        self.assertIsNone(claude["weekly"])

    def test_local_part_asks_nobody_and_each_tool_is_checked_alone(self):
        plan = {"enabled": True, "billing": "plan"}
        self.configure({"codex": plan, "agy": plan, "claude": {"enabled": True, "billing": "metered"}})

        def desk(*args):
            return cli.dispatch(cli.parse_args(["desk", "quota", *args]), self.records)
        report = desk("--local")
        self.inputs.assert_not_called()
        self.assertEqual(report["checking"], ["codex", "agy"])
        self.assertEqual([row["status"] for row in report["pools"][:4]], ["unknown_quota"] * 3 + ["metered"])
        self.assertEqual(len(report["usage"]), 14)

        self.inputs.return_value = {"agy": {"pools": {"gemini": {"weekly": {"left": 75, "reset": NOW + DAY}, "stale": False}}}}
        answer = desk("--tool", "agy")
        self.inputs.assert_called_once_with(self.records.config(), ["agy"])
        self.assertEqual([(row["id"], row["status"]) for row in answer["pools"]], [("gemini", "available"), ("3p", "unknown_quota")])
        self.assertEqual([row["status"] for row in desk("--tool", "claude")["pools"]], ["metered"])
        self.inputs.assert_called_once()

    def test_disabled_and_unconfigured_platforms_do_not_query(self):
        self.configure({"codex": {"enabled": False, "billing": "plan"}})
        report = quota.overview(self.records)
        self.inputs.assert_not_called()
        self.assertEqual([row["status"] for row in report["pools"]], ["disabled"] + ["unconfigured"] * 14)
        for row in report["usage"]:
            self.assertIn(row["status"], ("no_data", "unsupported"))
            self.assertIsNone(row["total_tokens"])
            self.assertEqual([day["tokens"] for day in row["daily"]], [None] * 7)

    def test_usage_counts_local_reports_once_and_does_not_convert_to_quota(self):
        latest = codex_usage(NOW, 10, 4, 44)
        self.log("codex-profile/sessions/rollout-a.jsonl", codex_usage(NOW - 7 * DAY, 150, 1, 1),
                 codex_usage(NOW - 2 * DAY, 8, 2, 10), codex_usage(NOW - DAY, 15, 5, 30), latest, latest)
        self.log("codex-profile/archived_sessions/rollout-a.jsonl", latest)
        self.log(".codex/sessions/rollout-other-profile.jsonl", codex_usage(NOW, 100, 50, 150))
        usage = {"input_tokens": 2, "cache_read_input_tokens": 8, "cache_creation_input_tokens": 1, "output_tokens": 4}
        message = {"type": "assistant", "timestamp": NOW, "message": {"id": "duplicate", "usage": usage}}
        self.log("claude-profile/projects/a/session.jsonl", message, message)
        self.log("claude-profile/projects/b/session.jsonl", message)
        response = {"type": "PLANNER_RESPONSE", "created_at": NOW, "step_index": 1,
                    "input_tokens": 3, "cache_read_tokens": 12, "output_tokens": 5}
        self.log(".gemini/antigravity-cli/brain/a/.system_generated/logs/transcript.jsonl", response, response)
        self.log(".gemini/antigravity/brain/b/.system_generated/logs/transcript.jsonl", response)
        self.log(".gemini/antigravity/brain/b/.system_generated/logs/transcript_full.jsonl", response)

        report = quota.overview(self.records)
        self.inputs.assert_not_called()
        codex, agy, claude = report["usage"][:3]
        self.assertEqual([row["total_tokens"] for row in report["usage"][:3]], [44, 40, 15])
        self.assertEqual([row["status"] for row in report["usage"][:3]], ["available"] * 3)
        self.assertEqual([day["tokens"] for day in codex["daily"]], [None, None, None, None, 10, 20, 14])
        self.assertEqual((codex["tokens_per_day"], codex["rate_days"]), (15, 2))
        self.assertIsNone(agy["tokens_per_day"])
        self.assertIsNone(claude["tokens_per_day"])
        self.assertTrue(all(row["five_hour"] is None for row in report["pools"]))

    def test_scan_budget_keeps_complete_recent_rows_and_flags_partial(self):
        rows = [codex_usage(NOW - 2 * DAY, 8, 2, 10), codex_usage(NOW - DAY, 15, 5, 30)]
        self.log("codex-profile/sessions/rollout-older.jsonl", codex_usage(NOW - 3 * DAY, 7, 1, 8), mtime=NOW - DAY)
        self.log("codex-profile/sessions/rollout-newest.jsonl", {"padding": "a" * 200}, *rows)
        tail_budget = sum(len(json.dumps(row)) + 1 for row in rows) + 8
        with patch.object(quota, "MAX_FILES", 1), patch.object(quota, "MAX_BYTES", tail_budget):
            codex = quota.overview(self.records)["usage"][0]
        self.assertEqual(codex["status"], "partial")
        self.assertEqual(codex["total_tokens"], 30)
        self.assertIsNone(codex["tokens_per_day"])

    def test_codex_budget_leaves_space_for_all_seven_days(self):
        for age in range(7):
            stamp = NOW - age * DAY
            day = datetime.fromtimestamp(stamp).date()
            if age == 3:
                location = f"archived_sessions/rollout-{day.isoformat()}T12-00-00-archived.jsonl"
            else:
                location = f"sessions/{day:%Y/%m/%d}/rollout-{age}.jsonl"
            self.log(f"codex-profile/{location}", {"padding": "a" * 600},
                     codex_usage(stamp, 10, age, 10 + age), mtime=NOW + 1)
        today = datetime.fromtimestamp(NOW).strftime("%Y/%m/%d")
        for index in range(8):
            self.log(f"codex-profile/sessions/{today}/rollout-busy-{index}.jsonl", {"padding": "a" * 600},
                     codex_usage(NOW, 500, index, 500 + index), mtime=NOW)

        # Every old rollout was modified today, and there is room for only seven tails.
        with patch.object(quota, "MAX_FILES", 7), patch.object(quota, "MAX_BYTES", 7 * 340):
            codex = quota.overview(self.records)["usage"][0]
        self.assertEqual(codex["status"], "partial")
        self.assertEqual([day["tokens"] for day in codex["daily"]], [16, 15, 14, 13, 12, 11, 10])
        self.assertIsNone(codex["tokens_per_day"])

    def test_unreadable_or_malformed_usage_does_not_look_complete(self):
        path = self.log("claude-profile/projects/a/session.jsonl")
        path.write_text('{"type":"assistant","usage":bad}\n', encoding="utf-8")
        claude = quota.overview(self.records)["usage"][2]
        self.assertEqual(claude["status"], "partial")
        self.assertIsNone(claude["total_tokens"])
