import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import mkstemp

import arxiv
from dotenv import load_dotenv
import feedparser
from gitignore_parser import parse_gitignore
from loguru import logger
from pyzotero import zotero
from tqdm import tqdm

from classic_ranker import rank_classic_papers
from construct_email import render_email, send_email
from daily_delivery import DEFAULT_TIMEZONE, record_delivery, should_skip_scheduled
from dedupe import dedupe_papers
from eligibility import collect_arxiv_backfill, filter_candidates
from keyword_ranker import combine_relevance_score
from llm import DEFAULT_LLM_TIMEOUT, set_global_llm
from llm_reranker import (
    DEFAULT_MAX_CANDIDATES,
    DEFAULT_MIN_SCORE,
    rerank_and_filter_with_llm,
)
from network_retry import retry_transient
from paper import ArxivPaper
from providers.arxiv_recent import fetch_recent_arxiv_papers, parse_arxiv_categories
from providers.semantic_scholar import (
    fetch_classic_semantic_scholar_papers,
    fetch_semantic_scholar_papers,
)
from recommender import ZoteroRanker
from sent_history import load_sent_history, record_sent_papers
from source_quota import select_source_quotas, semantic_shortfall

load_dotenv(override=True)
os.environ["TOKENIZERS_PARALLELISM"] = "false"


def str_to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in ("true", "1", "yes", "y", "on"):
        return True
    if normalized in ("false", "0", "no", "n", "off", ""):
        return False
    raise argparse.ArgumentTypeError(f"Boolean value expected, got: {value!r}")


def write_json(path: str | Path, payload) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_zotero_corpus(user_id: str, api_key: str) -> list[dict]:
    return retry_transient(
        lambda: _get_zotero_corpus(user_id, api_key),
        lambda status, attempt, attempts, delay: logger.warning(
            "Zotero returned HTTP {} (attempt {}/{}); retrying in {}s.",
            status,
            attempt,
            attempts,
            delay,
        ),
    )


def _get_zotero_corpus(user_id: str, api_key: str) -> list[dict]:
    zot = zotero.Zotero(user_id, "user", api_key)
    collections = zot.everything(zot.collections())
    collections = {c["key"]: c for c in collections}
    corpus = zot.everything(zot.items(itemType="conferencePaper || journalArticle || preprint"))
    corpus = [c for c in corpus if (c.get("data") or {}).get("abstractNote", "") != ""]

    def get_collection_path(col_key: str) -> str:
        parent = collections[col_key]["data"]["parentCollection"]
        if parent:
            return get_collection_path(parent) + "/" + collections[col_key]["data"]["name"]
        return collections[col_key]["data"]["name"]

    for item in corpus:
        item["paths"] = [
            get_collection_path(col)
            for col in item["data"]["collections"]
            if col in collections
        ]
    return corpus


def filter_corpus(corpus: list[dict], pattern: str) -> list[dict]:
    fd, filename = mkstemp()
    os.close(fd)
    try:
        with open(filename, "w", encoding="utf-8") as file:
            file.write(pattern)
        matcher = parse_gitignore(filename, base_dir="./")
        new_corpus = []
        for item in corpus:
            match_results = [matcher(path) for path in item["paths"]]
            if not any(match_results):
                new_corpus.append(item)
        return new_corpus
    finally:
        if os.path.exists(filename):
            os.remove(filename)


def build_arxiv_debug_search_query(query: str) -> str:
    """Convert an RSS category list into an arxiv package search query."""
    categories = parse_arxiv_categories(query)
    if not categories:
        raise ValueError("ARXIV_QUERY must contain at least one arXiv category when arXiv is enabled.")
    return " OR ".join(f"cat:{category}" for category in categories)


