"""Domain-agnostic text normalization, phrase matching, and code URL extraction."""

import re
import unicodedata


CODE_URL_PATTERN = re.compile(
    r"https?://(?:www\.)?(?:github\.com|gitlab\.com|codeberg\.org|huggingface\.co)/[^\s<>\"'\)\]\},;]+",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    """Fold case, strip accents, and collapse punctuation into single spaces."""
    folded = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", (text or "").casefold())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", folded)).strip()


def contains_phrase(text: str, phrase: str, *, normalized: bool = False) -> bool:
    """Match a word or multi-word phrase on word boundaries with optional plural 's'."""
    term = normalize(phrase)
    if not term:
        return False
    haystack = text if normalized else normalize(text)
    if not haystack:
        return False
    plural = "" if term.endswith("s") else "s?"
    return bool(re.search(r"(?<!\w)" + re.escape(term) + plural + r"(?!\w)", haystack))


def extract_code_url(*texts: str | None) -> str | None:
    """Extract the first repository URL from paper metadata without network calls."""
    for text in texts:
        if not text:
            continue
        match = CODE_URL_PATTERN.search(text)
        if not match:
            continue
        url = match.group(0).rstrip(".,;:!?)")
        if url.count("/") >= 4:
            return url
    return None
