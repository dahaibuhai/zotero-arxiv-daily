from functools import cached_property

from llm import build_tldr_messages, fallback_tldr, get_llm
from text_matching import extract_code_url

try:
    from loguru import logger
except ImportError:
    import logging

    logger = logging.getLogger(__name__)

MAX_TLDR_PROMPT_TOKENS = 4000
MAX_TLDR_PROMPT_CHARS = 12000


def truncate_prompt(prompt: str, max_tokens: int = MAX_TLDR_PROMPT_TOKENS) -> str:
    """Truncate prompts safely using tiktoken when available, else character budget."""
    try:
        import tiktoken

        enc = tiktoken.encoding_for_model("gpt-4o")
        tokens = enc.encode(prompt)
        if len(tokens) > max_tokens:
            return enc.decode(tokens[:max_tokens])
        return prompt
    except Exception:
        return prompt[:MAX_TLDR_PROMPT_CHARS]


class SimpleAuthor:
    def __init__(self, name: str):
        self.name = name


class ExternalPaper:
    def __init__(
        self,
        title="",
        summary="",
        authors=None,
        paper_id="",
        pdf_url="",
        source="External",
        venue="",
        publication_date="",
        doi="",
        keyword_score=0.0,
        link_label="PDF",
        citation_count=0,
        influential_citation_count=0,
        is_classic_fallback=False,
        code_url=None,
    ):
        self.title = title or ""
        self.summary = summary or ""
        self.authors = [SimpleAuthor(author) for author in (authors or [])]
        self.arxiv_id = paper_id or doi or title
        self.pdf_url = pdf_url or ""
        self.source = source
        self.venue = venue or ""
        self.publication_date = publication_date or ""
        self.doi = doi or ""
        self.score = 0.0
        self.semantic_score = 0.0
        self.combined_score = 0.0
        self.keyword_bonus = 0.0
        self.keyword_score = keyword_score
        self.link_label = link_label or "Paper link"
        self.citation_count = int(citation_count or 0)
        self.influential_citation_count = int(influential_citation_count or 0)
        self.is_classic_fallback = bool(is_classic_fallback)
        self.keyword_hits = []
        self.code_url = code_url or extract_code_url(self.summary)
        self.affiliations = None
        self.llm_score = None
        self.llm_reason = ""
        self.llm_keep = None

    @cached_property
    def tldr(self) -> str:
        llm = get_llm()
        messages = build_tldr_messages(llm.lang, self.title, self.summary)
        messages[-1]["content"] = truncate_prompt(messages[-1]["content"])
        try:
            generated = llm.generate(messages=messages)
            if generated:
                return generated
        except Exception as exc:
            logger.warning(
                f"TLDR generation failed for {self.arxiv_id}; falling back to abstract excerpt: {exc}"
            )
        return fallback_tldr(self.title, self.summary)
