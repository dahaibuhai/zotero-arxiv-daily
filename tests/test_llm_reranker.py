import datetime
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from construct_email import render_email
from llm import LLM, build_tldr_messages, fallback_tldr, strip_thinking_tags
from llm_reranker import (
    build_zotero_context,
    parse_rerank_response,
    rerank_and_filter_with_llm,
    select_shortlist_indices,
)
from providers.common import ExternalPaper


class FakeApiCompletions:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        action = self._responses.pop(0)
        if isinstance(action, Exception):
            raise action
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=action))]
        )


def make_fake_api_llm(responses, lang="English"):
    completions = FakeApiCompletions(responses)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return LLM(model="test-model", lang=lang, max_retries=3, client=client), completions


class LlmClientTests(unittest.TestCase):
    def test_strip_thinking_tags_and_bilingual_prompts(self):
        self.assertEqual(strip_thinking_tags("<think>step</think>\nFinal summary."), "Final summary.")
        self.assertIn("中文", build_tldr_messages("Chinese", "T", "A")[0]["content"])
        self.assertIn("English", build_tldr_messages("English", "T", "A")[1]["content"])

    def test_json_mode_falls_back_when_provider_rejects_response_format(self):
        err = RuntimeError("response_format json_object unsupported")
        err.status_code = 400
        llm, completions = make_fake_api_llm([err, '{"results": []}'])
        self.assertEqual(llm.generate([{"role": "user", "content": "x"}], json_mode=True), '{"results": []}')
        self.assertEqual(len(completions.calls), 2)
        self.assertIn("response_format", completions.calls[0])
        self.assertNotIn("response_format", completions.calls[1])

    def test_auth_error_is_not_retried(self):
        err = RuntimeError("Unauthorized")
        err.status_code = 401
        llm, completions = make_fake_api_llm([err, "unused"])
        with self.assertRaises(RuntimeError):
            llm.generate([{"role": "user", "content": "x"}])
        self.assertEqual(len(completions.calls), 1)

    def test_tldr_falls_back_to_abstract_excerpt_on_api_failure(self):
        err = RuntimeError("timeout")
        llm, _ = make_fake_api_llm([err, err, err])
        paper = ExternalPaper(
            title="Catalyst Discovery",
            summary="We screen solid-state electrocatalysts with equivariant neural potentials.",
            paper_id="s2-42",
        )
        with patch("providers.common.get_llm", return_value=llm), patch("llm.sleep", return_value=None):
            tldr = paper.tldr
        self.assertIn("equivariant neural potentials", tldr)
        self.assertEqual(fallback_tldr("T", "Brief abstract."), "Brief abstract.")


class LlmRerankerTests(unittest.TestCase):
    def test_parse_rerank_response_handles_fences_and_think_tags(self):
        raw = """<think>evaluate</think>
```json
{"results": [
  {"id": 1, "keep": true, "score": 88, "reason": "Strong direct fit."},
  {"id": 2, "keep": false, "score": 12, "reason": "Unrelated topic."}
]}
```"""
        parsed = parse_rerank_response(raw)
        self.assertTrue(parsed[1]["keep"])
        self.assertEqual(parsed[1]["score"], 88.0)
        self.assertFalse(parsed[2]["keep"])

    def test_shortlist_balances_sources_and_keeps_daily_arxiv_first(self):
        papers = [
            SimpleNamespace(source="arXiv", arxiv_backfill_days=14, combined_score=95.0),
            SimpleNamespace(source="arXiv", arxiv_backfill_days=0, combined_score=65.0),
            SimpleNamespace(source="Semantic Scholar", arxiv_backfill_days=0, combined_score=80.0),
            SimpleNamespace(source="Semantic Scholar", arxiv_backfill_days=0, combined_score=70.0),
        ]
        chosen = select_shortlist_indices(papers, max_candidates=2, arxiv_quota=5, semantic_scholar_quota=5)
        self.assertEqual(set(chosen), {1, 2})

    def test_rerank_filters_off_topic_blends_score_and_renders_ai_note(self):
        papers = [
            SimpleNamespace(
                title="Unrelated Finance Paper",
                summary="Stock pricing model",
                source="arXiv",
                arxiv_id="a1",
                authors=[SimpleNamespace(name="Jane Doe")],
                affiliations=None,
                tldr="Finance summary.",
                pdf_url="https://arxiv.org/pdf/1",
                code_url=None,
                keyword_hits=[],
                venue="arXiv",
                link_label="PDF",
                semantic_score=75.0,
                keyword_bonus=0.0,
                combined_score=75.0,
                score=7.5,
                publication_date="2026-10-14",
                arxiv_backfill_days=0,
                is_classic_fallback=False,
            ),
            SimpleNamespace(
                title="Equivariant Graph Neural Networks for Catalysts",
                summary="High-accuracy adsorption energy predictions",
                source="arXiv",
                arxiv_id="a2",
                authors=[SimpleNamespace(name="John Roe")],
                affiliations=None,
                tldr="Catalyst GNN summary.",
                pdf_url="https://arxiv.org/pdf/2",
                code_url=None,
                keyword_hits=["graph neural network"],
                venue="arXiv",
                link_label="PDF",
                semantic_score=72.0,
                keyword_bonus=8.0,
                combined_score=80.0,
                score=8.0,
                publication_date="2026-10-14",
                arxiv_backfill_days=0,
                is_classic_fallback=False,
            ),
        ]
        payload = json.dumps(
            {
                "results": [
                    {"id": 1, "keep": False, "score": 10, "reason": "Off-topic finance paper."},
                    {"id": 2, "keep": True, "score": 92, "reason": "Directly advances catalyst GNN modeling."},
                ]
            }
        )
        llm, _ = make_fake_api_llm([payload])
        corpus = [{"data": {"title": "GNN for adsorption energies", "dateAdded": "2026-10-01T00:00:00Z"}}]
        kept, audit = rerank_and_filter_with_llm(papers, llm, corpus=corpus, min_score=40.0)

        self.assertEqual([p.arxiv_id for p in kept], ["a2"])
        self.assertEqual(audit["rejected"], 1)
        self.assertEqual(build_zotero_context(corpus), ["GNN for adsorption energies"])

        html = render_email(
            kept,
            timezone_name="Asia/Shanghai",
            now=datetime.datetime(2026, 10, 14, 1, 0, tzinfo=datetime.timezone.utc),
        )
        self.assertIn("AI Screened: 1", html)
        self.assertIn("AI 92/100", html)
        self.assertIn("AI Relevance Note:", html)
        self.assertIn("Directly advances catalyst GNN modeling.", html)

    def test_rerank_degrades_gracefully_on_api_error_or_disabled_mode(self):
        papers = [
            SimpleNamespace(title="P1", summary="A1", source="arXiv", arxiv_id="1", combined_score=70.0, score=7.0)
        ]
        err = RuntimeError("503 unavailable")
        llm, _ = make_fake_api_llm([err, err, err])
        with patch("llm.sleep", return_value=None):
            kept, audit = rerank_and_filter_with_llm(papers, llm)
        self.assertEqual([p.arxiv_id for p in kept], ["1"])
        self.assertEqual(len(audit["errors"]), 1)

        kept_local, audit_local = rerank_and_filter_with_llm(papers, SimpleNamespace(is_api=False))
        self.assertEqual(len(kept_local), 1)
        self.assertFalse(audit_local["enabled"])


if __name__ == "__main__":
    unittest.main()
