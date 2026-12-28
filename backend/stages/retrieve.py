"""Stage 3: Parallel evidence retrieval — BM25 docs -> Tavily basic -> Wikipedia fallback."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from collections import Counter
from urllib.parse import urlparse

import httpx

from backend.cache import SQLiteCache
from backend.config import Settings
from backend.cost import CostTracker
from backend.schemas import DocumentInput, EvidenceSnippet

_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "has", "have", "had", "not", "but", "what", "when", "where", "who", "which",
    "into", "over", "about", "after", "before", "between", "under", "again",
}

_OFFICIAL_ACADEMIC_SUFFIXES = (".gov", ".edu", ".ac.uk", ".ac.in", ".edu.au")
_HIGH_AUTHORITY_DOMAINS = {
    "wikipedia.org", "en.wikipedia.org", "britannica.com", "nature.com",
    "science.org", "nejm.org", "thelancet.com", "pubmed.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov", "arxiv.org", "doi.org", "who.int", "nasa.gov",
    "nih.gov", "cdc.gov", "un.org", "worldbank.org", "imf.org", "oecd.org",
    "nobelprize.org", "nist.gov", "noaa.gov", "esa.int", "ieee.org", "acm.org",
    "python.org", "w3.org", "ietf.org", "developer.mozilla.org",
}
_NEWS_DOMAINS = {
    "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com",
    "theguardian.com", "washingtonpost.com", "ft.com", "economist.com",
    "npr.org", "wsj.com", "bloomberg.com", "arstechnica.com",
}
_LOW_AUTHORITY_DOMAINS = {
    "instagram.com", "facebook.com", "twitter.com", "x.com", "tiktok.com",
    "reddit.com", "pinterest.com", "quora.com", "medium.com", "linkedin.com",
    "youtube.com", "tumblr.com", "substack.com", "threads.com", "flickr.com",
}


def _tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1 and t not in _STOPWORDS]


def _sanitize_snippet(text: str, max_chars: int) -> str:
    """Clean whitespace/control chars and cap length at max_chars (500)."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text or "")
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_chars:
        return cleaned[: max_chars - 1].rstrip() + "…"
    return cleaned


def domain_authority_score(url: str) -> float:
    """Score URLs higher for official, academic, reference, and established news sources."""
    if not url:
        return 0.50
    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if any(host.endswith(sfx) for sfx in _OFFICIAL_ACADEMIC_SUFFIXES):
        return 0.95
    if host in _HIGH_AUTHORITY_DOMAINS or any(host.endswith("." + d) for d in _HIGH_AUTHORITY_DOMAINS):
        return 0.90
    if host in _NEWS_DOMAINS or any(host.endswith("." + d) for d in _NEWS_DOMAINS):
        return 0.80
    if host in _LOW_AUTHORITY_DOMAINS or any(host.endswith("." + d) for d in _LOW_AUTHORITY_DOMAINS):
        return 0.15
    return 0.45


class BM25Index:
    """Minimal pure-Python BM25 index over uploaded document chunks."""

    def __init__(self, documents: list[DocumentInput], chunk_chars: int = 450) -> None:
        self.chunks: list[tuple[str, str]] = []  # (doc_name, chunk_text)
        self.doc_tokens: list[list[str]] = []
        self.df: Counter[str] = Counter()
        self.k1 = 1.5
        self.b = 0.75

        for doc in documents:
            for chunk in _chunk_text(doc.text, chunk_chars):
                toks = _tokenize(chunk)
                if not toks:
                    continue
                self.chunks.append((doc.name, chunk))
                self.doc_tokens.append(toks)
                for tok in set(toks):
                    self.df[tok] += 1

        self.n_docs = len(self.doc_tokens)
        self.avg_len = (
            sum(len(t) for t in self.doc_tokens) / self.n_docs if self.n_docs else 1.0
        )

    def search(self, query: str, top_k: int = 3, max_chars: int = 500) -> list[EvidenceSnippet]:
        if not self.n_docs:
            return []
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []

        scores: list[tuple[float, int]] = []
        for idx, doc_toks in enumerate(self.doc_tokens):
            tf = Counter(doc_toks)
            dl = len(doc_toks)
            score = 0.0
            for qt in q_tokens:
                df = self.df.get(qt, 0)
                if df == 0:
                    continue
                idf = math.log(1.0 + (self.n_docs - df + 0.5) / (df + 0.5))
                freq = tf.get(qt, 0)
                if freq == 0:
                    continue
                denom = freq + self.k1 * (1.0 - self.b + self.b * (dl / self.avg_len))
                score += idf * (freq * (self.k1 + 1.0)) / denom
            if score > 0:
                scores.append((score, idx))

        scores.sort(key=lambda x: x[0], reverse=True)
        out: list[EvidenceSnippet] = []
        for score, idx in scores[:top_k]:
            doc_name, text = self.chunks[idx]
            out.append(
                EvidenceSnippet(
                    id="",
                    source_type="document",
                    title=f"Uploaded: {doc_name}",
                    url="",
                    snippet=_sanitize_snippet(text, max_chars),
                    # Uploaded documents rank first when relevant.
                    authority_score=1.0,
                )
            )
        return out


