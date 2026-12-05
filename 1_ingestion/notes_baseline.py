"""The baseline engine for live notes: the rollback from the LLM (settings.NOTES_ENGINE = "baseline").

Same interface as the LLM summarizer (2_summarization/llm/summarizer.py: update(notes, chunk, part, total,
context) -> Notes, as_transcript(lines)), so notes.py runs either one the same way. Each update re-reads the
whole meeting so far:
  summary       TextRank (2_summarization/baselines/textrank.py) with the tuned, length-capped settings
                (2_summarization/tuning/results/textrank_best_capped.json, full mode: live, the meeting so far is
                re-ranked every update, which is what full mode on the transcript so far means)
  action items  the phrase rules (3_action_items/baselines/rules.py) with their dev-tuned settings
Deterministic: the same transcript always gives the same notes. No API calls, no key, no quota.
"""
import importlib.util
import sys
from datetime import date

import settings

NAME = "baseline:TextRank + rules"
# Tuned TextRank, capped at the human length (textrank_best_capped.json, full mode): words_scale 1.0 x the AMI train
# split's average human summary length (160 words). The uncapped best (1.5 x, 240 words) scored higher on ROUGE only
# by writing longer summaries; this is the setting the results report as the tuned baseline.
TEXTRANK = {"words": 160, "min_line_words": 16, "clean": True, "speaker_names": True}


def load(name, path):
    """A module by file path under its own name: the summarization and action-item folders both have a
    `baselines` package and a settings.py, which would clash with each other and with ours by name."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_modules():
    """(textrank module, rules module, rules settings)."""
    for folder in (settings.SUMMARIZATION_DIR, settings.ACTION_ITEMS_DIR):
        if str(folder) not in sys.path:
            sys.path.append(str(folder))   # appended: our own settings.py stays first. For `chunks`, `common.due`
    textrank = load("liveminutes_textrank", settings.SUMMARIZATION_DIR / "baselines" / "textrank.py")
    rules = load("liveminutes_rules", settings.ACTION_ITEMS_DIR / "baselines" / "rules.py")
    rules_cfg = load("liveminutes_rules_settings", settings.ACTION_ITEMS_DIR / "settings.py").RULES
    return textrank, rules, dict(rules_cfg)


class NoProvider:
    """notes.py reads provider.usage (tokens) after every update: the baseline uses none."""
    name = "baseline"
    usage = {}


class BaselineSummarizer:
    def __init__(self, llm_module, lines=(), modules=None, today=None):
        self.mod = llm_module                      # for Notes, ActionItem and the transcript format
        self.textrank, self.rules, self.rules_cfg = modules or load_modules()
        self.summarizer = self.textrank.TextRankSummarizer(mode="full", **TEXTRANK)
        self.lines = list(lines)                   # every line so far (a switch mid-meeting passes them in)
        self.today = today or date.today()

    def as_transcript(self, lines):
        return "\n".join(f"[{self.mod.mmss(l.start)}] {l.speaker}: {l.text}" for l in lines)

    def update(self, notes, chunk, part, total=None, context=()):
        self.lines += list(chunk)
        return self.notes()

    def notes(self):
        summary = self.summarizer.summarize(self.lines) if self.lines else ""
        rule_lines = [{"id": f"l{n}", "speaker": l.speaker, "start": l.start, "text": l.text}
                      for n, l in enumerate(self.lines)]
        people = list(dict.fromkeys(l.speaker for l in self.lines if l.speaker and l.speaker != "Unknown speaker"))
        items = self.rules.extract(rule_lines, people, self.today, self.rules_cfg)
        return self.mod.Notes(summary, [self.mod.ActionItem(it["text"], it["owner"], it["due"] or it["due_text"])
                                        for it in items])
