"""Unit tests for full pipeline orchestration, truncation, escalation, and contradictions."""

import json
from types import SimpleNamespace

import pytest

from backend.cache import SQLiteCache
from backend.config import Settings
from backend.cost import CostTracker
from backend.pipeline import verify_text
from backend.schemas import DocumentInput, EvidenceSnippet


class _FakeGemini:
    """Test double used ONLY in unit tests to verify pipeline control flow."""

    def __init__(self, extract_payload: dict, cost: CostTracker) -> None:
        self.extract_payload = extract_payload
        self.cost = cost
        self.decide_calls = 0

    async def generate_text(self, *, model, system_instruction, prompt, response_schema=None, **kwargs) -> str:
        self.cost.add_flash_lite_tokens(100, 50)
        if "extract" in system_instruction.lower():
            return json.dumps(self.extract_payload)
        return json.dumps(
            {
                "corrected_text": "Mars has two moons [e1]. 15% of 200 is 30. Unknown event [unverified].",
                "rewritten_sentences": ["Mars has two moons [e1]."],
            }
        )

    async def decide(self, *, shared_input: str, questions: dict, model=None) -> dict:
        self.decide_calls += 1
        self.cost.add_decision_tokens(80, 0)
        answers = {}
        for qid, q in questions.items():
            if q["type"] == "choice":
                if "two moons" in shared_input:
                    answers[qid] = SimpleNamespace(
                        choice="supported",
                        confidence=0.92,
                        probabilities={"supported": 0.92, "contradicted": 0.03, "unsupported": 0.03, "unverifiable": 0.02},
                    )
                else:
                    answers[qid] = SimpleNamespace(
                        choice="supported",
                        confidence=0.48,  # < 0.60 -> must escalate!
                        probabilities={"supported": 0.48, "contradicted": 0.22, "unsupported": 0.20, "unverifiable": 0.10},
                    )
            else:
                answers[qid] = SimpleNamespace(noul=0.91, confidence=0.91)
        return answers


@pytest.mark.asyncio
async def test_pipeline_truncates_over_20_claims(tmp_path, monkeypatch):
    claims = [
        {"id": f"c{i}", "exact_sentence": f"Sentence {i}.", "claim_text": f"Claim {i}.", "type": "opinion", "search_query": ""}
        for i in range(1, 26)
    ]
    settings = Settings(cache_db_path=str(tmp_path / "c.db"), gemini_api_key="test", max_claims=20)
    cache = SQLiteCache(settings.cache_db_path)
    cost = CostTracker(settings)
    fake = _FakeGemini({"claims": claims, "contradiction_pairs": []}, cost)

    async def no_retrieve(queries, bm25, settings, cache, cost):
        return {}

    monkeypatch.setattr("backend.pipeline.retrieve_for_queries", no_retrieve)
    res = await verify_text("Long text", settings=settings, cache=cache, gemini=fake)

    assert res.truncated is True
    assert res.total_claims_detected == 25
    assert len(res.claims) == 20
    assert "truncated" in res.truncation_notice.lower()
    assert all(c.color == "grey" for c in res.claims)
    assert res.correction is not None and res.correction.skipped is True


@pytest.mark.asyncio
async def test_pipeline_math_opinion_escalation_contradiction_and_zero_evidence(tmp_path, monkeypatch):
    payload = {
        "claims": [
            {"id": "c1", "exact_sentence": "Mars has two moons.", "claim_text": "Mars has two moons.", "type": "factual", "search_query": "Mars moons"},
            {"id": "c2", "exact_sentence": "15% of 200 is 45.", "claim_text": "15% of 200 is 45.", "type": "math", "search_query": ""},
            {"id": "c3", "exact_sentence": "Mars is the best planet.", "claim_text": "Mars is the best planet.", "type": "opinion", "search_query": ""},
            {"id": "c4", "exact_sentence": "Private memo says launch is Friday.", "claim_text": "Private memo says launch is Friday.", "type": "factual", "search_query": "private memo launch"},
            {"id": "c5", "exact_sentence": "Project started in 2020.", "claim_text": "Project started in 2020.", "type": "factual", "search_query": "project start"},
            {"id": "c6", "exact_sentence": "Project started in 2024.", "claim_text": "Project started in 2024.", "type": "factual", "search_query": "project start"},
        ],
        "contradiction_pairs": [
            {"claim_a_id": "c5", "claim_b_id": "c6", "reason": "Conflicting start years."}
        ],
    }

    async def fake_retrieve(queries, bm25, settings, cache, cost):
        return {
            "mars moons": [
                EvidenceSnippet(id="", source_type="wikipedia", title="Moons of Mars", url="https://en.wikipedia.org/wiki/Moons_of_Mars", snippet="Mars has two small moons, Phobos and Deimos.", authority_score=0.9)
            ],
            "project start": [
                EvidenceSnippet(id="", source_type="document", title="doc.txt", url="", snippet="Project records mention early planning.", authority_score=1.0)
            ],
            # "private memo launch" intentionally returns NO evidence -> must skip Decisions API and mark unverifiable
        }

    settings = Settings(cache_db_path=str(tmp_path / "c.db"), gemini_api_key="test")
    cache = SQLiteCache(settings.cache_db_path)
    cost = CostTracker(settings)
    fake = _FakeGemini(payload, cost)
    monkeypatch.setattr("backend.pipeline.retrieve_for_queries", fake_retrieve)

    res = await verify_text(
        "Sample text",
        documents=[DocumentInput(name="doc.txt", text="Project records mention early planning.")],
        settings=settings,
        cache=cache,
        gemini=fake,
    )
    by_id = {c.claim.id: c for c in res.claims}

    assert by_id["c1"].verdict == "supported" and by_id["c1"].color == "green"
    assert by_id["c2"].verdict == "math_error" and by_id["c2"].color == "red"
    assert by_id["c3"].verdict == "opinion" and by_id["c3"].color == "grey"
    assert by_id["c4"].verdict == "unverifiable" and by_id["c4"].needs_review is True and by_id["c4"].color == "yellow"
    # c5 & c6 should both be flipped to internal_contradiction (red) and escalated due to conf < 0.60
    assert by_id["c5"].verdict == "internal_contradiction" and by_id["c5"].color == "red"
    assert by_id["c6"].verdict == "internal_contradiction" and by_id["c6"].color == "red"

    # Zero-evidence c4 did NOT call Decisions API: calls = c1 + c5 + c6 + contradiction + rewrite_check = 5
    assert fake.decide_calls == 5

    # Escalated items persisted in SQLite review queue
    pending = cache.list_reviews(status="pending")
    pending_ids = {item["claim_id"] for item in pending}
    assert "c4" in pending_ids
    assert "c5" in pending_ids
    assert "c6" in pending_ids

    assert res.correction is not None and not res.correction.skipped
    assert res.correction.rewrite_checks[0].passed is True
