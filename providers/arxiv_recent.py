"""Bounded category/date backfill search through arXiv's documented Atom API."""

import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

API_URL = "https://export.arxiv.org/api/query"
NS = {
    "a": "http://www.w3.org/2005/Atom",
    "x": "http://arxiv.org/schemas/atom",
    "o": "http://a9.com/-/spec/opensearch/1.1/",
}
_last_request_at = 0.0


def parse_arxiv_categories(query: str) -> list[str]:
    """Parse an ARXIV_QUERY string like 'cs.AI+cs.LG' into unique categories."""
    categories = []
    for part in (query or "").split("+"):
        category = part.strip()
        if category.lower().startswith("cat:"):
            category = category[4:].strip()
        if category:
            categories.append(category)
    return list(dict.fromkeys(categories))


def build_category_query(category: str, start: datetime, end: datetime) -> str:
    return f"cat:{category} AND submittedDate:[{start:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}]"


def request_feed(url: str) -> bytes:
    global _last_request_at
    for attempt in range(3):
        time.sleep(max(0.0, 3.0 - (time.monotonic() - _last_request_at)))
        _last_request_at = time.monotonic()
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "zotero-arxiv-daily/1.0 (literature digest)"},
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in (429, 500, 502, 503, 504):
                raise
            if attempt == 2:
                raise
            time.sleep(3 * (2 ** attempt))
    raise RuntimeError("arXiv request failed after retries.")


def parse_feed(data: bytes, start: datetime, end: datetime, paper_factory=None):
    if paper_factory is None:
        from providers.common import ExternalPaper
        paper_factory = ExternalPaper
    root = ET.fromstring(data)
    total = int(root.findtext("o:totalResults", "0", NS))
    entries = root.findall("a:entry", NS)
    papers = []
    for entry in entries:
        identifier = entry.findtext("a:id", "", NS)
        if "/api/errors" in identifier:
            raise ValueError(entry.findtext("a:summary", "arXiv API error", NS))
        published = entry.findtext("a:published", "", NS)
        timestamp = datetime.fromisoformat(published.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        if not start <= timestamp <= end:
            continue
        arxiv_id = re.sub(r"v\d+$", "", identifier.rsplit("/abs/", 1)[-1])
        if not re.fullmatch(r"\d{4}\.\d{4,5}|[a-z.-]+/\d{7}", arxiv_id):
            raise ValueError("Unexpected arXiv identifier: " + identifier)
        paper = paper_factory(
            title=" ".join(entry.findtext("a:title", "", NS).split()),
            summary=entry.findtext("a:summary", "", NS).strip(),
            authors=[author.findtext("a:name", "", NS) for author in entry.findall("a:author", NS)],
            paper_id=arxiv_id,
            doi=entry.findtext("x:doi", "", NS),
            pdf_url="https://arxiv.org/pdf/" + arxiv_id,
            publication_date=published,
            source="arXiv",
            venue="arXiv",
        )
        paper.arxiv_categories = tuple(
            category.attrib.get("term", "") for category in entry.findall("a:category", NS)
        )
        papers.append(paper)
    return papers, total, len(entries)


def fetch_recent_arxiv_papers(
    *,
    categories_raw: str,
    days: int = 7,
    skip_days: int = 0,
    now=None,
    max_results_per_category: int = 200,
    fetch_feed=None,
    paper_factory=None,
    on_error=None,
):
    """Fetch recent arXiv submissions for the configured ARXIV_QUERY categories."""
    categories = parse_arxiv_categories(categories_raw)
    if not categories:
        raise ValueError("ARXIV_QUERY must contain at least one arXiv category for backfill.")
    if not 0 <= skip_days < days <= 14 or max_results_per_category <= 0:
        raise ValueError(
            "arXiv backfill requires 0 <= skip_days < days <= 14 and a positive result budget."
        )

    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(second=0, microsecond=0)
    start = now - timedelta(days=days)
    end = now - timedelta(days=skip_days)
    # Inclusive boundaries overlap at 7 days; identity deduplication handles the overlap.
    candidates = []
    fetch_feed = fetch_feed or request_feed

    for category in categories:
        offset = 0
        try:
            while offset < max_results_per_category:
                page_size = min(100, max_results_per_category - offset)
                params = {
                    "search_query": build_category_query(category, start, end),
                    "start": offset,
                    "max_results": page_size,
                    "sortBy": "submittedDate",
                    "sortOrder": "descending",
                }
                data = fetch_feed(API_URL + "?" + urllib.parse.urlencode(params))
                papers, total, entries_count = parse_feed(data, start, end, paper_factory)
                candidates.extend(papers)
                offset += entries_count
                if not entries_count or offset >= total:
                    break
            if offset >= max_results_per_category and offset < total and on_error:
                on_error(
                    category,
                    f"Candidate limit reached ({offset}/{total}); search was truncated",
                )
        except Exception as exc:
            if on_error:
                on_error(category, exc)
            else:
                raise
    return candidates
