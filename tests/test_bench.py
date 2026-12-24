"""Fast checks of the replay, outcome checks, tiers and report. CI also runs a real Pi session."""

import json
import tempfile
import unittest
from pathlib import Path

from pi_agent_bench.catalog import RANKING, TIERS, Build, expand, tier
from pi_agent_bench.provider import APIS, stream
from pi_agent_bench.report import interval, load, verdict
from pi_agent_bench.suites import CORE, FEATURES, SUITES, results, stored_id, verify


def task(suite, name):
    return next(t for t in suite.tasks if t.name == name)


class SuiteTests(unittest.TestCase):
    def test_only_the_latest_tool_group_counts(self):
        messages = [
            {"role": "tool", "tool_call_id": "old", "content": "old"},
            {"role": "assistant", "content": ""},
            {"role": "tool", "tool_call_id": "source", "content": "one"},
            {"role": "tool", "tool_call_id": "test", "content": [{"type": "text", "text": "two"}]},
        ]
        self.assertEqual(results(messages), {"source": "one", "test": "two"})
        messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "log", "content": [
                {"type": "text", "text": 'stored with result_id "tr-123456789abc"'}]}]})
        self.assertEqual(stored_id(messages), "tr-123456789abc")

    def test_a_canned_answer_cannot_hide_a_missing_call(self):
        followup = task(FEATURES, "followup")
        requests = [{"messages": [{"role": "user", "content": followup.prompt}]}, {}]
        events = [{"type": "message_end", "message": {"role": "assistant", "content": followup.answer}}]
        with self.assertRaisesRegex(ValueError, "tool executions"):
            verify(followup, requests, events, Path.cwd())

    def test_a_wrong_result_fails_even_when_the_call_ran(self):
        followup = task(FEATURES, "followup")
        requests = [{"messages": [{"role": "user", "content": followup.prompt}], "tools": [{"name": "todo"}]},
                    {"messages": [{"role": "tool", "tool_call_id": "again", "content": "No tasks"}]}]
        events = [{"type": "tool_execution_end", "toolCallId": "again", "toolName": "todo", "isError": False}]
        with self.assertRaisesRegex(ValueError, "again returned"):
            verify(followup, requests, events, Path.cwd())

    def test_core_needs_no_extension_and_features_need_their_tools(self):
        self.assertEqual(CORE.requires, ())
        self.assertTrue(set(FEATURES.requires) <= set(tier("10")))
        self.assertFalse(set(FEATURES.requires) <= set(tier("popular")))
        self.assertEqual(set(SUITES), {"core", "features"})


class ProviderTests(unittest.TestCase):
    def test_the_search_step_takes_the_stored_id_in_both_apis(self):
        step = task(FEATURES, "search").steps[1]
        for api in APIS:
            with self.subTest(api=api):
                self.assertEqual(stream(api, step).count(b"$RESULT"), 1)

    def test_streams_end_like_the_real_apis(self):
        self.assertTrue(stream("openai-completions", "hi").endswith(b"data: [DONE]\n\n"))
        self.assertIn(b"event: message_stop", stream("anthropic-messages", "hi"))


class CatalogTests(unittest.TestCase):
    def test_tiers_are_nested_prefixes_of_the_ranking(self):
        self.assertEqual(len(set(RANKING)), len(RANKING))
        sizes = [len(tier(name)) for name in TIERS]
        self.assertEqual(sizes, sorted(sizes))
        self.assertEqual(tier("all"), RANKING)
        self.assertEqual(tier("solo:hooks"), ("hooks",))
        self.assertEqual(expand(["none", "solo"])[1:], [f"solo:{name}" for name in RANKING])
        with self.assertRaises(ValueError):
            tier("solo:missing")

    def test_a_build_must_match_the_ranking_and_hold_its_binaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entries = [{"name": name, "binary": "pi-rust-ext-extra" if name == "hooks" else "pi-rust-ext"}
                       for name in RANKING]
            (root / "marketplace.json").write_text(json.dumps({"extensions": entries}))
            (root / "pi-rust-ext").touch()
            with self.assertRaisesRegex(ValueError, "missing"):
                Build(root)
            (root / "pi-rust-ext-extra").touch()
            self.assertEqual(Build(root).command("hooks").name, "pi-rust-ext-extra")
            (root / "marketplace.json").write_text(json.dumps({"extensions": entries + [{"name": "new"}]}))
            with self.assertRaisesRegex(ValueError, "update RANKING"):
                Build(root)


class ReportTests(unittest.TestCase):
    def rows(self, rounds=2):
        turns = {"chat": {"ms": 1, "first_ms": 1, "requests": 1, "tools": 0}}
        return [json.dumps({"suite": "core-v1", "api": api, "tier": "popular", "build": build, "binaries": {"b": build},
                            "host": "pi", "round": i, "rounds": rounds, "total_ms": 1, "startup_ms": 1, "turns": turns,
                            "cpu": {"host_ms": 0, "extensions_ms": {}, "reaped_ms": 0}})
                for i in reversed(range(rounds)) for build in ("new", "old") for api in APIS]

    def test_rows_are_paired_by_round_not_arrival(self):
        for builds in load(self.rows()).values():
            for rows in builds.values():
                self.assertEqual([r["round"] for r in rows], [0, 1])
        self.assertEqual(interval([20, 160, 70], [18, 158, 68]), (-2, -2))
        self.assertEqual(verdict(1, 3), "slower")
        self.assertEqual(verdict(-3, -1), "faster")
        self.assertEqual(verdict(-1, 1), "~")

    def test_partial_duplicate_or_mixed_runs_are_rejected(self):
        rows = self.rows()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            load(rows[:-1])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            load(rows + rows[:1])
        mixed = json.loads(rows[0]) | {"host": "other"}
        with self.assertRaisesRegex(ValueError, "different Pi hosts"):
            load([json.dumps(mixed), *rows[1:]])
        changed = json.loads(rows[0]) | {"binaries": {"b": "changed"}}
        with self.assertRaisesRegex(ValueError, "changed binaries"):
            load([json.dumps(changed), *rows[1:]])


if __name__ == "__main__":
    unittest.main()
