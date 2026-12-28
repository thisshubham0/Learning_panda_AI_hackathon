"""Unit tests for Stage 3 BM25, authority scoring, deduplication, and truncation."""

from backend.schemas import DocumentInput, EvidenceSnippet
from backend.stages.retrieve import (
    BM25Index,
    deduplicate_and_rank,
    domain_authority_score,
)


def test_bm25_ranks_relevant_uploaded_doc_chunk():
    docs = [
        DocumentInput(name="policy.txt", text="Project Zephyr launched in March 2024 with a budget of $2 million."),
        DocumentInput(name="notes.txt", text="The office cafeteria serves sandwiches on Tuesdays."),
    ]
    idx = BM25Index(docs)
    hits = idx.search("Project Zephyr budget")
    assert hits
    assert hits[0].source_type == "document"
    assert "Zephyr" in hits[0].snippet


def test_domain_authority_prefers_official_and_academic():
    assert domain_authority_score("https://www.nasa.gov/mission") > domain_authority_score("https://randomblog.example/post")
    assert domain_authority_score("https://nature.com/articles/123") > domain_authority_score("https://randomblog.example/post")
    assert domain_authority_score("https://reuters.com/world/news") > domain_authority_score("https://randomblog.example/post")


def test_deduplicate_truncate_and_prioritize_docs():
    long_text = "word " * 200  # > 500 chars
    items = [
        EvidenceSnippet(id="", source_type="tavily", url="https://blog.example/a", snippet="Low authority claim snippet.", authority_score=0.45),
        EvidenceSnippet(id="", source_type="tavily", url="https://blog.example/a/", snippet="Duplicate URL trailing slash.", authority_score=0.45),
        EvidenceSnippet(id="", source_type="tavily", url="https://nasa.gov/fact", snippet=long_text, authority_score=0.95),
        EvidenceSnippet(id="", source_type="document", url="", snippet="Internal uploaded document fact.", authority_score=1.0),
        EvidenceSnippet(id="", source_type="wikipedia", url="https://en.wikipedia.org/wiki/Test", snippet="Wiki summary.", authority_score=0.90),
    ]
    ranked = deduplicate_and_rank(items, max_snippets=3, max_chars=500)
    assert len(ranked) == 3
    assert ranked[0].source_type == "document"
    assert all(len(s.snippet) <= 500 for s in ranked)
    # Blog should be pushed out of top 3 by doc + nasa + wikipedia.
    assert all("blog.example" not in s.url for s in ranked)
