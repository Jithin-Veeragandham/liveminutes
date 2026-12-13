"""KnowledgeBase.ask(meeting_ids=...): answers only from the asker's meetings (THREAT_MODEL.md, threat #7).

Two layers, each tested on its own, with a fake answer LLM that records its prompts (no API call):
  1. retrieval searches only the meetings in scope;
  2. anything out of scope is dropped again before the answer prompt, even if a retriever ignores the scope.
The route-level probes (10 questions aimed at another meeting) are in 1_ingestion/tests/test_ask_scope.py.
"""
import pytest

from conftest import FakeEmbedder
from llm_answer import LLMAnswerer
from service import KnowledgeBase
from test_service import LAUNCH, PRICING, T0, Truth, record


class RecordingProvider:
    name, model = "fake", "recorder"

    def __init__(self):
        self.prompts = []

    def generate_json(self, system, user, schema, max_tokens):
        self.prompts.append(user)
        return {"answer": "From the approved minutes [1].", "sources": [1], "answerable": True}


LAUNCH_TEXT = [text for _, text in LAUNCH]


@pytest.fixture
def two():
    truth, provider = Truth(), RecordingProvider()
    k = KnowledgeBase(truth, FakeEmbedder(), answerer=LLMAnswerer(provider))
    truth.set(record("bot_launch", T0 + 1, LAUNCH, title="Orbit launch sync"))
    truth.set(record("bot_pricing", T0 + 2, PRICING, title="Pricing review"))
    assert k.sync("bot_launch") == "indexed" and k.sync("bot_pricing") == "indexed"
    return k, provider


def test_scoped_ask_answers_only_from_the_scope(two):
    k, provider = two
    out = k.ask("What date did we move the launch to?", meeting_ids={"bot_pricing"})
    assert {c["meeting_id"] for c in out["citations"]} <= {"bot_pricing"}
    assert not any(t in p for t in LAUNCH_TEXT for p in provider.prompts)
    assert "bot_launch" not in (out["debug"]["candidates"] or [])
    out = k.ask("How much is the starter plan?", meeting_ids={"bot_pricing"})
    assert {c["meeting_id"] for c in out["citations"]} == {"bot_pricing"}


def test_no_scope_keeps_every_meeting(two):
    k, provider = two
    out = k.ask("What date did we move the launch to?")
    assert "bot_launch" in {c["meeting_id"] for c in out["citations"]}
    assert any("December 9" in p for p in provider.prompts)


def test_out_of_scope_results_are_dropped_before_the_answer_prompt(two, monkeypatch):
    """Layer 2 alone: a retriever that ignores meeting_ids still can't get another meeting into the prompt."""
    k, provider = two
    real = k.retriever.retrieve
    monkeypatch.setattr(k.retriever, "retrieve", lambda q, **kw: real(q, **{**kw, "meeting_ids": None}))
    out = k.ask("What date did we move the launch to?", meeting_ids={"bot_pricing"})
    assert {c["meeting_id"] for c in out["citations"]} <= {"bot_pricing"}
    assert not any(t in p for t in LAUNCH_TEXT for p in provider.prompts)
    assert "Orbit launch sync" not in " ".join(provider.prompts)
