import ast
from contextlib import ExitStack
from functools import cached_property
import re
import tarfile
from tempfile import TemporaryDirectory
from typing import Optional
from urllib.error import HTTPError, URLError

import arxiv

from llm import build_tldr_messages, fallback_tldr, get_llm
from providers.common import truncate_prompt
from text_matching import extract_code_url

try:
    from loguru import logger
except ImportError:
    import logging

    logger = logging.getLogger(__name__)


def join_tex_contents(tex_map: dict[str, Optional[str]]) -> str:
    """Return the main TeX source or concatenate all valid string TeX entries."""
    content = tex_map.get("all")
    if isinstance(content, str):
        return content
    return "\n".join(value for value in tex_map.values() if isinstance(value, str))


def parse_affiliations_response(raw_response: str) -> Optional[list[str]]:
    """Safely parse a Python list literal of affiliations from LLM output."""
    match = re.search(r"\[.*?\]", raw_response or "", flags=re.DOTALL)
    if not match:
        return None
    try:
        parsed = ast.literal_eval(match.group(0))
    except (SyntaxError, ValueError):
        return None
    if not isinstance(parsed, list):
        return None

    cleaned = []
    for item in parsed:
        if isinstance(item, (str, int, float)):
            text = str(item).strip()
            if text:
                cleaned.append(text)
    return list(dict.fromkeys(cleaned))


