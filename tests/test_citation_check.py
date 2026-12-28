"""Unit tests for citation checks, SSRF blocking, and redirect validation."""

import httpx
import pytest

from backend.cache import SQLiteCache
from backend.config import Settings
from backend.cost import CostTracker
from backend.stages.citation_check import (
    check_arxiv,
    check_citations_for_claim,
    check_doi,
    check_url,
    extract_identifiers,
    is_public_url,
)


def test_extract_identifiers():
    text = 'See doi 10.1038/s41586-020-2649-2, arXiv:2303.08774, and https://example.com/paper.'
    ids = extract_identifiers(text)
    assert ("doi", "10.1038/s41586-020-2649-2") in ids
    assert ("arxiv", "2303.08774") in ids
    assert ("url", "https://example.com/paper") in ids


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/admin",
        "http://172.16.0.1/",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://example.com/file",
    ],
)
def test_ssrf_blocks_non_public_urls(blocked_url):
    ok, reason = is_public_url(blocked_url)
    assert not ok
    assert reason


@pytest.mark.asyncio
async def test_redirect_to_private_ip_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.stages.citation_check.socket.getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("93.184.216.34", port))],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1:8000/internal"})

    settings = Settings(cache_db_path=str(tmp_path / "c.db"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await check_url("https://example.com/start", client, settings)
    assert res.status == "unverifiable"
    assert "Blocked" in res.reason


@pytest.mark.asyncio
async def test_url_status_mapping(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.stages.citation_check.socket.getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("93.184.216.34", port))],
    )
    settings = Settings(cache_db_path=str(tmp_path / "c.db"))

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/missing":
            return httpx.Response(404)
        if path == "/paywall":
            return httpx.Response(403)
        if path == "/boom":
            return httpx.Response(500)
        if path == "/timeout":
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert (await check_url("https://example.com/missing", client, settings)).status == "fabricated"
        assert (await check_url("https://example.com/paywall", client, settings)).status == "unverifiable"
        assert (await check_url("https://example.com/boom", client, settings)).status == "unverifiable"
        assert (await check_url("https://example.com/timeout", client, settings)).status == "unverifiable"
        ok = await check_url("https://example.com/ok", client, settings)
        assert ok.status == "valid"
        assert ok.evidence is not None


@pytest.mark.asyncio
async def test_doi_404_vs_200_and_arxiv_missing(tmp_path):
    settings = Settings(cache_db_path=str(tmp_path / "c.db"))

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "crossref.org" in url and "fake" in url:
            return httpx.Response(404)
        if "crossref.org" in url:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "title": ["Attention Is All You Need"],
                        "author": [{"given": "Ashish", "family": "Vaswani"}],
                        "issued": {"date-parts": [[2017]]},
                    }
                },
            )
        if "arxiv.org" in url:
            xml = """<?xml version="1.0" encoding="UTF-8"?>
            <feed xmlns="http://www.w3.org/2005/Atom">
              <entry><title>Error</title></entry>
            </feed>"""
            return httpx.Response(200, text=xml)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert (await check_doi("10.9999/fake", client, settings)).status == "fabricated"
        valid = await check_doi("10.1000/real", client, settings)
        assert valid.status == "valid"
        assert "Attention Is All You Need" in valid.evidence.snippet
        assert (await check_arxiv("9999.99999", client, settings)).status == "fabricated"


@pytest.mark.asyncio
async def test_citation_cache_hit(tmp_path):
    settings = Settings(cache_db_path=str(tmp_path / "c.db"))
    cache = SQLiteCache(settings.cache_db_path)
    cost = CostTracker(settings)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        first = await check_citations_for_claim("doi 10.9999/nope", settings, cache, cost, client)
        second = await check_citations_for_claim("doi 10.9999/nope", settings, cache, cost, client)

    assert first[0].status == "fabricated"
    assert second[0].status == "fabricated"
    assert cost.cache_hits == 1