def _chunk_text(text: str, chunk_chars: int = 450, overlap: int = 60) -> list[str]:
    clean = " ".join(text.split())
    if not clean:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + chunk_chars)
        chunks.append(clean[start:end])
        if end == len(clean):
            break
        start = max(end - overlap, start + 1)
    return chunks


def normalize_query(query: str) -> str:
    return " ".join(query.strip().lower().split())


def deduplicate_and_rank(
    snippets: list[EvidenceSnippet],
    max_snippets: int,
    max_chars: int,
) -> list[EvidenceSnippet]:
    """Deduplicate by URL/content hash and keep top N ranked by authority + source priority."""
    seen_urls: set[str] = set()
    seen_text: set[str] = set()
    unique: list[EvidenceSnippet] = []

    for s in snippets:
        clean_snip = _sanitize_snippet(s.snippet, max_chars)
        if not clean_snip:
            continue
        url_key = s.url.strip().lower().rstrip("/")
        text_key = hashlib.sha1(clean_snip[:180].lower().encode("utf-8")).hexdigest()
        if url_key and url_key in seen_urls:
            continue
        if text_key in seen_text:
            continue
        if url_key:
            seen_urls.add(url_key)
        seen_text.add(text_key)
        unique.append(s.model_copy(update={"snippet": clean_snip}))

    # Uploaded docs first, then direct citation checks (crossref/arxiv/http), then web/wiki by authority.
    def sort_key(item: EvidenceSnippet) -> tuple[int, float]:
        prio = {"document": 3, "crossref": 2, "arxiv": 2, "http": 2, "tavily": 1, "wikipedia": 1}
        return (prio.get(item.source_type, 0), item.authority_score)

    unique.sort(key=sort_key, reverse=True)
    return unique[:max_snippets]


async def _tavily_search(
    query: str,
    client: httpx.AsyncClient,
    settings: Settings,
    cache: SQLiteCache,
    cost: CostTracker,
) -> list[EvidenceSnippet]:
    if not settings.tavily_api_key:
        return []

    cached = cache.get("tavily", query)
    if cached is not None:
        cost.add_cache_hit()
        return [EvidenceSnippet.model_validate({**item, "cached": True}) for item in cached]

    payload = {
        "api_key": settings.tavily_api_key,
        "query": query,
        "search_depth": "basic",  # 1 credit per search
        "max_results": 5,
        "include_answer": False,
        "include_raw_content": False,
    }
    try:
        resp = await client.post(
            "https://api.tavily.com/search",
            json=payload,
            timeout=settings.external_timeout_seconds,
        )
        if resp.status_code != 200:
            return []
        cost.add_search_credits(1)
        results = resp.json().get("results") or []
    except httpx.HTTPError:
        return []

    snippets: list[EvidenceSnippet] = []
    for item in results:
        url = (item.get("url") or "").strip()
        title = (item.get("title") or "").strip()
        content = (item.get("content") or "").strip()
        if not content:
            continue
        snippets.append(
            EvidenceSnippet(
                id="",
                source_type="tavily",
                title=title[:160],
                url=url,
                snippet=_sanitize_snippet(content, settings.max_snippet_chars),
                authority_score=domain_authority_score(url),
            )
        )

    cache.set("tavily", query, [s.model_dump() for s in snippets])
    return snippets


