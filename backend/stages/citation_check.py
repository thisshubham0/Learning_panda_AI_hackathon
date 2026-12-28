"""Stage 2b: Verify DOIs, arXiv IDs, paper titles, and URLs with SSRF protection."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
from urllib.parse import quote, urljoin, urlparse

import httpx

from backend.cache import SQLiteCache
from backend.config import Settings
from backend.cost import CostTracker
from backend.schemas import CitationCheckResult, EvidenceSnippet

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)]+)", re.IGNORECASE)
_ARXIV_RE = re.compile(r"\barxiv\s*:\s*(\d{4}\.\d{4,5}(?:v\d+)?)\b", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s\"'<>\]\)]+", re.IGNORECASE)
_QUOTED_TITLE_RE = re.compile(r'["“]([^"”]{12,180})["”]')

_USER_AGENT = "PS01-FactVerifier/1.0 (https://github.com/local/ps01-verifier)"
_MAX_REDIRECTS = 5


def _clean_trailing_punct(token: str) -> str:
    return token.rstrip(".,;:!?)")


def extract_identifiers(text: str) -> list[tuple[str, str]]:
    """Return deduplicated list of (kind, identifier) found in a citation claim."""
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: str) -> None:
        cleaned = _clean_trailing_punct(value.strip())
        key = (kind, cleaned.lower())
        if cleaned and key not in seen:
            seen.add(key)
            found.append((kind, cleaned))

    for m in _DOI_RE.finditer(text):
        add("doi", m.group(1))
    for m in _ARXIV_RE.finditer(text):
        add("arxiv", m.group(1))
    for m in _URL_RE.finditer(text):
        url = m.group(0)
        # Skip raw DOI resolver URLs if we already extracted the DOI.
        if "doi.org/10." in url.lower():
            continue
        add("url", url)
    # Only search Crossref by quoted title when no stronger ID was found.
    if not found:
        for m in _QUOTED_TITLE_RE.finditer(text):
            add("title", m.group(1))
    return found


def is_public_url(url: str) -> tuple[bool, str]:
    """Validate URL scheme and verify all resolved IPs are globally routable (SSRF guard)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, f"Blocked scheme: {parsed.scheme or 'none'}"
    host = parsed.hostname
    if not host:
        return False, "Missing hostname."

    # Block raw literal IPs immediately if non-global.
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False, f"Blocked non-public IP: {ip}"
        return True, ""
    except ValueError:
        pass

    # Resolve hostname and reject if ANY address is private/loopback/link-local/reserved.
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        return False, f"DNS resolution failed: {exc}"

    if not infos:
        return False, "Host resolved to no IP addresses."

    for info in infos:
        raw_ip = info[4][0]
        ip = ipaddress.ip_address(raw_ip)
        if not ip.is_global:
            return False, f"Blocked non-public resolved IP: {ip}"
    return True, ""


def _title_tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2}


def _title_matches(query: str, candidate: str) -> bool:
    q = _title_tokens(query)
    c = _title_tokens(candidate)
    if not q or not c:
        return False
    overlap = len(q & c) / len(q)
    return overlap >= 0.80


async def check_doi(
    doi: str,
    client: httpx.AsyncClient,
    settings: Settings,
) -> CitationCheckResult:
    url = f"https://api.crossref.org/works/{quote(doi, safe='')}"
    try:
        resp = await client.get(url, timeout=settings.external_timeout_seconds)
    except httpx.HTTPError as exc:
        return CitationCheckResult(
            status="unverifiable",
            identifier=doi,
            kind="doi",
            reason=f"Crossref lookup failed/timed out: {type(exc).__name__}",
        )

    if resp.status_code == 404:
        return CitationCheckResult(
            status="fabricated",
            identifier=doi,
            kind="doi",
            http_status=404,
            reason="DOI does not exist in Crossref.",
        )
    if resp.status_code != 200:
        return CitationCheckResult(
            status="unverifiable",
            identifier=doi,
            kind="doi",
            http_status=resp.status_code,
            reason=f"Crossref returned HTTP {resp.status_code}.",
        )

    msg = resp.json().get("message", {})
    title = (msg.get("title") or ["Untitled"])[0]
    authors = ", ".join(
        f"{a.get('given', '')} {a.get('family', '')}".strip()
        for a in (msg.get("author") or [])[:4]
    )
    year = ""
    date_parts = (msg.get("issued") or {}).get("date-parts") or [[]]
    if date_parts and date_parts[0]:
        year = str(date_parts[0][0])
    container = (msg.get("container-title") or [""])[0]
    snippet = f"Crossref DOI verified: \"{title}\" by {authors or 'unknown'} ({year or 'n.d.'}) {container}".strip()
    return CitationCheckResult(
        status="valid",
        identifier=doi,
        kind="doi",
        http_status=200,
        reason="DOI found in Crossref.",
        evidence=EvidenceSnippet(
            id="",
            source_type="crossref",
            title=title[:160],
            url=f"https://doi.org/{doi}",
            snippet=snippet[: settings.max_snippet_chars],
            authority_score=0.95,
        ),
    )


