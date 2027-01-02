from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from autoswarm.desk import provider_usage, quota


class ProviderUsageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        environment = patch.dict(os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.today = datetime(2026, 9, 20, 12)
        self.now = self.today.timestamp()
        self.days = [(self.today - timedelta(days=age)).date() for age in range(6, -1, -1)]

    def stamp(self, day=0, scale=1):
        return int((self.today + timedelta(days=day)).timestamp() * scale)

    def iso(self, day=0):
        return datetime.fromtimestamp(self.stamp(day), timezone.utc).isoformat()

    def write(self, name, rows):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(row if isinstance(row, str) else json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        os.utime(path, (self.now, self.now))
        return path

    def read(self, tool, **kwargs):
        return provider_usage.read(tool, self.home, self.days, self.now, **kwargs)

    def assert_total(self, tool, total, status="available", **kwargs):
        row = self.read(tool, **kwargs)
        self.assertEqual((row["status"], row["total_tokens"]), (status, total), row)
        return row

    def test_copilot_uses_request_records_and_native_event_dates(self):
        def event(day, key, in_tokens, out_tokens, cached=0):
            return {
                "type": "session.usage_record", "id": "wrapper-" + key, "timestamp": self.iso(day),
                "data": {"usage": {"apiCallId": key, "inputTokens": in_tokens, "outputTokens": out_tokens, "cacheReadTokens": cached}},
            }

        duplicate = event(-2, "r1", 80, 20, 75)
        self.write(".copilot/session-state/s1/events.jsonl", [
            duplicate, event(-1, "r2", 120, 80), event(-8, "old", 9, 9),
            {"type": "session.shutdown", "data": {"modelMetrics": {"model": {"totalTokens": 9000}}}},
        ])
        self.write(".copilot/session-state/fork/events.jsonl", [duplicate])
        row = self.assert_total("copilot", 300)
        self.assertEqual([day["tokens"] for day in row["daily"]], [None, None, None, None, 100, 200, None])
        self.assertEqual((row["rate_days"], row["tokens_per_day"]), (2, 150))

    def test_grok_ignores_context_window_and_duplicate_completion(self):
        def update(kind, usage, **kwargs):
            return {
                "timestamp_us": self.stamp(-1, 1_000_000), "method": "session/update",
                "params": {"update": {"sessionUpdate": kind, "usage": usage, **kwargs}},
            }

        completed = update("turn_completed", {"inputTokens": 140, "outputTokens": 25, "cachedReadTokens": 135}, turnId="turn")
        self.write(".grok/sessions/wd/s1/updates.jsonl", [
            update("usage_update", {}, totalTokens=40000),
            completed, completed,
        ])
        self.assert_total("grok", 165)

    def test_codebuddy_completion_fragments_share_a_model_response(self):
        transcript = self.write(".codebuddy/projects/p/s1.jsonl", [
            {"type": "reasoning", "timestamp": self.stamp(-1, 1000), "providerData": {"messageId": "m1"},
             "message": {"usage": {"input_tokens": 3, "output_tokens": 1, "cache_read_input_tokens": 20}}},
            {"type": "message", "role": "assistant", "timestamp": self.stamp(-1, 1000), "providerData": {"messageId": "m1"},
             "message": {"usage": {"input_tokens": 3, "output_tokens": 7, "cache_read_input_tokens": 20, "cache_creation_input_tokens": 4}}},
            {"type": "function_call", "timestamp": self.iso(-1),
             "providerData": {"messageId": "m2", "usage": {"inputTokens": 30, "outputTokens": 6, "cacheReadTokens": 25}}},
        ])
        self.assert_total("codebuddy", 70)
        # A file is reparsed when its signature changes even within the same refresh interval.
        with transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({
                "id": "m3", "type": "message", "timestamp": self.stamp(0, 1000), "message": {"usage": {"output_tokens": 3}},
            }) + "\n")
        self.assert_total("codebuddy", 73)

    def test_muse_reads_retained_records_subagents_and_private_profile(self):
        def completed(key, input_tokens, output_tokens):
            return {
                "id": key, "recorded_at": self.stamp(-1, 1_000_000), "payload_type": "runtime.session",
                "payload": {"kind": "run", "source_run_record_id": key,
                            "event": {"kind": "model_completed", "usage": {
                                "input_tokens": input_tokens, "output_tokens": output_tokens,
                                "cached_tokens": 200, "reasoning_tokens": 6,
                            }}},
            }
        base = "swarm/native-profiles/local/data/muse/sessions/2026/09/19/s1"
        event = completed("m1", 300, 40)
        self.write(f"{base}/session.jsonl", [event, {"retained_frame": "example", "children": [{"record_json": json.dumps(event)}]}])
        self.write(f"{base}/subagent/s2/session.jsonl", [completed("m2", 85, 15)])
        self.write(f"{base}/approval-review/not-native-timed.jsonl", [completed("ignore", 80, 20)])
        self.assert_total("muse", 440, autoswarm_home=self.home / "swarm")

    def test_kimi_old_and_new_records_can_coexist_without_double_counting(self):
        timestamp = self.stamp(-1, 1000)
        usage = {"inputOther": 10, "output": 8, "inputCacheRead": 80, "inputCacheCreation": 2}

        def step(at, key):
            return {"type": "context.append_loop_event", "time": at, "event": {"type": "step.end", "messageId": key, "usage": usage}}

        def recorded(at, scope="turn"):
            return {"type": "usage.record", "time": at, "usageScope": scope, "model": "kimi-code/example", "usage": usage}

        root = ".kimi-code/sessions/w"
        modern = [step(timestamp - 3, "old-step"), step(timestamp - 2, "wire-1.4"), recorded(timestamp - 2),
                  recorded(timestamp), step(timestamp + 1, "wire-1.5"), recorded(timestamp + 2, "session")]
        self.write(f"{root}/s1/agents/main/wire.jsonl", modern)
        self.write(f"{root}/fork/agents/main/wire.jsonl", modern)
        self.write(f"{root}/s1/agents/subagent-agent-0/wire.jsonl", [recorded(timestamp), step(timestamp + 1, "child")])
        self.write(".kimi/sessions/w/s1/wire.jsonl", [
            {"timestamp": self.stamp(-2), "message": {"type": "StatusUpdate", "payload": {"message_id": "legacy",
             "token_usage": {"input_other": 10, "input_cache_read": 5, "input_cache_creation": 5, "output": 3}}}},
            {"timestamp": self.stamp(-2), "message": {"type": "StatusUpdate", "payload": {"context_tokens": 12_000}}},
        ])
        self.assert_total("kimi", 523)

    def test_jiuwen_uses_turn_entries_without_adding_cached_input_twice(self):
        latest = {"event_type": "chat.usage_summary", "timestamp": self.stamp(-1), "event_id": "provider-1",
                  "usage": {"input_tokens": 300, "output_tokens": 20, "cache_tokens": 130}}
        self.write(".jiuwenswarm/agent/sessions/s1/history.jsonl", [
            latest, latest,
            {"event_type": "chat.usage_summary", "timestamp": self.stamp(-1), "event_id": "member-1", "role": "teammate",
             "usage": {"input_tokens": 200, "output_tokens": 40, "cache_tokens": 180}},
        ])
        self.write(".jiuwenswarm/agent/sessions/s1/subagents/s2/history.jsonl", [
            latest, {"event_type": "chat.usage_summary", "timestamp": self.stamp(-1), "id": "s2-r1",
                     "usage": {"input_tokens": 40, "output_tokens": 3}}
        ])
        self.write(".jiuwenswarm/agent/sessions/s3/history.json", [json.dumps([
            {"event_type": "chat.usage_summary", "timestamp": self.stamp(-2), "usage": {"total_tokens": 17}},
            {"event_type": "chat.usage_summary", "timestamp": self.stamp(-1), "session_usage": {"total_tokens": 10000}},
            {"event_type": "context.usage", "timestamp": self.stamp(-1), "usage": {"total_tokens": 10000}},
        ])])
        self.assert_total("jiuwen", 620)

    def test_dsh_migrations_forks_attempts_and_compaction(self):
        counts = {"inputTokens": 1, "cacheReadTokens": 20, "cacheWriteTokens": 3, "outputTokens": 4, "reasoningTokens": 3}
        attempt = {"type": "assistant/attempt", "seq": 1, "time": self.stamp(-1, 1000),
                   "data": {"stream": [{"type": "chunk", "chunk": {"type": "usage", "usage": counts}}]}}
        assistant = {"type": "assistant/message", "seq": 2, "time": self.stamp(-1, 1000), "data": {
                     "usage": {**counts, "totalTokens": 28}, "stream": attempt["data"]["stream"]}}
        compaction = {"type": "compaction/summary", "seq": 4, "time": self.stamp(-1, 1000), "data": {"usage": {"totalTokens": 40}}}
        base = ".dsh/sessions/w"
        self.write(f"{base}/parent/session.jsonl", [assistant, compaction])
        self.write(f"{base}/parent/session.v4.jsonl", [{"type": "session", "isSeeded": False}, assistant, attempt])
        self.write(f"{base}/child/session.v4.jsonl", [{"type": "session", "isSeeded": True}, assistant,
                   {"type": "session/end-seed", "seq": 3, "data": {"inherited": True}}, compaction])
        self.assert_total("dsh", 96)

    def test_hermes_per_call_logs_are_partial_and_do_not_use_session_totals(self):
        stamp = (self.today - timedelta(days=1)).isoformat(sep=" ", timespec="seconds") + ",321"
        logged = (f"{stamp} INFO agent.conversation_loop: API call #2: model=example in=120 out=15 latency=2.0s cache=100/120")
        self.write(".hermes/logs/agent.log", [logged, f"{stamp} DEBUG root: Token usage: prompt=500, completion=50, total=550"])
        self.write(".hermes/logs/agent.log.1", [logged,
                   f"{stamp} INFO [abc123] agent.turn_usage: API call #3: model=example provider=p in=50 out=10 total=60 latency=1.0s"])
        # Hermes on Windows puts its default profile under LOCALAPPDATA.
        with patch.dict(os.environ, {"HERMES_HOME": str(self.home / ".hermes")}):
            row = self.assert_total("hermes", 195, "partial")
        self.assertEqual(row["detail"], "hermes_call_logs_only")
        self.assertIsNone(row["tokens_per_day"])

    def test_opencode_both_database_layouts_and_legacy_files(self):
        native = self.home / ".local/share/opencode/opencode.db"
        native.parent.mkdir(parents=True)
        with closing(sqlite3.connect(native)) as db, db:
            db.execute("CREATE TABLE session_message (id TEXT, type TEXT, time_created INTEGER, data TEXT)")
            db.execute("CREATE TABLE message (id TEXT, time_created INTEGER, data TEXT)")
            when = self.stamp(-1, 1000)
            modern = {"tokens": {"input": 5, "output": 8, "reasoning": 2, "cache": {"read": 100, "write": 20}}}
            old = {"role": "assistant", "tokens": {"input": 21, "output": 9, "reasoning": 3, "total": 30}}
            db.executemany("INSERT INTO session_message VALUES (?,?,?,?)", [
                ("s1", "assistant", when, json.dumps(modern)),
                ("s2", "compaction", when, json.dumps({"tokens": {"input": 19, "output": 1}})),
                ("user", "user", when, json.dumps(modern)),
            ])
            db.executemany("INSERT INTO message VALUES (?,?,?)", [("s1", when, json.dumps(old)), ("s3", when, json.dumps(old))])
        self.write(".local/share/opencode/storage/message/s1/msg-duplicate.json", [{**old, "id": "s3", "time": {"created": when}}])
        self.write(".local/share/opencode/storage/message/s1/msg-older.json", [{**old, "id": "old", "time": {"created": when}}])
        self.assert_total("opencode", 215)

    def test_nanobot_reads_custom_config_ledger_and_skips_estimates(self):
        root = self.home / "profile"
        root.mkdir()
        native = root / "llm_usage.sqlite3"
        with closing(sqlite3.connect(native)) as db, db:
            db.execute("""CREATE TABLE llm_calls (started_at_ms INTEGER, input_tokens INTEGER, output_tokens INTEGER,
                          total_tokens INTEGER, reported_tokens INTEGER, estimated_tokens INTEGER, cache_read_tokens INTEGER)""")
            db.executemany("INSERT INTO llm_calls VALUES (?,?,?,?,?,?,?)", [
                (self.stamp(-1, 1000), 300, 120, 420, 420, None, 290),
                (self.stamp(-2, 1000), 100, 110, 210, 0, 210, 90),
            ])
        original = native.read_bytes()
        self.assert_total("nanobot", None, "no_data")
        self.assert_total("nanobot", 420, "partial",
                          config={"providers": {"nanobot": {"args": ["--config", str(root / "config.json")]}}})
        self.assertEqual(native.read_bytes(), original)

    def test_no_local_data_and_invalid_records_stay_unknown(self):
        self.assert_total("cursor", None, "unsupported")
        self.assert_total("copilot", None, "no_data")
        self.write(".copilot/session-state/s1/events.jsonl", [
            '{"type":"session.usage_record",broken',
            {"type": "session.usage_record", "timestamp": self.iso(), "data": {"usage": {"inputTokens": -1}}},
            {"type": "session.usage_record", "timestamp": None, "data": {"usage": {"inputTokens": 80}}},
            {"type": "session.usage_record", "timestamp": self.iso(), "data": {"usage": {"inputTokens": 12}}},
        ])
        self.assert_total("copilot", 12, "partial")

    def test_scan_cap_reports_a_partial_result(self):
        for index in range(2):
            self.write(f".copilot/session-state/s{index}/events.jsonl", [{
                "type": "session.usage_record", "timestamp": self.iso(), "data": {"usage": {"inputTokens": 12}},
            }])
        with patch.object(quota, "MAX_FILES", 1):
            self.assert_total("copilot", 12, "partial")

    def test_dsh_missing_zstd_reports_partial_without_clearing_plain_usage(self):
        path = self.write(".dsh/sessions/w/compressed/session.v4.jsonl.zstd", ["sample"])
        self.write(".dsh/sessions/w/plain/session.v4.jsonl", [
            {"type": "assistant/message", "seq": 2, "time": self.stamp(-1, 1000), "data": {"usage": {"totalTokens": 20}}}
        ])
        with patch.object(provider_usage, "_zstd_data", side_effect=ImportError):
            row = self.assert_total("dsh", 20, "partial")
        self.assertEqual(row["detail"], "dsh_compressed_logs_require_python_314")
        try:
            from compression import zstd
        except ImportError:
            return
        record = {"type": "assistant/message", "seq": 1, "time": self.stamp(0, 1000),
                  "data": {"usage": {"totalTokens": 12}}}
        path.write_bytes(zstd.compress((json.dumps(record) + "\n").encode()))
        self.assert_total("dsh", 32)


if __name__ == "__main__":
    unittest.main()
