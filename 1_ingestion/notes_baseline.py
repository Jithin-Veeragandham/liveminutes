"""The baseline engine for live notes: the rollback from the LLM (settings.NOTES_ENGINE = "baseline").

Same interface as the LLM summarizer (2_summarization/llm/summarizer.py: update(notes, chunk, part, total,
context) -> Notes, as_transcript(lines)), so notes.py runs either one the same way. Each update re-reads the
whole meeting so far:
  summary       TextRank (2_summarization/baselines/textrank.py) with the tuned settings
                (2_summarization/tuning/results/textrank_best.json, full mode: live, the meeting so far is
                re-ranked every update, which is what full mode on the transcript so far means)
  action items  the phrase rules (3_action_items/baselines/rules.py) with their dev-tuned settings, as the
                Week 7 card's fallback says: every item with its evidence lines (the lines the rules found it in)
                and its owner marked unclear, for the participants to assign at review. The owner the rules
                guessed is kept as a hint only (RuleItem).
Deterministic: the same transcript always gives the same notes. No API calls, no key, no quota.
"""
import importlib.util
import sys
from dataclasses import dataclass, field
from datetime import date

import settings

NAME = "baseline:TextRank + rules"
# Tuned TextRank (textrank_best.json): 1.5 x the AMI train split's average human summary length (160 words).
TEXTRANK = {"words": 240, "min_line_words": 16, "clean": True, "speaker_names": True}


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


@dataclass
class RuleItem:
    """An action item of the rules, in the LLM's ActionItem shape (task, owner, due) plus what the meeting page
    shows for the fallback (ui/live_notes.py): owner "" with owner_unclear, the rules' guess as owner_hint, and
    evidence, the transcript lines it was found in ({"start": s, "speaker", "text"})."""
    task: str
    owner: str = ""
    due: str = ""
    owner_unclear: bool = True
    owner_hint: str = ""
    evidence: list = field(default_factory=list)


def plain(notes, mod):
    """Notes as the LLM reads them (task, owner, due), for a switch back to the LLM mid-meeting: the rules'
    owner guess goes back in the owner field, as before the fallback marked owners unclear."""
    return mod.Notes(notes.summary, [mod.ActionItem(a.task, getattr(a, "owner_hint", "") or a.owner, a.due)
                                     for a in notes.action_items])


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
        return self.mod.Notes(summary, [RuleItem(it["text"], "", it["due"] or it["due_text"], owner_hint=it["owner"],
                                                 evidence=[self.evidence(i) for i in it["source_line_ids"]])
                                        for it in items])

    def evidence(self, rule_line_id):
        line = self.lines[int(rule_line_id[1:])]          # rule_lines ids are "l<index>"
        return {"start": line.start, "speaker": line.speaker, "text": line.text}
