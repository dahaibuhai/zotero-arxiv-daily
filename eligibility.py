"""Unified, auditable eligibility gates for daily candidates and arXiv backfill."""

from collections import Counter

from dedupe import history_identity_keys, identity_keys
from keyword_ranker import evaluate_keywords


def filter_candidates(
    papers,
    sent_history,
    *,
    seen=(),
    boost_raw: str = "",
    require_raw: str = "",
    exclude_raw: str = "",
    mode: str = "boost",
    history_label: str = "Already sent within retention window",
):
    stages = {name: Counter() for name in ("fetched", "deduplicated", "history", "keywords")}
    rows = []
    kept = []
    seen_keys = set().union(*(identity_keys(p) for p in seen)) if seen else set()
    sent_keys = history_identity_keys(sent_history)

    for paper in papers:
        source = getattr(paper, "source", "")
        stages["fetched"][source] += 1
        keys = identity_keys(paper)
        reason = ""
        stage = "deduplication"

        if keys & seen_keys:
            reason = "Duplicate across batch, source, or backfill window"
        seen_keys.update(keys)

        if not reason:
            stages["deduplicated"][source] += 1
            stage = "history"
            if keys & sent_keys:
                reason = history_label

        if not reason:
            stages["history"][source] += 1
            stage = "keywords"
            score, hits, keyword_reason = evaluate_keywords(
                paper,
                boost_raw=boost_raw,
                require_raw=require_raw,
                exclude_raw=exclude_raw,
                mode=mode,
            )
            if score is None:
                reason = keyword_reason or "Filtered by keyword rules"
            else:
                paper.keyword_score = score
                paper.keyword_hits = hits

        if not reason:
            stages["keywords"][source] += 1
            kept.append(paper)
            stage = "eligible"
            reason = "Eligible candidate"

        rows.append(
            {
                "title": paper.title,
                "source": source,
                "id": str(getattr(paper, "arxiv_id", "")),
                "stage": stage,
                "reason": reason,
                "backfill_days": getattr(paper, "arxiv_backfill_days", 0),
            }
        )

    return kept, {"counts": {name: dict(count) for name, count in stages.items()}, "papers": rows}


def collect_arxiv_backfill(
    papers,
    sent_history,
    quota: int,
    fetch,
    *,
    filter_options=None,
    max_days: int = 14,
    on_audit=None,
    on_error=None,
):
    """Search 0..7 then 7..14 days only while the arXiv quota is unfilled."""
    combined = list(papers)
    if quota <= 0:
        return combined

    for days, skip_days in ((7, 0), (14, 7)):
        if days > max_days or sum(getattr(p, "source", "") == "arXiv" for p in combined) >= quota:
            break
        try:
            candidates = fetch(days=days, skip_days=skip_days)
        except Exception as exc:
            if on_error:
                on_error(days, exc)
            continue
        for paper in candidates:
            paper.arxiv_backfill_days = days
        accepted, audit = filter_candidates(
            candidates, sent_history, seen=combined, **(filter_options or {})
        )
        if on_audit:
            on_audit(days, audit)
        combined.extend(accepted)
    return combined
