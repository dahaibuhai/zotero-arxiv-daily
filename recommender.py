"""Zotero semantic relevance ranking with single-load caching and Top-K weighting."""

from __future__ import annotations

from datetime import datetime
import math
from typing import Iterable, Sequence

DEFAULT_EMBEDDING_MODEL = "avsolatorio/GIST-small-Embedding-v0"


def _parse_date_added(item: dict) -> datetime:
    raw = (item.get("data") or {}).get("dateAdded") or ""
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=None)
        except ValueError:
            continue
    return datetime.min


def time_decay_weights(corpus_size: int) -> list[float]:
    """Return unnormalized logarithmic recency weights for newest-first corpus items."""
    return [1.0 / (1.0 + math.log10(index + 1)) for index in range(corpus_size)]


def compute_top_k_scores(
    similarity_rows: Sequence[Sequence[float]],
    weights: Sequence[float],
    top_k: int = 10,
) -> list[float]:
    """Compute time-weighted similarity scores in 0..1 using Top-K nearest Zotero papers.

    Using Top-K prevents multi-topic Zotero libraries from diluting papers that
    strongly match one specific research thread. Set ``top_k <= 0`` to average
    over the entire library.
    """
    corpus_size = len(weights)
    if corpus_size == 0:
        return [0.0 for _ in similarity_rows]

    use_top_k = top_k > 0 and top_k < corpus_size
    results: list[float] = []
    for row in similarity_rows:
        values = [float(value) for value in row]
        if use_top_k:
            indices = sorted(range(corpus_size), key=lambda idx: values[idx], reverse=True)[:top_k]
        else:
            indices = range(corpus_size)

        weight_sum = sum(weights[idx] for idx in indices)
        if weight_sum <= 0:
            score = 0.0
        else:
            score = sum(values[idx] * weights[idx] for idx in indices) / weight_sum
        results.append(min(max(score, 0.0), 1.0))
    return results


class ZoteroRanker:
    """Caches the embedding model and Zotero corpus vectors across ranking passes."""

    def __init__(
        self,
        corpus: list[dict],
        model: str = DEFAULT_EMBEDDING_MODEL,
        top_k: int = 10,
        encoder=None,
    ):
        self.model = model
        self.top_k = int(top_k)
        self.corpus = sorted(corpus or [], key=_parse_date_added, reverse=True)
        self.weights = time_decay_weights(len(self.corpus))
        self._encoder = encoder
        self._corpus_features = None

    def _get_encoder(self):
        if self._encoder is None:
            from sentence_transformers import SentenceTransformer

            self._encoder = SentenceTransformer(self.model)
        return self._encoder

    def _get_corpus_features(self):
        if self._corpus_features is None:
            encoder = self._get_encoder()
            abstracts = [
                (paper.get("data") or {}).get("abstractNote") or ""
                for paper in self.corpus
            ]
            self._corpus_features = encoder.encode(abstracts)
        return self._corpus_features

    def rank(self, candidates: Iterable) -> list:
        candidates = list(candidates)
        if not candidates:
            return []
        if not self.corpus:
            for paper in candidates:
                paper.semantic_score = 0.0
                paper.score = 0.0
            return candidates

        encoder = self._get_encoder()
        corpus_features = self._get_corpus_features()
        candidate_features = encoder.encode(
            [getattr(paper, "summary", "") or getattr(paper, "title", "") or "" for paper in candidates]
        )
        similarity_matrix = encoder.similarity(candidate_features, corpus_features)
        if hasattr(similarity_matrix, "tolist"):
            similarity_rows = similarity_matrix.tolist()
        else:
            similarity_rows = similarity_matrix

        normalized_scores = compute_top_k_scores(similarity_rows, self.weights, top_k=self.top_k)
        for relevance, paper in zip(normalized_scores, candidates):
            paper.semantic_score = relevance * 100.0
            paper.score = relevance * 10.0

        return sorted(candidates, key=lambda paper: paper.score, reverse=True)


def rerank_paper(
    candidate: list,
    corpus: list[dict],
    model: str = DEFAULT_EMBEDDING_MODEL,
    top_k: int = 10,
) -> list:
    return ZoteroRanker(corpus, model=model, top_k=top_k).rank(candidate)
