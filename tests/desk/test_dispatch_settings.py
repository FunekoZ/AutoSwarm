"""Exercise revision-checked dispatch edits and their real consumers offline."""
import json
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from autoswarm import cli, dispatch, engine, platform
from autoswarm.desk import dispatch_settings
from autoswarm.records import Records, SwarmError, read_json, write_json
try:
    from autoswarm_test_support import cleanup_temporary
except ImportError:
    from tests.autoswarm_test_support import cleanup_temporary


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/provider.py"


class DeskDispatchSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.records = Records(self.root / "state")
        self.path = self.records.home / "config.json"
        self.trace = self.root / "native.jsonl"
        self.config = {
            "providers": {"codex": {"command": [sys.executable, str(FIXTURE), "codex"],
                                    "args": ["--selection-trace=" + str(self.trace)]}},
            "unrelated": {"preserve": True},
            "dispatch": {
                "ask_first": "Original confirmation rule",
                "extra_setting": {"preserve": True},
                "limits": {"codex": {"stop_5h": 1, "retired": 2}},
                "tools": {"codex": {"enabled": True, "billing": "plan", "models_off": ["retired"], "extra": 1},
                          "claude": {"enabled": True, "billing": "metered", "private": 2}},
                "roles": [
                    {"id": "lead", "name": "Lead", "models": [{"tool": "codex", "model": "fixture-1"}]},
                    {"id": "ordinary", "name": "Worker", "pick": "order", "fallback": "lead", "extra": 3,
                     "models": [{"tool": "codex", "family": "fixture", "effort": "low", "extra": 4},
                                {"tool": "codex", "model": "fixture-1", "extra": 5}]},
                    {"id": "secretary", "coordination": {"prefer_same_tool": True}, "models": [{"tool": "lead"}]},
                    {"id": "custom", "models": [{"tool": "lead"}]},
                ],
            },
        }
        write_json(self.path, self.config)

    def tearDown(self):
        calls = list(self.records.calls())
        for _, task in calls:
            engine.cancel(self.records, task["call_id"])
        deadline = time.monotonic() + 10
        while any(platform.running(read_json(path / "handle.json")) for path, _ in calls) and time.monotonic() < deadline:
            time.sleep(.01)
        cleanup_temporary(self.temporary, deadline)

    def test_load_is_read_only_and_exposes_raw_bundled_markdown(self):
        with patch("autoswarm.dispatch_inputs.read", side_effect=AssertionError("Desk must not probe providers")):
            state = dispatch_settings.load(self.records)
        self.assertEqual(set(state), {"revision", "settings", "guides"})
        self.assertEqual(set(state["guides"]), {"lead", "ordinary", "secretary"})
        self.assertEqual(state["guides"]["lead"], dispatch.guide_markdown("lead"))
        self.assertIn(dispatch.ROLE_SELECTION_MARKER, state["guides"]["lead"])
        self.assertEqual(state["settings"]["tools"]["claude"]["billing"], "metered")
        self.assertNotIn("private", state["settings"]["tools"]["claude"])
        self.assertEqual(state["settings"]["limits"]["codex"], {"stop_5h": 1, "stop_weekly": 1})
        self.assertEqual(self.records.config(), self.config)

    def test_save_merges_editable_fields_and_preserves_unrelated_configuration(self):
        state = dispatch_settings.load(self.records)
        previous = deepcopy(state)
        config = self.records.config()
        config["unrelated"]["concurrent"] = True
        write_json(self.path, config)
        role = state["settings"]["roles"][1]
        role.update(what="Use for routine work only", fallback="ask")
        role["models"].reverse()
        role["models"][0]["priority"] = 2
        role["models"][1]["effort"] = "high"
        role["models"].append({"tool": "lead", "priority": 1})
        state["settings"]["roles"][2]["coordination"] = {"prefer_same_tool": False, "prefer_group_dispatch": True}
        state["settings"]["ask_first"] = "Ask before sending"
        state["settings"]["limits"]["codex"]["stop_weekly"] = 8
        state["guides"]["ordinary"] = "# Local ordinary guide\n"
        fresh = dispatch_settings.save(self.records, state)
        self.assertEqual(fresh, dispatch_settings.load(self.records))
        self.assertNotEqual(fresh["revision"], previous["revision"])
        saved = self.records.config()
        self.assertEqual(saved["unrelated"], {"preserve": True, "concurrent": True})
        self.assertEqual(saved["providers"], self.config["providers"])
        value = saved["dispatch"]
        self.assertEqual(value["tools"], self.config["dispatch"]["tools"])
        self.assertEqual(value["extra_setting"], self.config["dispatch"]["extra_setting"])
        self.assertEqual(value["limits"]["codex"], {"stop_5h": 1, "retired": 2, "stop_weekly": 8})
        worker = value["roles"][1]
        self.assertEqual(worker["extra"], 3)
        self.assertEqual([row.get("extra") for row in worker["models"]], [5, 4, None])
        self.assertEqual(worker["guide"], state["guides"]["ordinary"])
        self.assertNotIn("guide", value["roles"][0])
        self.assertEqual(value["roles"][2]["coordination"], state["settings"]["roles"][2]["coordination"])
        with self.assertRaisesRegex(SwarmError, "changed") as stale:
            dispatch_settings.save(self.records, previous)
        self.assertEqual(stale.exception.code, "dispatch_settings_conflict")

    def test_invalid_and_unauthorized_updates_do_not_write(self):
        def role_name(state):
            state["settings"]["roles"][0]["name"] = "Unapproved rename"

        def billing(state):
            state["settings"]["tools"]["claude"]["billing"] = "plan"

        def threshold(state):
            state["settings"]["limits"]["codex"]["stop_5h"] = True

        def lead_marker(state):
            state["guides"]["lead"] = "A guide without its template marker"

        def foreign_role(state):
            state["guides"]["../other"] = "outside the allowed guide set"

        def bad_priority(state):
            state["settings"]["roles"][1]["models"][0]["priority"] = 0

        def added_role(state):
            state["settings"]["roles"].append({"id": "extra"})

        def bad_preference(state):
            state["settings"]["roles"][2]["coordination"] = {"prefer_group_dispatch": "yes"}

        original = self.path.read_bytes()
        for edit in (role_name, billing, threshold, lead_marker, foreign_role, bad_priority, added_role, bad_preference):
            state = dispatch_settings.load(self.records)
            with self.subTest(edit=edit.__name__):
                edit(state)
                with self.assertRaises(SwarmError) as failed:
                    dispatch_settings.save(self.records, state)
                self.assertEqual(failed.exception.code, "invalid_dispatch_config")
                self.assertEqual(self.path.read_bytes(), original)

    def test_concurrent_edits_cannot_overwrite_one_another(self):
        state = dispatch_settings.load(self.records)

        def edit(text):
            try:
                return dispatch_settings.save(self.records, {"revision": state["revision"], "settings": {"ask_first": text}})
            except SwarmError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(edit, ["first", "second"]))
        self.assertEqual(results.count("dispatch_settings_conflict"), 1)
        winner, = [result for result in results if isinstance(result, dict)]
        self.assertEqual(dispatch_settings.load(self.records), winner)

    def test_legacy_import_does_not_clear_local_guide(self):
        state = dispatch_settings.load(self.records)
        state["guides"]["ordinary"] = "# Desk role override\n"
        dispatch_settings.save(self.records, state)
        legacy = self.root / "legacy.json"
        write_json(legacy, self.config["dispatch"])
        dispatch.import_settings(self.records, legacy)
        self.assertEqual(dispatch_settings.load(self.records)["guides"]["ordinary"], "# Desk role override\n")

    def test_cli_and_real_initial_prompts_use_saved_guides_and_reset(self):
        state = dispatch_settings.load(self.records)
        state["settings"]["roles"][1]["what"] = "Choose this for a small patch only"
        state["settings"]["roles"][1]["models"][0]["effort"] = "high"
        state["settings"]["ask_first"] = "Require confirmation for paid requests"
        state["guides"]["lead"] = "# Customized lead\n\n" + dispatch.ROLE_SELECTION_MARKER
        state["guides"]["ordinary"] = "# Customized worker\n"
        dispatch_settings.save(self.records, state)

        role = cli.dispatch(cli.parse_args(["roles", "--role", "ordinary"]), self.records)
        self.assertEqual(role["instructions"], "# Customized worker\n")
        snapshot = {"codex": {"models": ["fixture-1"], "pools": {"codex": {
            "five_hour": {"left": 53, "reset": time.time() + 300}, "weekly": None, "stale": False,
        }}}}
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot):
            for role_id in ("lead", "ordinary"):
                command = cli.parse_args(["run", "--role", role_id, "--cwd", str(self.root), "work"])
                result = cli.dispatch(command, self.records)
                self.assertEqual(result["outcome"], "completed", result)
        messages = [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]
        lead, child = [event["params"] for event in messages if event.get("method") == "turn/start"]
        self.assertIn("# Customized lead", lead["input"][0]["text"])
        self.assertIn("Choose this for a small patch only", lead["input"][0]["text"])
        self.assertIn("Require confirmation for paid requests", lead["input"][0]["text"])
        self.assertNotIn(dispatch.ROLE_SELECTION_MARKER, lead["input"][0]["text"])
        self.assertIn("# Customized worker", child["input"][0]["text"])
        self.assertNotIn("# Customized lead", child["input"][0]["text"])
        self.assertNotIn("Require confirmation", child["input"][0]["text"])
        self.assertEqual(child["effort"], "high")
        latest = dispatch_settings.load(self.records)
        reset = dispatch_settings.save(self.records, {"revision": latest["revision"], "settings": {},
                                                     "guides": {"lead": None, "ordinary": dispatch.guide_markdown("ordinary")}})
        self.assertEqual(reset["guides"]["lead"], dispatch.guide_markdown("lead"))
        self.assertEqual(reset["guides"]["ordinary"], dispatch.guide_markdown("ordinary"))
        for saved in self.records.config()["dispatch"]["roles"]:
            self.assertNotIn("guide", saved)

    def test_revision_cannot_be_reused_in_another_record_home(self):
        other = Records(self.root / "separate")
        write_json(other.home / "config.json", self.config)
        state = dispatch_settings.load(self.records)
        self.assertNotEqual(state["revision"], dispatch_settings.load(other)["revision"])
        with self.assertRaises(SwarmError) as conflict:
            dispatch_settings.save(other, state)
        self.assertEqual(conflict.exception.code, "dispatch_settings_conflict")
        self.assertEqual(other.config(), self.config)

    def test_unconfigured_home_has_an_identifiable_error(self):
        other = Records(self.root / "unconfigured")
        with self.assertRaises(SwarmError) as disabled:
            dispatch_settings.load(other)
        self.assertEqual(disabled.exception.code, "dispatch_not_configured")
        self.assertFalse((other.home / "config.json").exists())
