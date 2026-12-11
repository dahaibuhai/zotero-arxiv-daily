"""Batch LLM relevance screening and reranking with graceful degradation."""

from __future__ import annotations

from datetime import datetime
import json
import re
from typing import Sequence

from llm import is_chinese_language, strip_thinking_tags

try:
    from loguru import logger
except ImportError:
    import logging

    logger = logging.getLogger(__name__)


DEFAULT_MAX_CANDIDATES = 25
DEFAULT_BATCH_SIZE = 15
DEFAULT_MIN_SCORE = 40.0
DEFAULT_NEW_LLM_WEIGHT = 0.55
DEFAULT_CLASSIC_LLM_WEIGHT = 0.60
MAX_ABSTRACT_CHARS = 650


def _parse_date_added(item: dict) -> datetime:
    raw = (item.get("data") or {}).get("dateAdded") or ""
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=None)
        except ValueError:
            continue
    return datetime.min


def build_zotero_context(corpus: Sequence[dict], max_titles: int = 15) -> list[str]:
    """Return deduplicated recent titles from the user's Zotero library."""
    ordered = sorted(corpus or [], key=_parse_date_added, reverse=True)
    titles: list[str] = []
    seen: set[str] = set()
    for item in ordered:
        title = re.sub(r"\s+", " ", ((item.get("data") or {}).get("title") or "").strip())
        if not title:
            continue
        key = title.casefold()
        if key in seen:
            continue
        seen.add(key)
        titles.append(title[:160])
        if len(titles) >= max_titles:
            break
    return titles


def _paper_base_score(paper, is_classic: bool = False) -> float:
    if is_classic:
        return float(getattr(paper, "classic_score", 0.0) or (getattr(paper, "score", 0.0) * 10.0))
    combined = getattr(paper, "combined_score", None)
    if combined is not None and float(combined) > 0:
        return float(combined)
    raw = float(getattr(paper, "score", 0.0) or 0.0)
    return raw * 10.0 if raw <= 10.0 else raw


def select_shortlist_indices(
    papers: Sequence,
    *,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    arxiv_quota: int = 5,
    semantic_scholar_quota: int = 5,
    is_classic: bool = False,
) -> list[int]:
    """Pick a balanced top shortlist of candidate indices to send to the LLM."""
    limit = min(max(int(max_candidates), 0), len(papers))
    if limit == 0:
        return []
    if is_classic or len(papers) <= limit:
        return list(range(limit))

    arxiv_indices = [
        idx for idx, paper in enumerate(papers) if getattr(paper, "source", "") == "arXiv"
    ]
    arxiv_indices.sort(
        key=lambda idx: (
            getattr(papers[idx], "arxiv_backfill_days", 0),
            -_paper_base_score(papers[idx]),
        )
    )
    semantic_indices = [
        idx for idx, paper in enumerate(papers) if getattr(paper, "source", "") == "Semantic Scholar"
    ]
    semantic_indices.sort(key=lambda idx: -_paper_base_score(papers[idx]))
    other_indices = [
        idx
        for idx, paper in enumerate(papers)
        if getattr(paper, "source", "") not in ("arXiv", "Semantic Scholar")
    ]
    other_indices.sort(key=lambda idx: -_paper_base_score(papers[idx]))

    total_quota = max(arxiv_quota, 0) + max(semantic_scholar_quota, 0)
    if total_quota > 0 and arxiv_indices and semantic_indices:
        arxiv_target = max(1, round(limit * max(arxiv_quota, 0) / total_quota))
        semantic_target = max(1, limit - arxiv_target)
    elif arxiv_indices and not semantic_indices:
        arxiv_target = limit
        semantic_target = 0
    else:
        arxiv_target = 0
        semantic_target = limit

    chosen: list[int] = []
    chosen_set: set[int] = set()

    def _take(pool: list[int], count: int) -> None:
        for idx in pool:
            if len(chosen) >= limit or count <= 0:
                break
            if idx not in chosen_set:
                chosen.append(idx)
                chosen_set.add(idx)
                count -= 1

    _take(arxiv_indices, arxiv_target)
    _take(semantic_indices, semantic_target)

    remaining = [idx for idx in arxiv_indices + semantic_indices + other_indices if idx not in chosen_set]
    remaining.sort(key=lambda idx: -_paper_base_score(papers[idx]))
    _take(remaining, limit - len(chosen))
    return chosen


def _parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value or "").strip().lower()
    if text in ("true", "1", "yes", "y", "keep"):
        return True
    if text in ("false", "0", "no", "n", "drop", "reject"):
        return False
    return True


