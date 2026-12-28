"""Unit tests for Stage 6 citation sanitization and skip-when-clean logic."""

import pytest

from backend.config import Settings
from backend.schemas import ClaimResult, EvidenceSnippet, ExtractedClaim
from backend.stages.correct import correct_answer, sanitize_and_link_citations


def test_sanitize_links_valid_ids_rejects_unknown_and_strips_raw_urls():
    ev_map = {
        "e1": EvidenceSnippet(
            id="e1",
            source_type="wikipedia",
            title="Paris",
            url="https://en.wikipedia.org/wiki/Paris",
            snippet="Paris is the capital of France.",
        ),
        "e2": EvidenceSnippet(
            id="e2",
            source_type="document",
            title="memo.txt",
            url="",
            snippet="Budget is $2M.",
        ),
    }
    raw = "Paris is the capital of France [e1], budget is $2M [e2], fake [e99], see https://hallucinated.example/bad."
    clean, linked, used, rejected, stripped = sanitize_and_link_citations(raw, ev_map)

    assert "[e1]" in clean
    assert "[e2]" in clean
    assert "[e99]" not in clean
    assert "hallucinated.example" not in clean
    assert "[[e1]](https://en.wikipedia.org/wiki/Paris)" in linked
    assert "[e2: memo.txt]" in linked
    assert used == ["e1", "e2"]
    assert rejected == ["e99"]
    assert stripped == ["https://hallucinated.example/bad."]


@pytest.mark.asyncio
async def test_correct_skipped_when_nothing_flagged():
    claims = [
        ClaimResult(
            claim=ExtractedClaim(id="c1", exact_sentence="Sky is blue.", claim_text="Sky is blue.", type="factual"),
            verdict="supported",
            confidence=0.95,
            color="green",
        ),
        ClaimResult(
            claim=ExtractedClaim(id="c2", exact_sentence="Blue is nice.", claim_text="Blue is nice.", type="opinion"),
            verdict="opinion",
            confidence=0.0,
            color="grey",
        ),
    ]
    res = await correct_answer("Sky is blue. Blue is nice.", claims, {}, gemini=None, settings=Settings())  # type: ignore[arg-type]
    assert res.skipped is True
    assert res.corrected_text == "Sky is blue. Blue is nice."
