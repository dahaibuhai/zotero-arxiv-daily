"""Generic keyword filtering, weighted boosting, and bounded score blending."""

import math

from text_matching import contains_phrase, normalize


def parse_weighted_keywords(raw: str) -> dict[str, float]:
    rules: dict[str, float] = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            key, weight = line.rsplit(":", 1)
            key = key.strip().lower()
            if key:
                rules[key] = float(weight.strip())
        else:
            rules[line.lower()] = 1.0
    return rules


def parse_keywords(raw: str) -> list[str]:
    return [line.strip().lower() for line in (raw or "").splitlines() if line.strip()]


def find_exclusion_match(paper, exclude_terms: list[str]) -> str | None:
    """Return the first configured exclusion phrase matched by title or abstract."""
    if not exclude_terms:
        return None
    text = normalize(f"{getattr(paper, 'title', '') or ''} {getattr(paper, 'summary', '') or ''}")
    for term in exclude_terms:
        if contains_phrase(text, term, normalized=True):
            return term
    return None


def evaluate_keywords(
    paper,
    boost_raw: str = "",
    require_raw: str = "",
    exclude_raw: str = "",
    mode: str = "boost",
) -> tuple[float | None, list[str], str]:
    """Evaluate exclude, require, and weighted boost rules for a paper."""
    title = getattr(paper, "title", "") or ""
    summary = getattr(paper, "summary", "") or ""
    normalized_text = normalize(f"{title} {summary}")

    excluded = find_exclusion_match(paper, parse_keywords(exclude_raw))
    if excluded is not None:
        return None, [], f"Excluded by keyword: {excluded}"

    required = parse_keywords(require_raw)
    if (
        (mode or "boost").strip().lower() == "hard"
        and required
        and not any(contains_phrase(normalized_text, keyword, normalized=True) for keyword in required)
    ):
        return None, [], "Missing required keyword"

    boost = parse_weighted_keywords(boost_raw)
    hits: list[str] = []
    raw_score = 0.0

    for keyword, weight in boost.items():
        if contains_phrase(normalized_text, keyword, normalized=True):
            hits.append(keyword)
            raw_score += weight

    return math.log1p(max(raw_score, 0.0)), hits, ""


def keyword_score(
    paper,
    boost_raw: str = "",
    require_raw: str = "",
    exclude_raw: str = "",
    mode: str = "boost",
) -> tuple[float | None, list[str]]:
    score, hits, _ = evaluate_keywords(
        paper,
        boost_raw=boost_raw,
        require_raw=require_raw,
        exclude_raw=exclude_raw,
        mode=mode,
    )
    return score, hits


def combine_relevance_score(
    semantic_score: float,
    keyword_log_score: float,
    keyword_boost_weight: float = 1.0,
    max_keyword_bonus: float = 20.0,
) -> tuple[float, float]:
    """Combine 0..100 semantic relevance with a bounded keyword bonus.

    Keeps semantic relevance as the primary ranking signal while allowing
    configured keywords to lift on-topic papers by at most ``max_keyword_bonus``
    points on the 0..100 scale.
    """
    clamped_semantic = min(max(float(semantic_score or 0.0), 0.0), 100.0)
    raw_bonus = max(float(keyword_log_score or 0.0), 0.0) * 5.0 * max(float(keyword_boost_weight or 0.0), 0.0)
    keyword_bonus = min(raw_bonus, max(float(max_keyword_bonus), 0.0))
    combined = min(clamped_semantic + keyword_bonus, 100.0)
    return combined, keyword_bonus


def apply_keyword_rules(
    papers: list,
    boost_raw: str = "",
    require_raw: str = "",
    exclude_raw: str = "",
    mode: str = "boost",
) -> list:
    kept = []
    for paper in papers:
        score, hits = keyword_score(
            paper,
            boost_raw=boost_raw,
            require_raw=require_raw,
            exclude_raw=exclude_raw,
            mode=mode,
        )
        if score is None:
            continue
        paper.keyword_score = score
        paper.keyword_hits = hits
        kept.append(paper)
    return kept