def _parse_score(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return min(max(float(value), 0.0), 100.0)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    if not match:
        return None
    return min(max(float(match.group(0)), 0.0), 100.0)


def _extract_json_payload(raw_text: str):
    cleaned = strip_thinking_tags(raw_text)
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip()
    if not cleaned:
        return None

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = cleaned.find(open_ch)
        end = cleaned.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    return None


def parse_rerank_response(raw_text: str) -> dict[int, dict]:
    """Parse structured LLM reranking output into {id: {keep, score, reason}}."""
    payload = _extract_json_payload(raw_text)
    if isinstance(payload, dict):
        items = None
        for key in ("results", "papers", "items", "evaluations"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        if items is None:
            items = [payload] if "id" in payload else []
    elif isinstance(payload, list):
        items = payload
    else:
        return {}

    parsed: dict[int, dict] = {}
    for entry in items:
        if not isinstance(entry, dict):
            continue
        raw_id = entry.get("id")
        try:
            item_id = int(str(raw_id).strip().lstrip("#"))
        except (TypeError, ValueError):
            continue
        if item_id <= 0:
            continue

        score = _parse_score(entry.get("score"))
        if score is None:
            continue
        keep = _parse_bool(entry.get("keep", score >= DEFAULT_MIN_SCORE))
        reason = re.sub(r"\s+", " ", str(entry.get("reason") or "").strip())[:200]
        parsed[item_id] = {"keep": keep, "score": score, "reason": reason}
    return parsed


def _summarize_keywords(raw: str, max_items: int = 18) -> str:
    terms = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        term = line.rsplit(":", 1)[0].strip() if ":" in line else line
        if term and term not in terms:
            terms.append(term)
        if len(terms) >= max_items:
            break
    return ", ".join(terms)


def build_rerank_messages(
    batch_papers: Sequence,
    *,
    zotero_titles: Sequence[str] = (),
    research_profile: str = "",
    keywords_boost: str = "",
    keywords_exclude: str = "",
    language: str = "English",
    is_classic: bool = False,
) -> list[dict]:
    """Build compact batch-screening prompt messages requesting strict JSON."""
    chinese = is_chinese_language(language)
    reason_lang_rule = (
        "reason 必须用简明中文（不超过 40 字），说明为什么契合或为何淘汰。"
        if chinese
        else f"reason must be a concise single sentence in {language or 'English'} (under 25 words)."
    )

    context_parts = []
    if (research_profile or "").strip():
        context_parts.append(f"Research profile:\n{research_profile.strip()}")
    if zotero_titles:
        titles_block = "\n".join(f"- {title}" for title in zotero_titles)
        context_parts.append(f"Recent papers in the user's Zotero library:\n{titles_block}")
    boost_summary = _summarize_keywords(keywords_boost)
    if boost_summary:
        context_parts.append(f"Preferred keywords: {boost_summary}")
    exclude_summary = _summarize_keywords(keywords_exclude)
    if exclude_summary:
        context_parts.append(f"Excluded topics/keywords: {exclude_summary}")
    context_text = "\n\n".join(context_parts) or "Use general scientific relevance to the candidate pool."

    paper_blocks = []
    for idx, paper in enumerate(batch_papers, start=1):
        title = re.sub(r"\s+", " ", (getattr(paper, "title", "") or "").strip())
        abstract = re.sub(r"\s+", " ", (getattr(paper, "summary", "") or "").strip())
        if len(abstract) > MAX_ABSTRACT_CHARS:
            abstract = abstract[:MAX_ABSTRACT_CHARS].rsplit(" ", 1)[0] + "..."
        source = getattr(paper, "source", "") or "Unknown"
        venue = getattr(paper, "venue", "") or ""
        pub = (getattr(paper, "publication_date", "") or "")[:10]
        meta = [source]
        if venue and venue != source:
            meta.append(venue)
        if pub:
            meta.append(pub)
        if is_classic:
            meta.append(f"citations={int(getattr(paper, 'citation_count', 0) or 0)}")
        paper_blocks.append(
            f"[{idx}] ({' | '.join(meta)})\nTitle: {title}\nAbstract: {abstract}"
        )

    system_prompt = (
        "You are an expert scientific literature curator screening candidate papers for a researcher. "
        "Evaluate each candidate strictly on topical relevance to the researcher's profile and Zotero library. "
        "Reject superficial keyword overlaps, unrelated domains, or tangential papers with keep=false. "
        "Assign an integer relevance score from 0 to 100 (90-100: core direct match; 70-89: strong relevant match; "
        "45-69: moderately useful adjacent work; 0-44: tangential or off-topic). "
        f"{reason_lang_rule} "
        "Return ONLY valid JSON matching exactly: "
        '{"results": [{"id": 1, "keep": true, "score": 85, "reason": "..."}]} '
        "covering every candidate id once with no extra markdown or commentary."
    )
    user_prompt = (
        f"{context_text}\n\n"
        f"Evaluate the following {len(batch_papers)} candidate papers:\n\n"
        + "\n\n".join(paper_blocks)
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def rerank_and_filter_with_llm(
    papers: Sequence,
    llm,
    *,
    corpus: Sequence[dict] = (),
    research_profile: str = "",
    keywords_boost: str = "",
    keywords_exclude: str = "",
    language: str = "English",
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    batch_size: int = DEFAULT_BATCH_SIZE,
    min_score: float = DEFAULT_MIN_SCORE,
    arxiv_quota: int = 5,
    semantic_scholar_quota: int = 5,
    is_classic: bool = False,
) -> tuple[list, dict]:
    """Screen and rerank top candidate papers with an LLM API.

    On any API or parsing error, affected papers fall back cleanly to their
    existing Zotero/keyword ordering so digest delivery is never blocked.
    """
    candidates = list(papers)
    audit: dict = {
        "enabled": False,
        "evaluated": 0,
        "kept": len(candidates),
        "rejected": 0,
        "errors": [],
        "decisions": [],
    }
    if not candidates:
        return candidates, audit
    if llm is None or not getattr(llm, "is_api", False):
        audit["skipped_reason"] = "LLM API mode is not active"
        return candidates, audit

    shortlist_indices = select_shortlist_indices(
        candidates,
        max_candidates=max_candidates,
        arxiv_quota=arxiv_quota,
        semantic_scholar_quota=semantic_scholar_quota,
        is_classic=is_classic,
    )
    if not shortlist_indices:
        audit["skipped_reason"] = "max_candidates is 0"
        return candidates, audit

    audit["enabled"] = True
    zotero_titles = build_zotero_context(corpus)
    effective_batch = max(1, int(batch_size or DEFAULT_BATCH_SIZE))
    threshold = float(min_score)
    decisions_by_index: dict[int, dict] = {}

    for start in range(0, len(shortlist_indices), effective_batch):
        chunk_indices = shortlist_indices[start : start + effective_batch]
        chunk_papers = [candidates[idx] for idx in chunk_indices]
        messages = build_rerank_messages(
            chunk_papers,
            zotero_titles=zotero_titles,
            research_profile=research_profile,
            keywords_boost=keywords_boost,
            keywords_exclude=keywords_exclude,
            language=language,
            is_classic=is_classic,
        )
        try:
            raw = llm.generate(messages=messages, temperature=0.0, json_mode=True)
            parsed = parse_rerank_response(raw)
            if not parsed:
                raise ValueError("LLM reranker returned no parseable JSON decisions")
            for local_id, orig_idx in enumerate(chunk_indices, start=1):
                if local_id in parsed:
                    decisions_by_index[orig_idx] = parsed[local_id]
        except Exception as exc:
            logger.warning(
                f"LLM batch screening failed for chunk {start + 1}-{start + len(chunk_indices)}; "
                f"keeping batch unchanged: {exc}"
            )
            audit["errors"].append(
                {"chunk": f"{start + 1}-{start + len(chunk_indices)}", "error": str(exc)}
            )

    kept: list = []
    rejected_count = 0
    for idx, paper in enumerate(candidates):
        decision = decisions_by_index.get(idx)
        if decision is None:
            kept.append(paper)
            continue

        llm_score = decision["score"]
        llm_keep = bool(decision["keep"]) and llm_score >= threshold
        llm_reason = decision["reason"]

        paper.llm_score = llm_score
        paper.llm_keep = llm_keep
        paper.llm_reason = llm_reason

        audit["decisions"].append(
            {
                "title": getattr(paper, "title", ""),
                "source": getattr(paper, "source", ""),
                "id": str(getattr(paper, "arxiv_id", "")),
                "llm_score": round(llm_score, 1),
                "keep": llm_keep,
                "reason": llm_reason,
            }
        )

        if not llm_keep:
            rejected_count += 1
            continue

        if is_classic:
            impact = float(getattr(paper, "impact_percent", 0.0) or 0.0) / 100.0
            sem_rel = float(getattr(paper, "relevance_percent", 0.0) or 0.0) / 100.0
            kw_comp = float(getattr(paper, "keyword_percent", 0.0) or 0.0) / 100.0
            blended_rel = (DEFAULT_CLASSIC_LLM_WEIGHT * (llm_score / 100.0)) + (
                (1.0 - DEFAULT_CLASSIC_LLM_WEIGHT) * sem_rel
            )
            final_score = (0.55 * impact) + (0.35 * blended_rel) + (0.10 * kw_comp)
            paper.classic_score = min(max(final_score * 100.0, 0.0), 100.0)
            paper.score = paper.classic_score / 10.0
        else:
            base = _paper_base_score(paper, is_classic=False)
            blended = (DEFAULT_NEW_LLM_WEIGHT * llm_score) + ((1.0 - DEFAULT_NEW_LLM_WEIGHT) * base)
            paper.combined_score = min(max(blended, 0.0), 100.0)
            paper.score = paper.combined_score / 10.0

        kept.append(paper)

    if is_classic:
        kept.sort(key=lambda paper: _paper_base_score(paper, is_classic=True), reverse=True)
    else:
        kept.sort(key=lambda paper: _paper_base_score(paper, is_classic=False), reverse=True)

    audit["evaluated"] = len(decisions_by_index)
    audit["kept"] = len(kept)
    audit["rejected"] = rejected_count
    return kept, audit
