"""Offline tests for the notes engine switch (notes.py) and the baseline engine (notes_baseline.py).

Run (from 1_ingestion/):  python -m unittest tests.test_notes_engine
"""

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_consent import FakeBridge  # noqa: E402  (also points settings at a temp sessions dir)
from tests.test_notes import FakeLLM  # noqa: E402
import notes  # noqa: E402
import settings  # noqa: E402
from session import now_ms  # noqa: E402

LINES = [
    (5_000, "Priya", "Okay so today we need to decide the budget for the remote control and the launch plan."),
    (20_000, "Sam", "I will send the budget spreadsheet to everyone by Friday so we can all review the numbers."),
    (40_000, "Priya", "Sam, can you check the battery supplier prices before the next meeting please?"),
    (60_000, "Sam", "Sure, I can do that. The supplier quoted us a lower price for the rubber case last week."),
    (80_000, "Priya", "Great, then the launch plan stays the same and we will present the case design to marketing."),
]


class EngineTest(unittest.TestCase):
    def setUp(self):
        (settings.SESSIONS_DIR / ".notes_engine").unlink(missing_ok=True)
        self.llm = FakeLLM()
        self.b = FakeBridge()
        self.s = self.b.session("bot_engine")
        self.s.t0_ms = now_ms() - 300_000
        self.s.lines = [(self.s.t0_ms + t, self.s.t0_ms + t + 3_000, who, text) for t, who, text in LINES]

    def tearDown(self):
        self.s.events.close()
        self.s.piece_log.close()
        (settings.SESSIONS_DIR / ".notes_engine").unlink(missing_ok=True)

    def update(self, ln, lines=None):
        if lines is not None:
            self.s.lines = lines
        ln.state(self.s).next_due_ms = now_ms() - 1
        asyncio.run(ln.maybe_update(self.s))
        return self.s.notes

    def test_baseline_engine_writes_notes_without_llm(self):
        ln = notes.LiveNotes(provider=self.llm, engine="baseline")
        self.assertTrue(ln.enabled, ln.reason)
        st = self.update(ln)
        self.assertEqual(self.llm.prompts, [])                  # no LLM call
        self.assertTrue(st.notes.summary)
        tasks = [a.task.lower() for a in st.notes.action_items]
        self.assertTrue(any("budget" in t for t in tasks), tasks)
        self.assertTrue(all(a.owner == "" and a.owner_unclear for a in st.notes.action_items))   # owners: people
        self.assertIn("Sam", {a.owner_hint for a in st.notes.action_items})                    # the rules' guess
        saved = json.loads((self.s.dir / "notes.json").read_text())
        self.assertEqual(saved["engine"], "baseline")
        self.assertEqual(saved["model"], "baseline:TextRank + rules")
        self.assertEqual(saved["history"][-1]["input_tokens"], 0)

    def test_baseline_is_deterministic(self):
        a = notes.LiveNotes(provider=self.llm, engine="baseline")
        first = self.update(a).notes.to_dict()
        s2 = self.b.session("bot_engine2")
        s2.t0_ms, s2.lines = self.s.t0_ms, list(self.s.lines)
        b = notes.LiveNotes(provider=self.llm, engine="baseline")
        b.state(s2).next_due_ms = now_ms() - 1
        asyncio.run(b.maybe_update(s2))
        self.assertEqual(first, s2.notes.notes.to_dict())
        s2.events.close()
        s2.piece_log.close()

    def test_switch_mid_meeting_keeps_the_meeting_so_far(self):
        ln = notes.LiveNotes(provider=self.llm, engine="llm")
        first, rest = self.s.lines[:2], self.s.lines
        st = self.update(ln, first)
        self.assertEqual(len(self.llm.prompts), 1)
        self.assertEqual(st.notes.summary, "summary 1")
        ln.set_engine("baseline")
        self.assertEqual((settings.SESSIONS_DIR / ".notes_engine").read_text(), "baseline")
        st = self.update(ln, rest)
        self.assertEqual(len(self.llm.prompts), 1)              # no more LLM calls
        self.assertIn("Sam", st.notes.summary)                  # the baseline read lines from before the switch too
        self.assertIn("budget spreadsheet", st.notes.summary)
        ln.set_engine("llm")
        self.s.lines = rest + [(self.s.t0_ms + 100_000, self.s.t0_ms + 103_000, "Priya", "Thanks everyone.")]
        st = self.update(ln)
        self.assertEqual(len(self.llm.prompts), 2)              # back on the LLM, from the baseline's notes
        self.assertIn("budget spreadsheet", self.llm.prompts[-1])

    def test_saved_engine_wins_over_default(self):
        notes.LiveNotes(provider=self.llm, engine="llm").set_engine("baseline")
        self.assertEqual(notes.LiveNotes(provider=self.llm).engine, "baseline")

    def test_unknown_engine_is_refused(self):
        ln = notes.LiveNotes(provider=self.llm)
        with self.assertRaises(ValueError):
            ln.set_engine("gpt")
        self.assertEqual(ln.engine, "llm")


if __name__ == "__main__":
    unittest.main()
