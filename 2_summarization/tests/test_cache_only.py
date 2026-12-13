"""LIVEMINUTES_LLM_CACHE_ONLY (run.py): an LLM run replayed from its call cache, with no API and no key.
6_evaluation/smoke_table.py replays the committed Gemini smoke run this way.

    .venv/bin/python -m pytest 2_summarization/tests/test_cache_only.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run  # noqa: E402
from llm.summarizer import LLMSummarizer  # noqa: E402
from test_llm_summarizer import CFG, FakeProvider, lines_every  # noqa: E402


class TestCacheOnly(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "llm_cache.jsonl")
        self.cfg = dict(CFG, min_seconds_between_calls=0)
        paid = FakeProvider()          # the "paid" run: every call goes to the provider and into the cache
        paid.model = CFG["model"]
        self.first = LLMSummarizer(self.cfg, provider=paid)
        run.add_llm_cache(self.first, self.path)
        self.lines = lines_every(60, 15)   # 3 chunks of 300 s
        self.summary = self.first.summarize(self.lines)
        self.assertEqual(len(paid.calls), 3)

    def tearDown(self):
        self.tmp.cleanup()

    def replay(self, cfg):
        model = LLMSummarizer(cfg, provider=run.CacheOnlyProvider(cfg["provider"], cfg["model"]))
        run.add_llm_cache(model, self.path)
        return model

    def test_replay_gives_the_same_notes_with_no_call(self):
        model = self.replay(self.cfg)
        self.assertEqual(model.summarize(self.lines), self.summary)
        self.assertEqual(model.last_notes.to_dict(), self.first.last_notes.to_dict())
        self.assertEqual(model.provider.usage["calls"], 0)
        self.assertEqual(model.provider.usage["cache_hits"], 3)

    def test_a_call_not_in_the_cache_stops_the_run(self):
        model = self.replay(dict(self.cfg, chunk_seconds=120))   # other chunks: other prompts, not in the cache
        with self.assertRaises(SystemExit):
            model.summarize(self.lines)


if __name__ == "__main__":
    unittest.main()