class ArxivPaper:
    def __init__(self, paper: arxiv.Result):
        self._paper = paper
        self.score = 0.0
        self.semantic_score = 0.0
        self.combined_score = 0.0
        self.keyword_bonus = 0.0
        self.keyword_score = 0.0
        self.keyword_hits = []
        self.source = "arXiv"
        self.venue = "arXiv"
        self.link_label = "PDF"
        self.llm_score = None
        self.llm_reason = ""
        self.llm_keep = None

    @property
    def title(self) -> str:
        return self._paper.title

    @property
    def summary(self) -> str:
        return self._paper.summary

    @property
    def publication_date(self) -> str:
        return self._paper.published.isoformat()

    @property
    def arxiv_categories(self) -> tuple[str, ...]:
        return tuple(self._paper.categories)

    @property
    def authors(self) -> list:
        return self._paper.authors

    @cached_property
    def arxiv_id(self) -> str:
        return re.sub(r"v\d+$", "", self._paper.get_short_id())

    @property
    def pdf_url(self) -> str:
        return self._paper.pdf_url

    @cached_property
    def code_url(self) -> Optional[str]:
        comment = getattr(self._paper, "comment", None)
        return extract_code_url(comment, self.summary)

    @cached_property
    def tex(self) -> Optional[dict[str, Optional[str]]]:
        with ExitStack() as stack:
            tmpdirname = stack.enter_context(TemporaryDirectory())
            try:
                file = self._paper.download_source(dirpath=tmpdirname)
            except (HTTPError, URLError, TimeoutError, OSError) as exc:
                logger.warning(
                    f"Failed to download source for {self.arxiv_id}; "
                    f"continuing without TeX metadata: {exc}"
                )
                return None
            try:
                tar = stack.enter_context(tarfile.open(file))
            except tarfile.ReadError:
                logger.debug(f"Failed to find main tex file of {self.arxiv_id}: Not a tar file.")
                return None

            tex_files = [f for f in tar.getnames() if f.endswith(".tex")]
            if len(tex_files) == 0:
                logger.debug(f"Failed to find main tex file of {self.arxiv_id}: No tex file.")
                return None

            bbl_file = [f for f in tar.getnames() if f.endswith(".bbl")]
            match len(bbl_file):
                case 0:
                    if len(tex_files) > 1:
                        logger.debug(
                            f"Cannot find main tex file of {self.arxiv_id} from bbl: "
                            "There are multiple tex files while no bbl file."
                        )
                        main_tex = None
                    else:
                        main_tex = tex_files[0]
                case 1:
                    main_name = bbl_file[0].replace(".bbl", "")
                    main_tex = f"{main_name}.tex"
                    if main_tex not in tex_files:
                        logger.debug(
                            f"Cannot find main tex file of {self.arxiv_id} from bbl: "
                            "The bbl file does not match any tex file."
                        )
                        main_tex = None
                case _:
                    logger.debug(
                        f"Cannot find main tex file of {self.arxiv_id} from bbl: "
                        "There are multiple bbl files."
                    )
                    main_tex = None
            if main_tex is None:
                logger.debug(
                    f"Trying to choose tex file containing the document block as main tex file of {self.arxiv_id}"
                )

            file_contents: dict[str, Optional[str]] = {}
            for t in tex_files:
                extracted = tar.extractfile(t)
                if extracted is None:
                    continue
                content = extracted.read().decode("utf-8", errors="ignore")
                content = re.sub(r"%.*\n", "\n", content)
                content = re.sub(r"\\begin{comment}.*?\\end{comment}", "", content, flags=re.DOTALL)
                content = re.sub(r"\\iffalse.*?\\fi", "", content, flags=re.DOTALL)
                content = re.sub(r"\n+", "\n", content)
                content = re.sub(r"\\\\", "", content)
                content = re.sub(r"[ \t\r\f]{3,}", " ", content)
                if main_tex is None and re.search(r"\\begin\{document\}", content):
                    main_tex = t
                    logger.debug(f"Choose {t} as main tex file of {self.arxiv_id}")
                file_contents[t] = content

            if main_tex is not None and isinstance(file_contents.get(main_tex), str):
                main_source = file_contents[main_tex] or ""
                include_files = re.findall(r"\\input\{(.+?)\}", main_source) + re.findall(
                    r"\\include\{(.+?)\}", main_source
                )
                for inc in include_files:
                    file_name = inc if inc.endswith(".tex") else inc + ".tex"
                    included_content = file_contents.get(file_name)
                    replacement = included_content if isinstance(included_content, str) else ""
                    main_source = main_source.replace(f"\\input{{{inc}}}", replacement)
                    main_source = main_source.replace(f"\\include{{{inc}}}", replacement)
                file_contents["all"] = main_source
            else:
                logger.debug(
                    f"Failed to find main tex file of {self.arxiv_id}: "
                    "No tex file containing the document block."
                )
                file_contents["all"] = None
        return file_contents

    @cached_property
    def tldr(self) -> str:
        introduction = ""
        conclusion = ""
        if self.tex is not None:
            content = join_tex_contents(self.tex)
            content = re.sub(r"~?\\cite.?\{.*?\}", "", content)
            content = re.sub(r"\\begin\{figure\}.*?\\end\{figure\}", "", content, flags=re.DOTALL)
            content = re.sub(r"\\begin\{table\}.*?\\end\{table\}", "", content, flags=re.DOTALL)
            match = re.search(
                r"\\section\{Introduction\}.*?(\\section|\\end\{document\}|\\bibliography|\\appendix|$)",
                content,
                flags=re.DOTALL,
            )
            if match:
                introduction = match.group(0)
            match = re.search(
                r"\\section\{Conclusion\}.*?(\\section|\\end\{document\}|\\bibliography|\\appendix|$)",
                content,
                flags=re.DOTALL,
            )
            if match:
                conclusion = match.group(0)

        llm = get_llm()
        messages = build_tldr_messages(llm.lang, self.title, self.summary, introduction, conclusion)
        messages[-1]["content"] = truncate_prompt(messages[-1]["content"], max_tokens=4000)

        try:
            generated = llm.generate(messages=messages)
            if generated:
                return generated
        except Exception as exc:
            logger.warning(
                f"TLDR generation failed for {self.arxiv_id}; falling back to abstract excerpt: {exc}"
            )
        return fallback_tldr(self.title, self.summary)

    @cached_property
    def affiliations(self) -> Optional[list[str]]:
        if self.tex is None:
            return None
        content = join_tex_contents(self.tex)
        possible_regions = [r"\\author.*?\\maketitle", r"\\begin\{document\}.*?\\begin\{abstract\}"]
        matches = [re.search(pattern, content, flags=re.DOTALL) for pattern in possible_regions]
        match = next((m for m in matches if m), None)
        if not match:
            logger.debug(f"Failed to extract affiliations of {self.arxiv_id}: No author information found.")
            return None

        prompt = (
            "Given the author information of a paper in latex format, extract the affiliations "
            "of the authors in a python list format, which is sorted by the author order. "
            "If there is no affiliation found, return an empty list '[]'. "
            f"Following is the author information:\n{match.group(0)}"
        )
        prompt = truncate_prompt(prompt, max_tokens=4000)
        llm = get_llm()
        try:
            raw_affiliations = llm.generate(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are an assistant who perfectly extracts affiliations of authors from the author "
                            "information of a paper. You should return a python list of affiliations sorted by the "
                            "author order, like ['Tsinghua University', 'Peking University']. If an affiliation "
                            "consists of multi-level affiliations, like 'Department of Computer Science, Tsinghua "
                            "University', return the top-level affiliation 'Tsinghua University' only. Do not "
                            "contain duplicated affiliations. If there is no affiliation found, return []. "
                            "Return only the final Python list and no intermediate text."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ]
            )
        except Exception as exc:
            logger.warning(f"Failed to extract affiliations for {self.arxiv_id}: {exc}")
            return None

        parsed = parse_affiliations_response(raw_affiliations)
        if parsed is None:
            logger.debug(f"Failed to safely parse affiliations of {self.arxiv_id}.")
            return None
        return parsed