async def _wikipedia_search(
    query: str,
    client: httpx.AsyncClient,
    settings: Settings,
    cache: SQLiteCache,
    cost: CostTracker,
) -> list[EvidenceSnippet]:
    cached = cache.get("wikipedia", query)
    if cached is not None:
        cost.add_cache_hit()
        return [EvidenceSnippet.model_validate({**item, "cached": True}) for item in cached]

    search_params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "srlimit": 2,
        "format": "json",
    }
    try:
        sr = await client.get(
            "https://en.wikipedia.org/w/api.php",
            params=search_params,
            timeout=settings.external_timeout_seconds,
        )
        if sr.status_code != 200:
            return []
        hits = ((sr.json().get("query") or {}).get("search")) or []
        if not hits:
            cache.set("wikipedia", query, [])
            return []

        titles = [h["title"] for h in hits if h.get("title")]
        ex = await client.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts|info",
                "exintro": 1,
                "explaintext": 1,
                "exchars": settings.max_snippet_chars,
                "inprop": "url",
                "titles": "|".join(titles[:2]),
                "format": "json",
            },
            timeout=settings.external_timeout_seconds,
        )
        if ex.status_code != 200:
            return []
        pages = ((ex.json().get("query") or {}).get("pages")) or {}
    except httpx.HTTPError:
        return []

    snippets: list[EvidenceSnippet] = []
    for page in pages.values():
        extract = (page.get("extract") or "").strip()
        if not extract:
            continue
        snippets.append(
            EvidenceSnippet(
                id="",
                source_type="wikipedia",
                title=(page.get("title") or "Wikipedia")[:160],
                url=(page.get("fullurl") or "").strip(),
                snippet=_sanitize_snippet(extract, settings.max_snippet_chars),
                authority_score=0.90,
            )
        )

    cache.set("wikipedia", query, [s.model_dump() for s in snippets])
    return snippets


async def retrieve_for_queries(
    queries: list[str],
    bm25: BM25Index,
    settings: Settings,
    cache: SQLiteCache,
    cost: CostTracker,
) -> dict[str, list[EvidenceSnippet]]:
    """Retrieve and deduplicate evidence across unique queries in parallel."""
    unique_queries: list[str] = []
    seen: set[str] = set()
    for q in queries:
        norm = normalize_query(q)
        if norm and norm not in seen:
            seen.add(norm)
            unique_queries.append(q.strip())

    if not unique_queries:
        return {}

    sem = asyncio.Semaphore(settings.concurrency_limit)
    headers = {"User-Agent": "PS01-FactVerifier/1.0 (https://github.com/local/ps01-verifier)"}

    async with httpx.AsyncClient(headers=headers) as client:
        async def _fetch_one(query: str) -> tuple[str, list[EvidenceSnippet]]:
            async with sem:
                collected: list[EvidenceSnippet] = []
                # 1. Uploaded docs first (BM25)
                doc_hits = bm25.search(
                    query,
                    top_k=settings.max_snippets_per_claim,
                    max_chars=settings.max_snippet_chars,
                )
                collected.extend(doc_hits)

                # 2. Tavily basic search (skip only if docs already gave max full hits)
                if len(collected) < settings.max_snippets_per_claim:
                    tavily_hits = await _tavily_search(query, client, settings, cache, cost)
                    collected.extend(tavily_hits)

                # 3. Wikipedia API fallback if still fewer than 2 snippets
                if len(collected) < 2:
                    wiki_hits = await _wikipedia_search(query, client, settings, cache, cost)
                    collected.extend(wiki_hits)

                ranked = deduplicate_and_rank(
                    collected,
                    max_snippets=settings.max_snippets_per_claim,
                    max_chars=settings.max_snippet_chars,
                )
                return normalize_query(query), ranked

        pairs = await asyncio.gather(*[_fetch_one(q) for q in unique_queries])

    return dict(pairs)