def get_arxiv_paper(query: str, debug: bool = False) -> list[ArxivPaper]:
    categories = parse_arxiv_categories(query)
    if not categories:
        raise ValueError("ARXIV_QUERY must be set when arXiv is enabled.")
    rss_query = "+".join(categories)

    client = arxiv.Client(num_retries=10, delay_seconds=10)
    feed = feedparser.parse(f"https://rss.arxiv.org/atom/{rss_query}")
    feed_title = getattr(feed.feed, "title", "")
    if "Feed error for query" in feed_title:
        raise ValueError(f"Invalid ARXIV_QUERY: {rss_query}.")

    if not debug:
        papers = []
        all_paper_ids = [
            entry.id.removeprefix("oai:arXiv.org:")
            for entry in feed.entries
            if getattr(entry, "arxiv_announce_type", "") == "new"
        ]
        bar = tqdm(total=len(all_paper_ids), desc="Retrieving arXiv papers")
        for index in range(0, len(all_paper_ids), 50):
            search = arxiv.Search(id_list=all_paper_ids[index : index + 50])
            batch = [ArxivPaper(item) for item in client.results(search)]
            bar.update(len(batch))
            papers.extend(batch)
        bar.close()
    else:
        logger.debug("Retrieve 5 recent arXiv papers for the configured categories regardless of date.")
        search = arxiv.Search(
            query=build_arxiv_debug_search_query(rss_query),
            sort_by=arxiv.SortCriterion.SubmittedDate,
        )
        papers = []
        for item in client.results(search):
            papers.append(ArxivPaper(item))
            if len(papers) == 5:
                break

    return papers