async def check_arxiv(
    arxiv_id: str,
    client: httpx.AsyncClient,
    settings: Settings,
) -> CitationCheckResult:
    url = f"https://export.arxiv.org/api/query?id_list={quote(arxiv_id, safe='')}"
    try:
        resp = await client.get(url, timeout=settings.external_timeout_seconds)
    except httpx.HTTPError as exc:
        return CitationCheckResult(
            status="unverifiable",
            identifier=arxiv_id,
            kind="arxiv",
            reason=f"arXiv lookup failed/timed out: {type(exc).__name__}",
        )

    if resp.status_code != 200:
        return CitationCheckResult(
            status="unverifiable",
            identifier=arxiv_id,
            kind="arxiv",
            http_status=resp.status_code,
            reason=f"arXiv returned HTTP {resp.status_code}.",
        )

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    try:
        root = ET.fromstring(resp.text)
    except ET.ParseError:
        return CitationCheckResult(
            status="unverifiable",
            identifier=arxiv_id,
            kind="arxiv",
            reason="Could not parse arXiv XML response.",
        )

    entries = root.findall("atom:entry", ns)
    # arXiv returns an entry with <title>Error</title> when an ID is invalid/missing.
    valid_entries = [
        e for e in entries
        if (e.findtext("atom:title", default="", namespaces=ns) or "").strip().lower() != "error"
        and (e.findtext("atom:id", default="", namespaces=ns) or "").strip()
    ]
    if not valid_entries:
        return CitationCheckResult(
            status="fabricated",
            identifier=arxiv_id,
            kind="arxiv",
            http_status=200,
            reason="arXiv ID does not exist.",
        )

    entry = valid_entries[0]
    title = " ".join((entry.findtext("atom:title", default="", namespaces=ns) or "").split())
    summary = " ".join((entry.findtext("atom:summary", default="", namespaces=ns) or "").split())
    authors = ", ".join(
        a.findtext("atom:name", default="", namespaces=ns).strip()
        for a in entry.findall("atom:author", ns)[:4]
    )
    snippet = f"arXiv verified: \"{title}\" by {authors}. {summary}".strip()
    return CitationCheckResult(
        status="valid",
        identifier=arxiv_id,
        kind="arxiv",
        http_status=200,
        reason="Paper found on arXiv.",
        evidence=EvidenceSnippet(
            id="",
            source_type="arxiv",
            title=title[:160],
            url=f"https://arxiv.org/abs/{arxiv_id}",
            snippet=snippet[: settings.max_snippet_chars],
            authority_score=0.95,
        ),
    )


async def check_title_crossref(
    title: str,
    client: httpx.AsyncClient,
    settings: Settings,
) -> CitationCheckResult:
    url = f"https://api.crossref.org/works?query.title={quote(title)}&rows=3"
    try:
        resp = await client.get(url, timeout=settings.external_timeout_seconds)
    except httpx.HTTPError as exc:
        return CitationCheckResult(
            status="unverifiable",
            identifier=title,
            kind="title",
            reason=f"Crossref title search failed/timed out: {type(exc).__name__}",
        )

    if resp.status_code != 200:
        return CitationCheckResult(
            status="unverifiable",
            identifier=title,
            kind="title",
            http_status=resp.status_code,
            reason=f"Crossref title search returned HTTP {resp.status_code}.",
        )

    items = (resp.json().get("message") or {}).get("items") or []
    for item in items:
        cand = (item.get("title") or [""])[0]
        if _title_matches(title, cand):
            doi = item.get("DOI", "")
            authors = ", ".join(
                f"{a.get('given', '')} {a.get('family', '')}".strip()
                for a in (item.get("author") or [])[:4]
            )
            year = ""
            dp = (item.get("issued") or {}).get("date-parts") or [[]]
            if dp and dp[0]:
                year = str(dp[0][0])
            snippet = f"Crossref title match: \"{cand}\" by {authors or 'unknown'} ({year or 'n.d.'}) DOI: {doi}"
            return CitationCheckResult(
                status="valid",
                identifier=title,
                kind="title",
                http_status=200,
                reason="Matching paper title found in Crossref.",
                evidence=EvidenceSnippet(
                    id="",
                    source_type="crossref",
                    title=cand[:160],
                    url=f"https://doi.org/{doi}" if doi else "",
                    snippet=snippet[: settings.max_snippet_chars],
                    authority_score=0.90,
                ),
            )

    # Title searches are ambiguous (papers may be on books/blogs/paywalled journals),
    # so stay conservative and mark unverifiable rather than fabricated.
    return CitationCheckResult(
        status="unverifiable",
        identifier=title,
        kind="title",
        reason="No strong Crossref title match found; cannot confirm non-existence from title alone.",
    )


