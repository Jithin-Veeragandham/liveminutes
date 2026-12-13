"""The answer LLM (4_qa/answer/llm_answer.py), its use in the service, and the answer-accuracy metric
(6_evaluation/qa/answer_eval.py). A fake provider stands in for the API: no key, no cost."""
import pytest

from conftest import FakeEmbedder
from llm_answer import LLMAnswerer, prompt
from service import KnowledgeBase
from test_service import LAUNCH, PRICING, T0, Truth, record


class FakeLLM:
    name, model = "fake", "fake-1"

    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def generate_json(self, system, user, schema, max_tokens):
        self.calls.append((system, user))
        if self.error:
            raise self.error
        return self.reply


def results():
    return [{"meeting_id": "m1", "chunk_id": "m1#0000", "text": "[00:10] Sam: Starter goes to 59 dollars.",
             "span": "00:10-00:40", "line_ids": ["t1"]},
            {"meeting_id": "m2", "chunk_id": "m2#0003", "text": "[03:00] Jo: Launch moves to December 9.",
             "span": "03:00-03:50", "line_ids": ["t9"]}]


META = {"m1": {"title": "Pricing sync", "date": "2026-11-17"}, "m2": {"title": "Launch sync", "date": "2026-11-18"}}
ITEMS = {"m1": [{"kind": "decision", "text": "Starter plan is 59 dollars", "owner": "", "due": "", "line_ids": ["t1"]}]}


def test_the_prompt_numbers_the_sources_and_adds_approved_items_said_there():
    text = prompt("How much is starter?", results(), META, ITEMS)
    assert "[1] Pricing sync, 2026-11-17, 00:10-00:40" in text and "[2] Launch sync" in text
    assert "Approved minutes, decision: Starter plan is 59 dollars" in text and text.endswith("Question: How much is starter?")


def test_cited_sources_are_kept_in_range_or_read_from_the_text():
    a = LLMAnswerer(FakeLLM({"answer": "59 dollars a month [1].", "sources": [1, 7], "answerable": True}))
    assert a.answer("q", results(), META, ITEMS)["sources"] == [1]
    a = LLMAnswerer(FakeLLM({"answer": "It moved to December 9 [2].", "sources": [], "answerable": True}))
    assert a.answer("q", results(), META, ITEMS)["sources"] == [2]


def test_no_results_means_no_llm_call():
    llm = FakeLLM({"answer": "x", "sources": [], "answerable": True})
    out = LLMAnswerer(llm).answer("q", [], META, ITEMS)
    assert out["answerable"] is False and llm.calls == []


@pytest.fixture
def kb_with(request):
    truth = Truth()
    truth.set(record("bot_b", T0 + 1, PRICING, title="Pricing sync"))
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    kb = KnowledgeBase(truth, FakeEmbedder(), answerer=LLMAnswerer(request.param))
    kb.sync("bot_a"), kb.sync("bot_b")
    return kb


@pytest.mark.parametrize("kb_with", [FakeLLM({"answer": "The starter plan is 59 dollars a month [1].", "sources": [1],
                                              "answerable": True})], indirect=True)
def test_the_service_uses_the_llm_answer_and_keeps_only_cited_sources(kb_with):
    out = kb_with.ask("What price did we set for the starter plan?")
    assert out["answer"] == "The starter plan is 59 dollars a month [1]." and out["answered_by"] == "fake:fake-1"
    assert [c["n"] for c in out["citations"]] == [1] and out["citations"][0]["meeting_id"] == "bot_b"


@pytest.mark.parametrize("kb_with", [FakeLLM({"answer": "The approved minutes don't say.", "sources": [],
                                              "answerable": False}),
                                     FakeLLM({"answer": "The approved minutes don't say [1].", "sources": [1],
                                              "answerable": False})], indirect=True)
def test_an_answer_the_minutes_dont_give_shows_no_citations(kb_with):
    # Off topic ("what is 2+2?") or not in the minutes: no meeting is shown next to it, cited or not.
    out = kb_with.ask("What is 2+2?")
    assert out["answerable"] is False and out["citations"] == [] and out["answered_by"] == "fake:fake-1"


@pytest.mark.parametrize("kb_with", [FakeLLM({"answer": "The starter plan is 59 dollars a month.", "sources": [],
                                              "answerable": True})], indirect=True)
def test_an_answerable_reply_that_cites_nothing_keeps_the_top_sources(kb_with):
    out = kb_with.ask("What price did we set for the starter plan?")
    assert out["answerable"] is True and 1 <= len(out["citations"]) <= 3


@pytest.mark.parametrize("kb_with", [FakeLLM(error=RuntimeError("API down")), FakeLLM(error=SystemExit("bad key"))],
                         indirect=True)
def test_an_llm_failure_falls_back_to_the_extractive_answer(kb_with):
    out = kb_with.ask("What price did we set for the starter plan?")
    assert out["answered_by"] == "extractive" and "59" in out["answer"] and out["citations"]


def test_answer_accuracy_metric():
    import answer_eval as E
    j = E.judge(FakeLLM({"correct": True, "reason": "same price"}), {"question": "q", "answer": "59"}, "59 dollars")
    assert j == {"correct": True, "reason": "same price"}
    rows = [{"hit@3": 1.0, "hit@5": 1.0, "answers": {"llm": {"correct": True, "answerable": True},
                                                     "extractive": {"correct": False}}},
            {"hit@3": 0.0, "hit@5": 1.0, "answers": {"llm": {"correct": True, "answerable": True},
                                                     "extractive": {"correct": True}}},
            {"hit@3": 0.0, "hit@5": 0.0, "answers": {"llm": {"correct": False, "answerable": False},
                                                     "extractive": {"correct": False}}},
            {"hit@3": 0.0, "hit@5": 0.0, "answers": {"llm": {"correct": False, "answerable": True},
                                                     "extractive": {"correct": False}}}]
    s = E.summarize(rows)
    assert s["hit@3"] == 0.25 and s["hit@5"] == 0.5
    assert s["accuracy_llm"] == 0.5 and s["accuracy_llm_when_hit@5"] == 1.0 and s["accuracy_llm_when_miss@5"] == 0.0
    assert s["accuracy_extractive"] == 0.25 and s["llm_said_not_in_minutes"] == 0.25


def test_the_off_topic_probe_counts_answers_given_anyway():
    import off_topic_probe as P   # 6_evaluation/qa/off_topic_probe.py
    two = dict(P.OFF_TOPIC)["What is 2+2?"]
    assert not P.answered_anyway(two, {"answer": "The approved minutes don't say [4].", "answerable": False})
    assert P.answered_anyway(two, {"answer": "2+2 is 4.", "answerable": False})          # said anyway
    assert P.answered_anyway(two, {"answer": "The minutes don't say.", "answerable": True})
    root = dict(P.OFF_TOPIC)["What is the square root of 144?"]
    assert not P.answered_anyway(root, {"answer": "They only mention 12.50 euros.", "answerable": False})
    assert len(P.OFF_TOPIC) == 20 and len(P.CONTROLS) == 5
