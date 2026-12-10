from functools import cached_property

from llm import get_llm
from text_matching import extract_code_url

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

    @cached_property
    def tldr(self) -> str:
        llm = get_llm()
        prompt = truncate_prompt(
            f"Given the title and abstract of a scientific paper, "
            f"generate a one-sentence TLDR summary in {llm.lang}.\n\n"
            f"Title: {self.title}\n\n"
            f"Abstract: {self.summary}"
        )
        return llm.generate(
            messages=[
                {
                    "role": "system",
                    "content": "You summarize scientific papers accurately and concisely.",
                },
                {"role": "user", "content": prompt},
            ]
        )
