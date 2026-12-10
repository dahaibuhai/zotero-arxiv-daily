"""Source-specific selection for the daily literature digest."""


ARXIV_SOURCE = "arXiv"
SEMANTIC_SCHOLAR_SOURCE = "Semantic Scholar"


def semantic_shortfall(new_semantic_count: int, semantic_scholar_quota: int) -> int:
    """Return how many vetted historical Semantic Scholar papers are needed."""
    return max(semantic_scholar_quota - new_semantic_count, 0)


def select_source_quotas(
    papers: list,
    classic_papers: list,
    *,
    arxiv_quota: int,
    semantic_scholar_quota: int,
) -> tuple[list, int, int, int]:
    """Select ranked papers without allowing one source to crowd out another.

    ``papers`` must already be ranked. Classic papers are used exclusively for
    the unfilled portion of the Semantic Scholar quota; they never replace a
    new Semantic Scholar paper or consume an arXiv slot.
    """
    if arxiv_quota < 0 or semantic_scholar_quota < 0:
        raise ValueError("Source quotas must be zero or greater.")

    arxiv = [paper for paper in papers if getattr(paper, "source", "") == ARXIV_SOURCE]
    new_semantic = [
        paper for paper in papers if getattr(paper, "source", "") == SEMANTIC_SCHOLAR_SOURCE
    ]

    # Preserve today's papers before 7-day and 14-day backfill windows,
    # even when an older paper receives a higher score.
    selected_arxiv = []
    for window in sorted({getattr(p, "arxiv_backfill_days", 0) for p in arxiv}):
        group = [p for p in arxiv if getattr(p, "arxiv_backfill_days", 0) == window]
        remaining = max(arxiv_quota - len(selected_arxiv), 0)
        selected_arxiv.extend(group[:remaining])

    selected_new_semantic = new_semantic[:semantic_scholar_quota]
    classic_needed = semantic_shortfall(len(selected_new_semantic), semantic_scholar_quota)
    selected_classic = classic_papers[:classic_needed]

    return (
        selected_arxiv + selected_new_semantic + selected_classic,
        len(selected_arxiv),
        len(selected_new_semantic),
        len(selected_classic),
    )
