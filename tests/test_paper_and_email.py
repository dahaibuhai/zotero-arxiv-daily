import datetime
import importlib
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from construct_email import get_stars, render_email


class PaperSafetyTests(unittest.TestCase):
    def setUp(self):
        stubs = {}
        for mod_name in ("arxiv", "loguru", "llm"):
            if mod_name not in sys.modules:
                if mod_name == "arxiv":
                    stubs[mod_name] = types.SimpleNamespace(Result=object)
                elif mod_name == "loguru":
                    stubs[mod_name] = types.SimpleNamespace(
                        logger=types.SimpleNamespace(
                            debug=lambda *a, **k: None,
                            warning=lambda *a, **k: None,
                            info=lambda *a, **k: None,
                        )
                    )
                else:
                    stubs[mod_name] = types.SimpleNamespace(get_llm=lambda: None)
        with patch.dict(sys.modules, stubs):
            if "paper" in sys.modules:
                self.paper_mod = importlib.reload(sys.modules["paper"])
            else:
                self.paper_mod = importlib.import_module("paper")

    def test_parse_affiliations_rejects_code_injection_safely(self):
        executed = []
        malicious = "[__import__('os').system('echo should-not-run')]"
        self.assertIsNone(self.paper_mod.parse_affiliations_response(malicious))
        self.assertEqual(executed, [])

    def test_parse_affiliations_accepts_clean_list_and_preserves_order(self):
        raw = "Here are the institutions: ['MIT', 'Stanford University', 'MIT']"
        self.assertEqual(
            self.paper_mod.parse_affiliations_response(raw),
            ["MIT", "Stanford University"],
        )

    def test_join_tex_contents_skips_none_all_entry(self):
        tex_map = {"intro.tex": "\\section{Introduction} Hello", "all": None}
        joined = self.paper_mod.join_tex_contents(tex_map)
        self.assertIn("Introduction", joined)


class EmailRenderTests(unittest.TestCase):
    def test_calibrated_star_range_differentiates_scores(self):
        self.assertEqual(get_stars(45.0), "")
        mid = get_stars(66.0)
        high = get_stars(92.0)
        self.assertLess(mid.count("⭐"), high.count("⭐"))
        self.assertEqual(high.count("⭐"), 5)

    def test_render_email_includes_overview_escapes_html_and_blocks_js_urls(self):
        papers = [
            SimpleNamespace(
                title="Safe <script>alert(1)</script> Title",
                authors=[SimpleNamespace(name="Alice <b>Smith</b>")],
                affiliations=["ETH Zurich"],
                arxiv_id="2610.12345",
                tldr="One-sentence summary.",
                pdf_url="https://arxiv.org/pdf/2610.12345",
                code_url="javascript:alert(1)",
                keyword_hits=["diffusion model"],
                source="arXiv",
                venue="arXiv",
                link_label="PDF",
                semantic_score=76.0,
                keyword_bonus=8.0,
                combined_score=84.0,
                score=8.4,
                publication_date="2026-10-14T00:00:00Z",
                arxiv_backfill_days=7,
                is_classic_fallback=False,
            ),
            SimpleNamespace(
                title="Classic Landmark Paper",
                authors=[SimpleNamespace(name="Bob Lee")],
                affiliations=None,
                arxiv_id="10.1000/classic",
                tldr="Classic summary.",
                pdf_url="https://example.org/paper.pdf",
                code_url="https://github.com/org/repo",
                keyword_hits=[],
                source="Semantic Scholar",
                venue="Nature",
                link_label="PDF",
                classic_score=88.0,
                combined_score=88.0,
                relevance_percent=80.0,
                impact_percent=95.0,
                citation_count=512,
                influential_citation_count=42,
                score=8.8,
                publication_date="2020-05-01",
                is_classic_fallback=True,
            ),
        ]

        html = render_email(
            papers,
            timezone_name="Asia/Shanghai",
            now=datetime.datetime(2026, 10, 14, 1, 0, tzinfo=datetime.timezone.utc),
        )
        self.assertIn("Daily Literature Digest · 2026-10-14", html)
        self.assertIn("arXiv Backfill: 1", html)
        self.assertIn("Classic Fallback: 1", html)
        self.assertIn("Semantic 76/100 + 8 keyword boost", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("javascript:alert(1)", html)
        self.assertIn("https://github.com/org/repo", html)


if __name__ == "__main__":
    unittest.main()