async def check_url(
    url: str,
    client: httpx.AsyncClient,
    settings: Settings,
) -> CitationCheckResult:
    """Check URL existence safely with manual redirect hop validation against SSRF."""
    current = url
    for _ in range(_MAX_REDIRECTS + 1):
        ok, reason = is_public_url(current)
        if not ok:
            return CitationCheckResult(
                status="unverifiable",
                identifier=url,
                kind="url",
                reason=f"Blocked unsafe URL ({reason}).",
            )
        try:
            resp = await client.head(
                current,
                follow_redirects=False,
                timeout=settings.external_timeout_seconds,
            )
            # Some servers reject HEAD with 405/403; retry with GET headers-only.
            if resp.status_code in (405, 400):
                resp = await client.get(
                    current,
                    follow_redirects=False,
                    timeout=settings.external_timeout_seconds,
                )
        except httpx.HTTPError as exc:
            return CitationCheckResult(
                status="unverifiable",
                identifier=url,
                kind="url",
                reason=f"URL request failed/timed out: {type(exc).__name__}",
            )

        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location")
            if not location:
                return CitationCheckResult(
                    status="unverifiable",
                    identifier=url,
                    kind="url",
                    http_status=resp.status_code,
                    reason="Redirect missing Location header.",
                )
            current = urljoin(current, location)
            continue

        if resp.status_code in (404, 410):
            return CitationCheckResult(
                status="fabricated",
                identifier=url,
                kind="url",
                http_status=resp.status_code,
                reason=f"URL clearly does not exist (HTTP {resp.status_code}).",
            )

        if resp.status_code in (401, 403, 429) or resp.status_code >= 500:
            return CitationCheckResult(
                status="unverifiable",
                identifier=url,
                kind="url",
                http_status=resp.status_code,
                reason=f"HTTP {resp.status_code} (blocked, paywalled, rate-limited, or server error).",
            )

        if 200 <= resp.status_code < 300:
            title_text = urlparse(current).netloc
            snippet_text = f"URL reachable (HTTP {resp.status_code}): {current}"
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/html" in ctype or not ctype:
                try:
                    # Fetch only the first 16KB for title/description metadata.
                    async with client.stream(
                        "GET",
                        current,
                        follow_redirects=False,
                        timeout=settings.external_timeout_seconds,
                    ) as stream_resp:
                        buf = bytearray()
                        async for chunk in stream_resp.aiter_bytes():
                            buf.extend(chunk)
                            if len(buf) >= 16384:
                                break
                    html = buf.decode("utf-8", errors="ignore")
                    tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
                    dm = re.search(
                        r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
                        html,
                        re.IGNORECASE,
                    )
                    parts = [f"URL verified (HTTP {resp.status_code}): {current}"]
                    if tm:
                        t_clean = " ".join(tm.group(1).split())
                        if t_clean:
                            title_text = t_clean[:160]
                            parts.append(f"Title: {t_clean}")
                    if dm:
                        d_clean = " ".join(dm.group(1).split())
                        if d_clean:
                            parts.append(f"Description: {d_clean}")
                    snippet_text = " — ".join(parts)
                except httpx.HTTPError:
                    pass
            from backend.stages.retrieve import domain_authority_score

            return CitationCheckResult(
                status="valid",
                identifier=url,
                kind="url",
                http_status=resp.status_code,
                reason=f"URL resolved successfully (HTTP {resp.status_code}).",
                evidence=EvidenceSnippet(
                    id="",
                    source_type="http",
                    title=title_text,
                    url=current,
                    snippet=snippet_text[: settings.max_snippet_chars],
                    authority_score=max(0.75, domain_authority_score(current)),
                ),
            )

        return CitationCheckResult(
            status="unverifiable",
            identifier=url,
            kind="url",
            http_status=resp.status_code,
            reason=f"Unexpected HTTP status {resp.status_code}.",
        )

    return CitationCheckResult(
        status="unverifiable",
        identifier=url,
        kind="url",
        reason="Too many redirects.",
    )


async def check_citations_for_claim(
    text: str,
    settings: Settings,
    cache: SQLiteCache,
    cost: CostTracker,
    client: httpx.AsyncClient | None = None,
) -> list[CitationCheckResult]:
    """Check all extracted citation identifiers in parallel with SQLite caching."""
    identifiers = extract_identifiers(text)
    if not identifiers:
        return []

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(headers={"User-Agent": _USER_AGENT})

    async def _run_one(kind: str, ident: str) -> CitationCheckResult:
        cache_key = f"{kind}:{ident}"
        cached = cache.get("citation", cache_key)
        if cached is not None:
            cost.add_cache_hit()
            return CitationCheckResult.model_validate(cached)

        assert client is not None
        if kind == "doi":
            res = await check_doi(ident, client, settings)
        elif kind == "arxiv":
            res = await check_arxiv(ident, client, settings)
        elif kind == "title":
            res = await check_title_crossref(ident, client, settings)
        else:
            res = await check_url(ident, client, settings)

        cache.set("citation", cache_key, res.model_dump())
        return res

    try:
        return await asyncio.gather(*[_run_one(k, i) for k, i in identifiers])
    finally:
        if owns_client and client is not None:
            await client.aclose()
