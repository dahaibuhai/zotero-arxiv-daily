import unittest
from types import SimpleNamespace

from keyword_ranker import combine_relevance_score, evaluate_keywords
from recommender import ZoteroRanker, compute_top_k_scores, time_decay_weights
from text_matching import contains_phrase, extract_code_url


class DummyEncoder:
    def __init__(self, similarity_rows):
        self.similarity_rows = similarity_rows
        self.encode_calls = []

    def encode(self, texts):
        self.encode_calls.append(list(texts))
        return list(texts)

    def similarity(self, candidate_features, corpus_features):
        return self.similarity_rows[: len(candidate_features)]


class TextAndKeywordTests(unittest.TestCase):
    def test_phrase_matching_handles_hyphens_accents_and_plurals(self):
        self.assertTrue(contains_phrase("High-resolution Cryo-EM of proteins", "cryo em"))
        self.assertTrue(contains_phrase("Equivariant neural networks for molecules", "neural network"))
        self.assertFalse(contains_phrase("Photographic imaging study", "graph"))
        self.assertFalse(contains_phrase("Molecular dynamics study", "dynam"))

    def test_extract_code_url_strips_punctuation_and_skips_homepages(self):
        self.assertEqual(
            extract_code_url("Code available at https://github.com/org/repo-name)."),
            "https://github.com/org/repo-name",
        )
        self.assertIsNone(extract_code_url("Visit https://github.com/ for details."))

    def test_keyword_evaluation_exclude_require_and_boost(self):
        paper = SimpleNamespace(
            title="Diffusion models for solid-state electrolytes",
            summary="We evaluate lithium ion conductivity using machine learning.",
        )
        score, hits, reason = evaluate_keywords(
            paper,
            boost_raw="diffusion model:5\nsolid state electrolyte:4",
            exclude_raw="cryptocurrency",
        )
        self.assertIsNotNone(score)
        self.assertEqual(hits, ["diffusion model", "solid state electrolyte"])
        self.assertEqual(reason, "")

        excluded_score, _, excluded_reason = evaluate_keywords(paper, exclude_raw="lithium ion")
        self.assertIsNone(excluded_score)
        self.assertIn("lithium ion", excluded_reason)

        hard_score, _, hard_reason = evaluate_keywords(
            paper, require_raw="superconductor", mode="hard"
        )
        self.assertIsNone(hard_score)
        self.assertEqual(hard_reason, "Missing required keyword")

    def test_combine_relevance_score_caps_keyword_bonus(self):
        combined, bonus = combine_relevance_score(72.0, 10.0, keyword_boost_weight=2.0)
        self.assertEqual(bonus, 20.0)
        self.assertEqual(combined, 92.0)

        low_sem, low_bonus = combine_relevance_score(55.0, 2.0, keyword_boost_weight=1.0)
        high_sem, high_bonus = combine_relevance_score(78.0, 0.0, keyword_boost_weight=1.0)
        self.assertLess(low_sem, high_sem)
        self.assertAlmostEqual(low_bonus, 10.0)
        self.assertAlmostEqual(high_bonus, 0.0)


class RecommenderTests(unittest.TestCase):
    def test_top_k_prevents_multi_topic_library_dilution(self):
        weights = time_decay_weights(10)
        # Candidate strongly matches 2 papers in one topic (0.90) and is unrelated to 8 others (0.20).
        row = [0.90, 0.90] + [0.20] * 8
        top2 = compute_top_k_scores([row], weights, top_k=2)[0]
        all10 = compute_top_k_scores([row], weights, top_k=0)[0]
        self.assertAlmostEqual(top2, 0.90, places=5)
        self.assertLess(all10, 0.45)

    def test_ranker_caches_corpus_encoding_across_multiple_passes(self):
        corpus = [
            {"data": {"abstractNote": "Topic A paper", "dateAdded": "2026-10-02T00:00:00Z"}},
            {"data": {"abstractNote": "Topic B paper", "dateAdded": "2026-10-01T00:00:00Z"}},
        ]
        encoder = DummyEncoder([[0.9, 0.1], [0.4, 0.4]])
        ranker = ZoteroRanker(corpus, top_k=1, encoder=encoder)

        first = [SimpleNamespace(summary="Cand 1"), SimpleNamespace(summary="Cand 2")]
        second = [SimpleNamespace(summary="Cand 3")]
        ranked_first = ranker.rank(first)
        ranker.rank(second)

        # Corpus encoded once + 2 candidate batches = 3 encode calls total (not 4).
        self.assertEqual(len(encoder.encode_calls), 3)
        self.assertEqual(ranked_first[0].summary, "Cand 1")
        self.assertAlmostEqual(ranked_first[0].semantic_score, 90.0)

    def test_ranker_handles_empty_corpus_safely(self):
        ranker = ZoteroRanker([], top_k=10, encoder=DummyEncoder([]))
        papers = [SimpleNamespace(summary="Candidate")]
        result = ranker.rank(papers)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].semantic_score, 0.0)
        self.assertEqual(result[0].score, 0.0)


if __name__ == "__main__":
    unittest.main()