def missing_required_secrets(args) -> list[str]:
    missing = []
    if not args.zotero_id:
        missing.append("ZOTERO_ID")
    if not args.zotero_key:
        missing.append("ZOTERO_KEY")
    if not args.dry_run:
        for attr, name in (
            ("smtp_server", "SMTP_SERVER"),
            ("smtp_port", "SMTP_PORT"),
            ("sender", "SENDER"),
            ("receiver", "RECEIVER"),
            ("sender_password", "SENDER_PASSWORD"),
        ):
            if not getattr(args, attr, None):
                missing.append(name)
    if args.use_llm_api and not args.openai_api_key:
        missing.append("OPENAI_API_KEY")
    return missing


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Multi-source academic literature digest")

    def add_argument(*args, env_aliases=(), **kwargs):
        def get_env(keys: list[str], default=None):
            for key in keys:
                val = os.environ.get(key)
                if val is not None and val != "":
                    return val
            return default

        arg_type = kwargs.get("type")
        if arg_type is bool:
            kwargs["type"] = str_to_bool

        parser.add_argument(*args, **kwargs)
        arg_full_name = kwargs.get("dest", args[-1].lstrip("-"))
        env_keys = [arg_full_name.upper(), *env_aliases]
        env_value = get_env(env_keys)
        if env_value is not None:
            converter = kwargs.get("type")
            parsed_value = converter(env_value) if converter else env_value
            parser.set_defaults(**{arg_full_name: parsed_value})

    add_argument("--zotero_id", type=str, help="Zotero user ID")
    add_argument("--zotero_key", type=str, help="Zotero API key")
    add_argument(
        "--zotero_ignore",
        type=str,
        default="",
        help="Zotero collections to ignore, using gitignore-style patterns.",
    )
    add_argument("--send_empty", type=bool, default=False, help="Send an email even when no papers match")
    add_argument("--dry_run", type=bool, default=False, help="Select papers without sending email or updating history")
    add_argument("--timezone", type=str, default=DEFAULT_TIMEZONE, help="IANA timezone for dates and daily dedupe")
    add_argument("--delivery_ledger_path", type=str, default="data/daily_delivery.json")
    add_argument("--max_paper_num", type=int, default=10, help="Maximum total papers per email")
    add_argument("--arxiv_quota", type=int, default=5)
    add_argument("--semantic_scholar_quota", type=int, default=5)
    add_argument("--similarity_top_k", type=int, default=10, help="Top-K Zotero neighbors for semantic scoring (0 = all)")

    add_argument("--enable_arxiv", type=bool, default=True)
    add_argument("--arxiv_query", type=str, default="", help="arXiv categories separated by '+' (e.g. cs.AI+cs.LG)")
    add_argument("--enable_arxiv_backfill", type=bool, default=True)
    add_argument("--arxiv_backfill_max_days", type=int, default=14)
    add_argument(
        "--arxiv_backfill_results_per_category",
        type=int,
        default=200,
        env_aliases=("ARXIV_BACKFILL_RESULTS_PER_TOPIC",),
    )

    add_argument("--smtp_server", type=str, help="SMTP server")
    add_argument("--smtp_port", type=int, help="SMTP port")
    add_argument("--sender", type=str, help="Sender email address")
    add_argument("--receiver", type=str, help="Receiver email address")
    add_argument("--sender_password", type=str, help="Sender email password or app password")

    add_argument("--keyword_filter_mode", type=str, default="boost")
    add_argument("--keywords_boost", type=str, default="")
    add_argument("--keywords_require", type=str, default="")
    add_argument("--keywords_exclude", type=str, default="")
    add_argument("--keyword_boost_weight", type=float, default=1.0)

    add_argument("--enable_semantic_scholar", type=bool, default=True)
    add_argument("--semantic_scholar_api_key", type=str, default=None)
    add_argument("--semantic_scholar_queries", type=str, default="")
    add_argument("--semantic_scholar_days", type=int, default=14)
    add_argument("--semantic_scholar_max_results_per_query", type=int, default=20)

    add_argument("--enable_classic_fallback", type=bool, default=True)
    add_argument("--classic_fallback_num", type=int, default=5)
    add_argument("--classic_fallback_candidates_per_query", type=int, default=200)
    add_argument("--classic_fallback_max_candidates_per_query", type=int, default=500)
    add_argument("--classic_fallback_min_citations", type=int, default=5)
    add_argument("--classic_fallback_relevance_threshold", type=float, default=0.65)
    add_argument("--classic_fallback_no_keyword_relevance_threshold", type=float, default=0.78)
    add_argument("--classic_fallback_impact_top_fraction", type=float, default=0.25)
    add_argument("--classic_sent_history_path", type=str, default="data/classic_sent_history.json")

    add_argument("--sent_history_path", type=str, default="data/sent_history.json")
    add_argument("--sent_history_days", type=int, default=90)

    add_argument("--use_llm_api", type=bool, default=False, help="Use an OpenAI-compatible API for screening and TLDR")
    add_argument("--openai_api_key", type=str, default=None, help="OpenAI-compatible API key")
    add_argument("--openai_api_base", type=str, default="https://api.openai.com/v1", help="OpenAI-compatible base URL")
    add_argument("--model_name", type=str, default="gpt-4o-mini", help="LLM model name for API mode")
    add_argument("--language", type=str, default="English", help="Language of generated TLDR and AI notes")
    add_argument("--llm_timeout", type=float, default=DEFAULT_LLM_TIMEOUT, help="LLM API request timeout in seconds")
    add_argument(
        "--enable_llm_rerank",
        type=bool,
        default=False,
        help="Optional batch LLM relevance screening when USE_LLM_API=true",
    )
    add_argument(
        "--llm_rerank_candidates",
        type=int,
        default=DEFAULT_MAX_CANDIDATES,
        help="Maximum top candidates evaluated by batch LLM screening",
    )
    add_argument(
        "--llm_rerank_min_score",
        type=float,
        default=DEFAULT_MIN_SCORE,
        help="Minimum 0..100 LLM relevance score required to keep a paper",
    )
    add_argument(
        "--llm_research_profile",
        type=str,
        default="",
        help="Optional short description of your research focus for LLM screening",
    )
    parser.add_argument("--debug", action="store_true", help="Debug mode")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.debug:
        logger.remove()
        logger.add(sys.stdout, level="DEBUG")
        logger.debug("Debug mode is on.")
    else:
        logger.remove()
        logger.add(sys.stdout, level="INFO")

    delivery_event = os.environ.get("GITHUB_EVENT_NAME", "local")
    missing = missing_required_secrets(args)
    if missing:
        joined = ", ".join(missing)
        if delivery_event == "schedule":
            logger.info(
                "Scheduled run skipped: required Secrets are not configured ({}). "
                "Add them in Settings -> Secrets and variables -> Actions to enable delivery.",
                joined,
            )
            sys.exit(0)
        parser.error(f"Missing required configuration: {joined}")

    if args.arxiv_quota < 0 or args.semantic_scholar_quota < 0:
        parser.error("ARXIV_QUOTA and SEMANTIC_SCHOLAR_QUOTA must be zero or greater.")
    if args.arxiv_backfill_max_days not in (7, 14) or args.arxiv_backfill_results_per_category <= 0:
        parser.error(
            "ARXIV_BACKFILL_MAX_DAYS must be 7 or 14 and "
            "ARXIV_BACKFILL_RESULTS_PER_CATEGORY must be positive."
        )
    if 0 < args.classic_fallback_num < args.semantic_scholar_quota:
        parser.error(
            "CLASSIC_FALLBACK_NUM must be 0 (disable fallback) or at least SEMANTIC_SCHOLAR_QUOTA."
        )
    requested_total = args.arxiv_quota + args.semantic_scholar_quota
    if args.max_paper_num != -1 and args.max_paper_num < requested_total:
        parser.error(
            f"MAX_PAPER_NUM must be at least ARXIV_QUOTA + SEMANTIC_SCHOLAR_QUOTA ({requested_total})."
        )

    has_arxiv = args.enable_arxiv and bool(parse_arxiv_categories(args.arxiv_query))
    has_semantic = args.enable_semantic_scholar and bool((args.semantic_scholar_queries or "").strip())
    if not has_arxiv and not has_semantic:
        if delivery_event == "schedule":
            logger.info(
                "Scheduled run skipped: neither ARXIV_QUERY nor SEMANTIC_SCHOLAR_QUERIES is configured."
            )
            sys.exit(0)
        parser.error("Configure ARXIV_QUERY (with ENABLE_ARXIV=true) and/or SEMANTIC_SCHOLAR_QUERIES.")

    if should_skip_scheduled(
        delivery_event,
        args.dry_run,
        args.delivery_ledger_path,
        args.sent_history_path,
        timezone_name=args.timezone,
    ):
        logger.info("Scheduled run skipped: email already delivered today ({}).", args.timezone)
        sys.exit(0)

    logger.info("Retrieving Zotero corpus...")
    corpus = get_zotero_corpus(args.zotero_id, args.zotero_key)
    logger.info("Retrieved {} papers with abstracts from Zotero.", len(corpus))

    if args.zotero_ignore:
        logger.info("Ignoring Zotero papers matching:\n{}", args.zotero_ignore)
        corpus = filter_corpus(corpus, args.zotero_ignore)
        logger.info("Remaining {} Zotero papers after ignore rules.", len(corpus))

    if not corpus:
        logger.warning("Zotero corpus has 0 papers with abstracts; semantic relevance scores will be 0.")

    ranker = ZoteroRanker(corpus, top_k=args.similarity_top_k)

    api_llm = None
    if args.use_llm_api:
        logger.info("Initializing OpenAI-compatible LLM API client ({}).", args.model_name)
        api_llm = set_global_llm(
            api_key=args.openai_api_key,
            base_url=args.openai_api_base,
            model=args.model_name,
            lang=args.language,
            timeout=args.llm_timeout,
        )

    papers = []
    if has_arxiv:
        logger.info("Retrieving arXiv papers for categories: {}", args.arxiv_query)
        try:
            papers = get_arxiv_paper(args.arxiv_query, args.debug)
        except Exception as exc:
            logger.warning("arXiv retrieval failed; continuing with other sources: {}", exc)
        logger.info("Retrieved {} papers from arXiv.", len(papers))
    elif args.enable_arxiv:
        logger.info("ARXIV_QUERY is empty; skipping arXiv source.")
    else:
        logger.info("arXiv source disabled by ENABLE_ARXIV.")

    if has_semantic:
        logger.info("Retrieving Semantic Scholar papers...")
        try:
            semantic_papers = fetch_semantic_scholar_papers(
                queries_raw=args.semantic_scholar_queries,
                api_key=args.semantic_scholar_api_key,
                days=args.semantic_scholar_days,
                max_results_per_query=args.semantic_scholar_max_results_per_query,
            )
        except Exception as exc:
            logger.warning("Semantic Scholar retrieval failed; continuing with other sources: {}", exc)
            semantic_papers = []
        logger.info("Retrieved {} papers from Semantic Scholar.", len(semantic_papers))
        papers.extend(semantic_papers)
    elif args.enable_semantic_scholar:
        logger.info("SEMANTIC_SCHOLAR_QUERIES is empty; skipping Semantic Scholar source.")
    else:
        logger.info("Semantic Scholar source disabled by ENABLE_SEMANTIC_SCHOLAR.")

    sent_history = load_sent_history(args.sent_history_path, args.sent_history_days)
    filter_options = dict(
        boost_raw=args.keywords_boost,
        require_raw=args.keywords_require,
        exclude_raw=args.keywords_exclude,
        mode=args.keyword_filter_mode,
    )
    diagnostic = {"batches": [], "backfill_errors": []}

    def save_audit(name: str, audit: dict) -> None:
        diagnostic["batches"].append({"name": name, **audit})
        for stage, counts in audit["counts"].items():
            logger.info("Candidate funnel [{}]: {} {}", name, stage, counts)
        write_json("logs/eligibility_report.json", diagnostic)

    def backfill_error(context, exc) -> None:
        logger.warning("arXiv backfill [{}]: {}", context, exc)
        diagnostic["backfill_errors"].append({"context": str(context), "error": str(exc)})
        write_json("logs/eligibility_report.json", diagnostic)

    papers, audit = filter_candidates(papers, sent_history, **filter_options)
    save_audit("daily", audit)
    logger.info("Remaining {} new papers after eligibility filtering.", len(papers))

    if has_arxiv and args.enable_arxiv_backfill:
        eligible_arxiv = sum(getattr(p, "source", "") == "arXiv" for p in papers)
        logger.info(
            "Eligible daily arXiv {}/{}; backfill searches only unfilled slots.",
            eligible_arxiv,
            args.arxiv_quota,
        )

        def fetch_backfill(**window):
            logger.info("Searching arXiv backfill: {}..{} days ago.", window["skip_days"], window["days"])
            return fetch_recent_arxiv_papers(
                categories_raw=args.arxiv_query,
                **window,
                max_results_per_category=args.arxiv_backfill_results_per_category,
                on_error=backfill_error,
            )

        papers = collect_arxiv_backfill(
            papers,
            sent_history,
            args.arxiv_quota,
            fetch_backfill,
            filter_options=filter_options,
            max_days=args.arxiv_backfill_max_days,
            on_audit=lambda days, batch_audit: save_audit(f"arxiv-{days}-days", batch_audit),
            on_error=backfill_error,
        )

    if papers:
        logger.info("Reranking {} new papers with Zotero Top-{} similarity...", len(papers), args.similarity_top_k)
        papers = ranker.rank(papers)
        for paper in papers:
            combined, bonus = combine_relevance_score(
                getattr(paper, "semantic_score", 0.0),
                getattr(paper, "keyword_score", 0.0),
                keyword_boost_weight=args.keyword_boost_weight,
            )
            paper.combined_score = combined
            paper.keyword_bonus = bonus
            paper.score = combined / 10.0

        papers = sorted(papers, key=lambda paper: paper.combined_score, reverse=True)

    if api_llm is not None and args.enable_llm_rerank and papers:
        logger.info(
            "Running optional LLM batch screening on up to {} new candidates (min_score={:.0f})...",
            args.llm_rerank_candidates,
            args.llm_rerank_min_score,
        )
        papers, llm_new_audit = rerank_and_filter_with_llm(
            papers,
            api_llm,
            corpus=corpus,
            research_profile=args.llm_research_profile,
            keywords_boost=args.keywords_boost,
            keywords_exclude=args.keywords_exclude,
            language=args.language,
            max_candidates=args.llm_rerank_candidates,
            min_score=args.llm_rerank_min_score,
            arxiv_quota=args.arxiv_quota,
            semantic_scholar_quota=args.semantic_scholar_quota,
            is_classic=False,
        )
        diagnostic["llm_rerank_new"] = llm_new_audit
        write_json("logs/eligibility_report.json", diagnostic)
        logger.info(
            "LLM screening (new): evaluated={}, kept={}, rejected={}, errors={}.",
            llm_new_audit["evaluated"],
            llm_new_audit["kept"],
            llm_new_audit["rejected"],
            len(llm_new_audit["errors"]),
        )

    classic_papers = []
    classic_history = {}
    semantic_after_filters = sum(getattr(paper, "source", "") == "Semantic Scholar" for paper in papers)
    logger.info("Remaining {} new Semantic Scholar papers after eligibility filters.", semantic_after_filters)
    semantic_fallback_needed = semantic_shortfall(semantic_after_filters, args.semantic_scholar_quota)

    if (
        has_semantic
        and args.enable_classic_fallback
        and args.classic_fallback_num > 0
        and semantic_fallback_needed > 0
    ):
        logger.info(
            "{} Semantic Scholar slot(s) unfilled; retrieving classic fallback candidates.",
            semantic_fallback_needed,
        )
        classic_history = load_sent_history(args.classic_sent_history_path, None)
        budgets = [args.classic_fallback_candidates_per_query]
        if args.classic_fallback_max_candidates_per_query > budgets[0]:
            budgets.append(args.classic_fallback_max_candidates_per_query)

        all_classic_candidates = []
        classic_llm_audits = []
        for candidate_budget in budgets:
            skip = 0 if candidate_budget == budgets[0] else budgets[0]
            logger.info("Classic candidate search: ranks {}..{} per query.", skip + 1, candidate_budget)
            try:
                classic_candidates = fetch_classic_semantic_scholar_papers(
                    queries_raw=args.semantic_scholar_queries,
                    api_key=args.semantic_scholar_api_key,
                    recent_days=args.semantic_scholar_days,
                    max_results_per_query=candidate_budget - skip,
                    min_citations=args.classic_fallback_min_citations,
                    skip_results_per_query=skip,
                )
            except Exception as exc:
                logger.warning("Semantic Scholar classic fallback failed; continuing without it: {}", exc)
                classic_candidates = []

            classic_candidates, batch_audit = filter_candidates(
                classic_candidates,
                {**sent_history, **classic_history},
                seen=papers + all_classic_candidates,
                history_label="Already sent (recent or permanent classic history)",
                **filter_options,
            )
            save_audit(f"semantic-classic-{candidate_budget}", batch_audit)
            all_classic_candidates = dedupe_papers(all_classic_candidates + classic_candidates)

            if all_classic_candidates:
                ranked_pool = ranker.rank(all_classic_candidates)
                if args.dry_run:
                    for paper in ranked_pool[:15]:
                        logger.info(
                            "Dry-run classic candidate: semantic={:.0f}/100, citations={}, title={}",
                            paper.semantic_score,
                            paper.citation_count,
                            paper.title,
                        )
                classic_papers = rank_classic_papers(
                    ranked_pool,
                    relevance_threshold=args.classic_fallback_relevance_threshold,
                    impact_top_fraction=args.classic_fallback_impact_top_fraction,
                    no_keyword_relevance_threshold=args.classic_fallback_no_keyword_relevance_threshold,
                    minimum_candidates=len(ranked_pool),
                    queries_raw=args.semantic_scholar_queries,
                )
                if api_llm is not None and args.enable_llm_rerank and classic_papers:
                    already_kept = [p for p in classic_papers if getattr(p, "llm_keep", None) is True]
                    unscreened = [p for p in classic_papers if getattr(p, "llm_keep", None) is None]
                    if unscreened:
                        screened, classic_audit = rerank_and_filter_with_llm(
                            unscreened,
                            api_llm,
                            corpus=corpus,
                            research_profile=args.llm_research_profile,
                            keywords_boost=args.keywords_boost,
                            keywords_exclude=args.keywords_exclude,
                            language=args.language,
                            max_candidates=max(semantic_fallback_needed * 3, 10),
                            min_score=args.llm_rerank_min_score,
                            is_classic=True,
                        )
                        classic_llm_audits.append({"budget": candidate_budget, **classic_audit})
                        classic_papers = sorted(
                            already_kept + screened,
                            key=lambda p: getattr(p, "classic_score", 0.0),
                            reverse=True,
                        )
                    else:
                        classic_papers = already_kept
            if len(classic_papers) >= semantic_fallback_needed:
                break

        if classic_llm_audits:
            diagnostic["llm_rerank_classic"] = classic_llm_audits
            write_json("logs/eligibility_report.json", diagnostic)

        logger.info(
            "Selected {} classic Semantic Scholar fallback papers for a {}-paper shortfall.",
            len(classic_papers),
            semantic_fallback_needed,
        )

    papers, arxiv_selected, new_semantic_selected, classic_selected = select_source_quotas(
        papers,
        classic_papers,
        arxiv_quota=args.arxiv_quota,
        semantic_scholar_quota=args.semantic_scholar_quota,
    )
    logger.info(
        "Selected {} arXiv, {} new Semantic Scholar, and {} classic Semantic Scholar papers (total {}).",
        arxiv_selected,
        new_semantic_selected,
        classic_selected,
        len(papers),
    )
    if len(papers) < requested_total:
        logger.warning(
            "Quota shortfall: arXiv {}/{}, Semantic Scholar {}/{}.",
            arxiv_selected,
            args.arxiv_quota,
            new_semantic_selected + classic_selected,
            args.semantic_scholar_quota,
        )

    diagnostic["selection"] = [
        {
            "title": paper.title,
            "source": paper.source,
            "id": str(getattr(paper, "arxiv_id", "")),
            "semantic_score": round(float(getattr(paper, "semantic_score", 0.0)), 1),
            "combined_score": round(float(getattr(paper, "combined_score", 0.0)), 1),
            "llm_score": getattr(paper, "llm_score", None),
            "llm_reason": getattr(paper, "llm_reason", ""),
            "backfill_days": getattr(paper, "arxiv_backfill_days", 0),
            "classic": bool(getattr(paper, "is_classic_fallback", False)),
        }
        for paper in papers
    ]
    write_json("logs/eligibility_report.json", diagnostic)

    if args.dry_run:
        report = []
        for paper in papers:
            logger.info(
                "Dry-run selection: source={}, overall={:.0f}/100, semantic={:.0f}/100, llm={}, keywords={}, title={}",
                paper.source,
                getattr(paper, "combined_score", 0.0) or getattr(paper, "classic_score", 0.0),
                getattr(paper, "semantic_score", 0.0),
                getattr(paper, "llm_score", "N/A"),
                ", ".join(getattr(paper, "keyword_hits", [])[:5]) or "None",
                paper.title,
            )
            report.append(
                {
                    "title": paper.title,
                    "source": paper.source,
                    "classic": bool(getattr(paper, "is_classic_fallback", False)),
                    "overall_score": round(
                        float(getattr(paper, "combined_score", 0.0) or getattr(paper, "classic_score", 0.0)), 1
                    ),
                    "semantic_score": round(float(getattr(paper, "semantic_score", 0.0)), 1),
                    "llm_score": getattr(paper, "llm_score", None),
                    "llm_reason": getattr(paper, "llm_reason", ""),
                    "keyword_hits": list(getattr(paper, "keyword_hits", [])),
                    "backfill_days": getattr(paper, "arxiv_backfill_days", 0),
                    "published": getattr(paper, "publication_date", ""),
                    "citations": getattr(paper, "citation_count", 0),
                    "url": paper.pdf_url,
                }
            )
        write_json("logs/dry_run_selection.json", report)
        logger.info("Dry run complete: no email sent and no history updated.")
        sys.exit(0)

    if len(papers) == 0:
        logger.info(
            "No eligible papers found. Check ARXIV_QUERY, SEMANTIC_SCHOLAR_QUERIES, and keyword settings."
        )
        if not args.send_empty:
            sys.exit(0)
    else:
        if api_llm is None:
            logger.info("Using local GGUF LLM (Qwen2.5-3B-Instruct) for TLDR.")
            set_global_llm(lang=args.language)

    html = render_email(papers, timezone_name=args.timezone)
    logger.info("Sending email...")
    send_email(
        args.sender,
        args.receiver,
        args.sender_password,
        args.smtp_server,
        args.smtp_port,
        html,
        timezone_name=args.timezone,
    )
    record_delivery(args.delivery_ledger_path, delivery_event, timezone_name=args.timezone)
    logger.success(
        "Email sent successfully! If you do not see it, check your configuration and spam folder."
    )

    if papers:
        record_sent_papers(
            papers,
            sent_history,
            args.sent_history_path,
            args.sent_history_days,
        )
    delivered_classics = [p for p in papers if getattr(p, "is_classic_fallback", False)]
    if delivered_classics:
        record_sent_papers(
            delivered_classics,
            classic_history,
            args.classic_sent_history_path,
            None,
        )


if __name__ == "__main__":
    main()
