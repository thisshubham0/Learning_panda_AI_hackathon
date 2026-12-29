"""Tests for FastAPI endpoints, SSE event streaming, uploads, and review queue API."""

import json

from fastapi.testclient import TestClient

from backend.api import app
from backend.cache import SQLiteCache
from backend.schemas import ClaimResult, ExtractedClaim, PipelineEvent, VerificationResult


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_raw = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_raw = line.split(":", 1)[1].strip()
        if event_name:
            events.append((event_name, json.loads(data_raw)))
    return events


def test_health_never_exposes_api_keys(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-value")
    monkeypatch.setenv("TAVILY_API_KEY", "another-secret-value")
    monkeypatch.setenv("CACHE_DB_PATH", str(tmp_path / "t.db"))
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["gemini_configured"] is True
    assert data["tavily_configured"] is True
    assert "super-secret-value" not in resp.text
    assert "another-secret-value" not in resp.text


def test_verify_stream_rejects_empty_and_bad_file_ext(monkeypatch, tmp_path):
    monkeypatch.setenv("CACHE_DB_PATH", str(tmp_path / "t.db"))
    client = TestClient(app)
    assert client.post("/api/verify/stream", json={"text": "   "}).status_code == 400
    r = client.post(
        "/api/verify/stream",
        data={"text": "Hello world."},
        files=[("files", ("malware.exe", b"mz", "application/octet-stream"))],
    )
    assert r.status_code == 400


def test_verify_stream_sse_events_and_multipart_doc(monkeypatch, tmp_path):
    monkeypatch.setenv("CACHE_DB_PATH", str(tmp_path / "t.db"))
    seen_docs = []

    async def fake_stream(text, documents=None, settings=None, cache=None, gemini=None):
        seen_docs.extend(documents or [])
        c = ExtractedClaim(id="c1", exact_sentence=text, claim_text=text, type="factual")
        cr = ClaimResult(claim=c, verdict="supported", confidence=0.95, color="green")
        yield PipelineEvent(event="stage_start", data={"stage": "extract"})
        yield PipelineEvent(event="claim_result", data=cr.model_dump())
        final = VerificationResult(
            run_id="r1",
            original_text=text,
            corrected_text=text,
            corrected_text_linked=text,
            claims=[cr],
        )
        yield PipelineEvent(event="complete", data=final.model_dump())

    monkeypatch.setattr("backend.api.run_pipeline_stream", fake_stream)
    client = TestClient(app)
    resp = client.post(
        "/api/verify/stream",
        data={"text": "Project X launched in 2024."},
        files=[("files", ("notes.txt", b"Project X officially launched in 2024.", "text/plain"))],
    )
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    events = _parse_sse(resp.text)
    assert [e[0] for e in events] == ["stage_start", "claim_result", "complete"]
    assert len(seen_docs) == 1
    assert seen_docs[0].name == "notes.txt"


def test_review_queue_list_accept_override_and_404(monkeypatch, tmp_path):
    db = str(tmp_path / "review.db")
    monkeypatch.setenv("CACHE_DB_PATH", db)
    cache = SQLiteCache(db)
    cache.enqueue_review("run1", "c1", {"verdict": "unverifiable", "claim": {"claim_text": "Claim A"}})
    cache.enqueue_review("run1", "c2", {"verdict": "unsupported", "claim": {"claim_text": "Claim B"}})

    client = TestClient(app)
    pending = client.get("/api/review?status=pending").json()
    assert pending["count"] == 2

    # Override requires reviewer_verdict
    bad = client.post("/api/review/run1:c1", json={"action": "override"})
    assert bad.status_code == 400

    # Accept c2
    acc = client.post("/api/review/run1:c2", json={"action": "accept", "note": "Looks fair."})
    assert acc.status_code == 200
    assert acc.json()["item"]["status"] == "accepted"

    # Override c1
    ovr = client.post(
        "/api/review/run1:c1",
        json={"action": "override", "reviewer_verdict": "supported", "note": "Verified internally."},
    )
    assert ovr.status_code == 200
    assert ovr.json()["item"]["status"] == "overridden"
    assert ovr.json()["item"]["reviewer_verdict"] == "supported"

    # Missing ID -> 404
    assert client.post("/api/review/does-not-exist", json={"action": "accept"}).status_code == 404


def test_cors_origins_parsing(monkeypatch):
    from backend.config import get_settings

    monkeypatch.setenv("CORS_ORIGINS", " https://vericheck.vercel.app/ , http://localhost:5173 ")
    assert get_settings().cors_origins == ("https://vericheck.vercel.app", "http://localhost:5173")

    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert "http://localhost:5173" in get_settings().cors_origins
