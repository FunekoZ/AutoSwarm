"""Exercise revision-checked dispatch edits and their real consumers offline."""
import json
import os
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
CUSTOM_ID = "custom_a2b974a8774d489d822615682fd0b7cf"
CONFIGURED_WORKER_MODELS = [
    {"tool": "codex", "family": "astra", "effort": "xhigh", "priority": 1},
    {"tool": "codex", "family": "sol", "effort": "xhigh", "priority": 2},
    {"tool": "agy", "family": "neon", "effort": "xhigh", "priority": 3},
]


class DeskDispatchSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.records = Records(self.root / "state")
        self.path = self.records.home / "config.json"
        self.trace = self.root / "native.jsonl"
        env = {key: value for key, value in os.environ.items() if not key.startswith("AUTOSWARM_")
               and key not in {"CODEX_THREAD_ID", "CLAUDE_SESSION_ID", "CLAUDECODE"}}
        environment = patch.dict(os.environ, env, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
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
        self.assertEqual(set(state), {"revision", "settings", "guides", "defaults"})
        self.assertEqual(set(state["guides"]), {"lead", "ordinary", "secretary", "custom"})
        self.assertEqual(state["guides"]["custom"], "")
        self.assertTrue(all(role["enabled"] for role in state["settings"]["roles"]))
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
        self.assertNotIn("coordination", state["settings"]["roles"][2])
        self.assertIn("同一工具", state["guides"]["secretary"])
        self.assertNotIn("整组", state["guides"]["secretary"])
        state["guides"]["secretary"] = "Collect progress and send one report."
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
        self.assertNotIn("coordination", value["roles"][2])
        self.assertEqual(value["roles"][2]["guide"], state["guides"]["secretary"])
        self.assertEqual(dispatch.role_guide(saved, "secretary")["instructions"], state["guides"]["secretary"])
        with self.assertRaisesRegex(SwarmError, "changed") as stale:
            dispatch_settings.save(self.records, previous)
        self.assertEqual(stale.exception.code, "dispatch_settings_conflict")

    def test_invalid_and_unauthorized_updates_do_not_write(self):
        def role_name(state):
            state["settings"]["roles"][0]["name"] = "  worker "

        def blank_name(state):
            state["settings"]["roles"][0]["name"] = " \n "

        def remove_lead(state):
            del state["settings"]["roles"][0]

        def disable_lead(state):
            state["settings"]["roles"][0]["enabled"] = False

        def invalid_enabled(state):
            state["settings"]["roles"][1]["enabled"] = 1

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
            state["settings"]["roles"].append({"id": "extra", "name": "Extra", "models": [{"tool": "lead"}]})

        def no_candidates(state):
            state["settings"]["roles"][1]["models"].clear()

        def empty_lead(state):
            state["settings"]["roles"][0]["models"].clear()

        def bad_preference(state):
            state["settings"]["roles"][2]["coordination"] = {"prefer_group_dispatch": "yes"}

        original = self.path.read_bytes()
        for edit in (role_name, blank_name, remove_lead, disable_lead, invalid_enabled, billing, threshold,
                     lead_marker, foreign_role, bad_priority, added_role, no_candidates, empty_lead, bad_preference):
            state = dispatch_settings.load(self.records)
            with self.subTest(edit=edit.__name__):
                edit(state)
                with self.assertRaises(SwarmError) as failed:
                    dispatch_settings.save(self.records, state)
                self.assertEqual(failed.exception.code, "invalid_dispatch_config")
                self.assertEqual(self.path.read_bytes(), original)

    def test_role_order_add_delete_rename_enable_and_custom_guide_round_trip(self):
        with patch("autoswarm.dispatch_inputs.read", side_effect=AssertionError("Desk must not probe providers")):
            state = dispatch_settings.load(self.records)
            lead, ordinary, _, legacy = state["settings"]["roles"]
            ordinary.update(name="  Routine work  ", enabled=False)
            ordinary["models"].reverse()
            custom = {"id": CUSTOM_ID, "name": "New role", "models": [{"tool": "lead"}]}
            state["settings"]["roles"] = [legacy, custom, ordinary, lead]
            state["guides"][CUSTOM_ID] = "## My custom role\nRead the workspace first.\n"
            fresh = dispatch_settings.save(self.records, state)

        saved = self.records.config()["dispatch"]
        self.assertEqual([role["id"] for role in saved["roles"]], ["custom", CUSTOM_ID, "ordinary", "lead"])
        self.assertEqual(fresh, dispatch_settings.load(self.records))
        self.assertTrue(fresh["settings"]["roles"][1]["enabled"])
        self.assertEqual(saved["roles"][1]["guide"], state["guides"][CUSTOM_ID])
        self.assertNotIn("secretary", fresh["guides"])
        self.assertEqual(saved["roles"][2]["name"], "Routine work")
        self.assertFalse(saved["roles"][2]["enabled"])
        self.assertEqual((saved["roles"][2]["pick"], saved["roles"][2]["extra"]), ("order", 3))
        self.assertEqual([model["extra"] for model in saved["roles"][2]["models"]], [5, 4])
        for key in ("tools", "limits", "ask_first", "extra_setting"):
            self.assertEqual(saved[key], self.config["dispatch"][key])

        restored = dispatch_settings.save(self.records, {"revision": fresh["revision"], "settings": {},
                                                        "guides": {CUSTOM_ID: "  "}})
        self.assertEqual(restored["guides"][CUSTOM_ID], "")
        self.assertNotIn("guide", self.records.config()["dispatch"]["roles"][1])

    def test_packaged_defaults_match_the_documented_example(self):
        example = Path(__file__).resolve().parents[2] / "docs/examples/dispatch.json"
        defaults = read_json(dispatch_settings.DEFAULTS_PATH)
        self.assertEqual(defaults, read_json(example))
        self.assertFalse(any(tool["enabled"] for tool in defaults["tools"].values()))
        self.assertEqual([(r["id"], r["name"]) for r in defaults["roles"]],
                         [("lead", "主智能体"), ("ordinary", "常规任务"), ("frontend", "前端文档"), ("mechanical", "机械工作")])
        self.assertEqual({p.stem for p in dispatch.ROLE_DIR.glob("*.md")}, dispatch.BUILTIN_ROLES)
        for role in defaults["roles"]:
            with self.subTest(role=role["id"]):
                self.assertEqual(role["fallback"], "lead")
                lead = role["id"] == "lead"
                self.assertEqual(role.get("enabled", True), lead)
                self.assertEqual(role["models"], [{"tool": "lead", "priority": 1}] if lead else [])

    def test_imported_defaults_only_dispatch_the_lead_and_never_probe(self):
        def invoke(*args):
            return cli.dispatch(cli.parse_args(list(args)), self.records)

        with patch("autoswarm.dispatch_inputs.read", side_effect=AssertionError("Unexpected probe")):
            invoke("config", "--import-dispatch", str(dispatch_settings.DEFAULTS_PATH))
            state = invoke("desk", "dispatch")
            for source in ("settings", "defaults"):
                rows = state[source]["roles"]
                self.assertEqual([(r["id"], r["enabled"], r["models"]) for r in rows], [
                    ("lead", True, [{"tool": "lead", "priority": 1}]),
                    ("ordinary", False, []), ("frontend", False, []), ("mechanical", False, []),
                ])
            for args in (("roles",), ("roles", "--summary")):
                self.assertEqual([row["id"] for row in invoke(*args)["roles"]], ["lead"])
            result = invoke("run", "--no-parent", "--role", "lead", "--cwd", str(self.root), "in host")
            self.assertEqual(result["decision"], "lead")
            self.assertFalse(result["fallback"])
            self.assertEqual([c["tool"] for c in result["candidates"]], ["lead"])
            for role in state["settings"]["roles"][1:]:
                for args in (("preview", "--role", role["id"]), ("run", "--role", role["id"], "--no-parent", "work")):
                    with self.subTest(args=args), self.assertRaises(SwarmError) as exc:
                        invoke(*args)
                    self.assertEqual(exc.exception.code, "role_disabled")
            self.assertEqual(list(self.records.calls()), [])

    def test_disabled_empty_role_can_be_saved_but_enabling_requires_a_candidate(self):
        state = dispatch_settings.load(self.records)
        state["settings"]["roles"][1].update(models=[], enabled=False)
        saved = dispatch_settings.save(self.records, state)
        self.assertEqual(saved, dispatch_settings.load(self.records))
        self.assertEqual(saved["settings"]["roles"][1]["models"], [])
        before = self.path.read_bytes()
        saved["settings"]["roles"][1]["enabled"] = True
        with self.assertRaisesRegex(SwarmError, "needs a candidate"):
            dispatch_settings.save(self.records, saved)
        self.assertEqual(before, self.path.read_bytes())
        saved["settings"]["roles"][1]["models"] = [{"tool": "lead", "priority": 1}]
        dispatch_settings.save(self.records, saved)
        self.assertEqual(dispatch.preview(self.records.config(), "ordinary")["decision"], "lead")

    def test_configured_preview_selects_latest_version_within_each_family_in_order(self):
        defaults = read_json(dispatch_settings.DEFAULTS_PATH)
        defaults["roles"][1].update(enabled=True, models=CONFIGURED_WORKER_MODELS)
        for tool in ("codex", "agy"):
            defaults["tools"][tool].update(enabled=True, billing="plan")
        astra = ["gpt-6.9-astra", "gpt-6.10-astra"]
        sol = ["gpt-7.10-sol", "gpt-7.9-sol"]
        neon = ["gemini-4.9-neon-xhigh", "gemini-4.10-neon-xhigh"]
        other = ["gemini-5-neon-high", "gemini-6-pro-xhigh"]
        inputs = {
            "codex": {"pools": {"codex": {"five_hour": {"left": 50}}}},
            "agy": {"pools": {"gemini": {"five_hour": {"left": 50}}}},
        }
        cases = [
            (astra + sol, neon + other, astra[1]),
            (sol, neon + other, sol[0]),
            ([], neon + other, neon[1]),
            ([], other, None),
        ]
        with patch("autoswarm.dispatch_inputs.read", return_value=inputs):
            for codex, agy, expected in cases:
                with self.subTest(expected=expected):
                    inputs["codex"]["models"] = codex
                    inputs["agy"]["models"] = agy
                    result = dispatch.preview({"dispatch": defaults}, "ordinary")
                    selected = [row["model"] for row in result["candidates"] if row["selected"]]
                    self.assertEqual(selected, [expected] if expected else [])
                    self.assertEqual(result["decision"], "external" if expected else "lead")

    def test_default_restoration_never_adds_same_host_candidates_to_workers(self):
        lead = {"id": "lead", "models": [{"tool": "lead"}]}
        write_json(self.path, {"dispatch": {"tools": {}, "roles": [lead]}})
        state = dispatch_settings.load(self.records)
        lead, *workers = state["defaults"]["roles"]
        self.assertTrue(lead["enabled"])
        self.assertEqual(lead["models"], [{"tool": "lead", "priority": 1}])
        self.assertEqual([(role["enabled"], role["models"]) for role in workers], [(False, [])] * 3)

    def test_default_restoration_is_scoped_and_handles_missing_tools(self):
        config = self.records.config()
        policy = config["dispatch"]
        del policy["tools"]["claude"]
        policy["tools"]["codex"]["enabled"] = False
        policy["roles"][1].update(pick="spare", enabled=False, guide="# Local override")
        write_json(self.path, config)
        state = dispatch_settings.load(self.records)
        defaults = state["defaults"]
        default_roles = {role["id"]: role for role in defaults["roles"]}
        self.assertEqual(set(default_roles), dispatch.BUILTIN_ROLES)
        for role_id in dispatch.BUILTIN_ROLES - {"lead"}:
            self.assertFalse(default_roles[role_id]["enabled"], role_id)
            self.assertEqual(default_roles[role_id]["models"], [], role_id)
        self.assertEqual(defaults["guides"]["ordinary"], dispatch.guide_markdown("ordinary"))
        self.assertEqual(state["guides"]["ordinary"], "# Local override")

        roles = state["settings"]["roles"]
        roles[1] = default_roles["ordinary"]
        roles.append(default_roles["frontend"])
        fresh = dispatch_settings.save(self.records, {"revision": state["revision"], "settings": {"roles": roles},
                                                      "guides": {"ordinary": defaults["guides"]["ordinary"]}})
        saved = self.records.config()["dispatch"]
        self.assertEqual(saved["roles"][1]["pick"], "order")
        self.assertFalse(saved["roles"][1]["enabled"])
        self.assertEqual(saved["roles"][1]["models"], [])
        self.assertEqual(saved["roles"][-1]["models"], [])
        self.assertFalse(saved["roles"][-1]["enabled"])
        self.assertEqual(saved["roles"][1]["extra"], 3)
        self.assertNotIn("guide", saved["roles"][1])
        self.assertEqual(saved["roles"][0], policy["roles"][0])
        self.assertNotIn("coordination", saved["roles"][2])
        self.assertEqual(saved["roles"][2]["guide"], state["guides"]["secretary"])
        self.assertEqual(saved["roles"][3], policy["roles"][3])
        for key in ("tools", "limits", "ask_first", "extra_setting"):
            self.assertEqual(saved[key], policy[key])

        write = {"revision": fresh["revision"], "settings": {"ask_first": defaults["ask_first"]}}
        reset = dispatch_settings.save(self.records, write)
        self.assertEqual(reset["settings"]["ask_first"], defaults["ask_first"])
        self.assertEqual(self.records.config()["dispatch"], {**saved, "ask_first": defaults["ask_first"]})

    def test_transfer_policy_follows_lead_without_replacing_models_or_fallback(self):
        original = self.records.config()["dispatch"]["roles"][0]
        state = dispatch_settings.load(self.records)
        self.assertEqual(state["defaults"]["roles"][0]["transfer_mode"], "ask")
        for mode, rule in (("auto", "自行决定"), ("off", "主智能体不转移"), ("ask", "--confirmed")):
            state["settings"]["roles"][0]["transfer_mode"] = mode
            state = dispatch_settings.save(self.records, state)
            config = self.records.config()
            expected = original if mode == "ask" else dict(original, transfer_mode=mode)
            self.assertEqual(config["dispatch"]["roles"][0], expected)
            self.assertIn(rule, dispatch.preview(config)["instructions"])
            self.assertNotIn("lead-transfer", dispatch.role_guide(config, "ordinary")["instructions"])
        for index, value in ((0, True), (0, "manual"), (1, "auto")):
            state = dispatch_settings.load(self.records)
            state["settings"]["roles"][index]["transfer_mode"] = value
            with self.assertRaises(SwarmError):
                dispatch_settings.save(self.records, state)
            self.assertEqual(self.records.config(), config)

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
            if saved["id"] in dispatch.BUILTIN_ROLES:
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
