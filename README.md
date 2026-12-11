<p align="center">
  <img width="160" height="160" src="assets/logo.svg" alt="Zotero Daily Digest Logo">
</p>

<h1 align="center">Zotero-arXiv-Daily (Multi-Source Edition)</h1>

<p align="center">
  Zero-cost, domain-agnostic daily academic literature digest powered by <strong>Zotero</strong>, <strong>arXiv</strong>, <strong>Semantic Scholar</strong>, and <strong>GitHub Actions</strong>.
</p>

<p align="center">
  <a href="https://github.com/dahaibuhai/zotero-arxiv-daily/actions/workflows/ci.yml"><img src="https://github.com/dahaibuhai/zotero-arxiv-daily/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/dahaibuhai/zotero-arxiv-daily" alt="License"></a>
  <a href="README_zh.md"><img src="https://img.shields.io/badge/Docs-%E4%B8%AD%E6%96%87%E8%AF%B4%E6%98%8E-blue" alt="中文说明"></a>
</p>

---

**English** | [中文说明 (README_zh.md)](README_zh.md) | [中文详细操作手册](docs/多源文献推送操作手册.md) | [AI 配置提示词](docs/AI配置提示词.md)

## Why This Fork?

Built on top of [TideDra/zotero-arxiv-daily](https://github.com/TideDra/zotero-arxiv-daily) (`v0.3.5`), this multi-source edition works for **any research discipline** — not just CS/AI fields with high daily arXiv volume:

- **Multi-source discovery**: Combines **arXiv** (daily RSS + automatic 7/14-day category backfill when daily volume is low) with **Semantic Scholar** (recent journal/conference papers + optional high-impact classic paper fallback when new papers do not fill the quota).
- **Zero domain hardcoding**: Configure everything via GitHub Repository **Variables** (categories, search queries, boost/require/exclude keywords, quotas, timezone). Need help drafting queries? Paste [docs/AI配置提示词.md](docs/AI配置提示词.md) into any AI assistant.
- **Top-K Zotero semantic ranking**: Uses recency-weighted **Top-K nearest-neighbor similarity** (`SIMILARITY_TOP_K`, default `10`) against your Zotero abstracts so multi-topic libraries do not dilute papers matching one specific research thread, blended with a bounded keyword bonus so keywords cannot drown out semantic relevance.
- **Deduplication & delivery ledger**: Deduplicates across sources by DOI, versionless arXiv ID, and normalized title; retains 90-day delivery history (`data/sent_history.json`), permanent classic history (`data/classic_sent_history.json`), and same-day local timezone deduplication (`data/daily_delivery.json`).
- **Auditable & zero-side-effect testing**: Every run uploads `logs/eligibility_report.json` showing the exact candidate funnel (`fetched → deduplicated → history → keywords → eligible`). Supports `dry_run=true` on the production workflow and an isolated `Test workflow` that never writes back to your repository.
- **Free local LLM or OpenAI-compatible API (+ optional batch AI screening)**: Runs `Qwen2.5-3B-Instruct-GGUF` locally on GitHub Actions CPU (with `actions/cache` for HuggingFace models & `uv`), or switches to any OpenAI-compatible API when `USE_LLM_API=true` — with optional batch relevance screening & reranking (`ENABLE_LLM_RERANK=true`, off by default) and automatic graceful fallback on API errors.

## Pipeline Overview

```mermaid
flowchart LR
    A[arXiv RSS + 7/14d Backfill] --> C[Cross-Source Dedupe]
    B[Semantic Scholar Recent] --> C
    C --> D[90-Day Sent History Gate]
    D --> E[Keyword Exclude / Require / Boost]
    Z[Zotero Library] --> R[Top-K Time-Weighted Semantic Ranker]
    E --> R
    B2[Semantic Scholar Classics<br/>when S2 quota short] --> D2[Recent + Permanent Classic Gate]
    D2 --> R2[55% Impact + 35% Relevance + 10% Keywords]
    R --> Q[Independent Source Quotas<br/>Default 5 arXiv + 5 S2]
    R2 --> Q
    Q --> M[LLM TL;DR + Overview HTML Email]
    M --> P[Persist History via rebase + retry]
```

## Quick Start (5 Minutes, Zero Cost)

### 1. Fork this repository

Click **Fork** to copy this repository to your own GitHub account.

> [!IMPORTANT]
> Do **not** set `REPOSITORY` or `REF` unless you intentionally want Actions to check out a different repository or branch. Keep them unset so your fork runs its own code and persists its own history.

### 2. Configure GitHub Secrets

Go to **Settings → Secrets and variables → Actions → Secrets** and add:

| Secret | Required | Description |
| --- | --- | --- |
| `ZOTERO_ID` | Yes | Your Zotero numeric user ID ([find it here](https://www.zotero.org/settings/keys)) |
| `ZOTERO_KEY` | Yes | Zotero API key with library read access |
| `SMTP_SERVER` | Yes | SMTP host (e.g., `smtp.gmail.com`, `smtp.qq.com`) |
| `SMTP_PORT` | Yes | SMTP port (typically `587` for STARTTLS or `465` for SSL) |
| `SENDER` | Yes | Sender email address |
| `SENDER_PASSWORD` | Yes | Email app password / authorization code |
| `RECEIVER` | Yes | Recipient email address |
| `SEMANTIC_SCHOLAR_API_KEY` | Optional | Increases Semantic Scholar rate limits; anonymous access works if omitted |
| `USE_LLM_API` | Optional | Set to `true` (in Secrets or Variables) to use an OpenAI-compatible API instead of the local Qwen2.5-3B model |
| `OPENAI_API_KEY` | Optional | Required only when `USE_LLM_API=true` (keep in Secrets) |
| `OPENAI_API_BASE` | Optional | Custom OpenAI-compatible endpoint in Secrets or Variables (default `https://api.openai.com/v1`) |
| `MODEL_NAME` | Optional | Model name for API mode in Secrets or Variables (default `gpt-4o-mini`) |

### 3. Configure Your Research Profile (Variables)

Go to **Settings → Secrets and variables → Actions → Variables**. At minimum, configure `ARXIV_QUERY` and/or `SEMANTIC_SCHOLAR_QUERIES`:

| Variable | Default | Description |
| --- | --- | --- |
| `ENABLE_ARXIV` | `true` | Set to `false` if your field has no relevant arXiv category |
| `ARXIV_QUERY` | *(empty)* | arXiv categories joined by `+`, e.g., `cs.AI+cs.LG` or `cond-mat.mtrl-sci` |
| `ENABLE_ARXIV_BACKFILL` | `true` | Backfill recent 7-day, then 7–14-day papers if today's RSS is below `ARXIV_QUOTA` |
| `ARXIV_BACKFILL_MAX_DAYS` | `14` | Allowed values: `7` or `14` |
| `ARXIV_BACKFILL_RESULTS_PER_CATEGORY` | `200` | Max scanned candidates per category per backfill window |
| `ENABLE_SEMANTIC_SCHOLAR` | `true` | Enable Semantic Scholar multi-query retrieval |
| `SEMANTIC_SCHOLAR_QUERIES` | *(empty)* | Multi-line search queries (one per line), e.g., `"graph neural network" "catalyst"` |
| `SEMANTIC_SCHOLAR_DAYS` | `14` | Lookback window in days for new Semantic Scholar papers |
| `SEMANTIC_SCHOLAR_MAX_RESULTS_PER_QUERY` | `20` | Max recent results fetched per query |
| `ENABLE_CLASSIC_FALLBACK` | `true` | Fill unfilled Semantic Scholar slots with high-impact historical papers |
| `CLASSIC_FALLBACK_MIN_CITATIONS` | `5` | Minimum citation count for classic candidates |
| `CLASSIC_FALLBACK_RELEVANCE_THRESHOLD` | `0.65` | Minimum Zotero semantic relevance (0–1) for classic papers |
| `CLASSIC_FALLBACK_NO_KEYWORD_RELEVANCE_THRESHOLD` | `0.78` | Stricter relevance gate when a classic paper has no keyword hit or abstract-only query match |
| `CLASSIC_FALLBACK_IMPACT_TOP_FRACTION` | `0.25` | Prefer the top citation-impact quartile among classic candidates |
| `MAX_PAPER_NUM` | `10` | Maximum papers per digest (must be ≥ `ARXIV_QUOTA + SEMANTIC_SCHOLAR_QUOTA`) |
| `ARXIV_QUOTA` | `5` | Maximum arXiv papers per digest |
| `SEMANTIC_SCHOLAR_QUOTA` | `5` | Maximum Semantic Scholar papers (new + classic fallback) per digest |
| `SIMILARITY_TOP_K` | `10` | Top-K nearest Zotero papers used for semantic scoring (`0` = full-library average) |
| `KEYWORD_FILTER_MODE` | `boost` | `boost` (soft lift) or `hard` (requires `KEYWORDS_REQUIRE` match) |
| `KEYWORDS_BOOST` | *(empty)* | Multi-line `phrase:weight` rules (e.g., `diffusion model:5`) |
| `KEYWORDS_REQUIRE` | *(empty)* | Multi-line required phrases (active only when `KEYWORD_FILTER_MODE=hard`) |
| `KEYWORDS_EXCLUDE` | *(empty)* | Multi-line excluded phrases (removed regardless of mode) |
| `KEYWORD_BOOST_WEIGHT` | `1.0` | Multiplier for the bounded keyword bonus (capped at +20 pts on a 0–100 scale) |
| `ZOTERO_IGNORE` | *(empty)* | Gitignore-style Zotero collection paths to exclude from the relevance corpus |
| `LANGUAGE` | `English` | TL;DR and AI relevance note output language (e.g., `English`, `Chinese`) |
| `ENABLE_LLM_RERANK` | `false` | Optional batch LLM relevance screening on top candidates (active only when `USE_LLM_API=true`) |
| `LLM_RERANK_CANDIDATES` | `25` | Max top candidates evaluated per run by batch LLM screening |
| `LLM_RERANK_MIN_SCORE` | `40` | Minimum 0–100 LLM relevance score required to keep a paper |
| `LLM_RESEARCH_PROFILE` | *(empty)* | Optional short description of your focus passed to LLM screening (combined with recent Zotero titles) |
| `LLM_TIMEOUT` | `60` | Per-request timeout (seconds) for OpenAI-compatible API calls |
| `TIMEZONE` | `Asia/Shanghai` | IANA timezone for email dates and same-day delivery deduplication |
| `SEND_EMPTY` | `false` | Whether to send an email when 0 papers pass filtering |
| `SENT_HISTORY_DAYS` | `90` | Retention window in days for ordinary sent-paper deduplication |

### 4. Test & Enable Schedule

1. Open the **Actions** tab in your fork and enable workflows.
2. Run **Send emails daily → Run workflow** with `dry_run = true` to inspect candidate selection and download `literature-diagnostics` without sending an email or writing history.
3. Run **Test workflow → Run workflow** to send a test email using isolated `.tmp/` history (never modifies `data/`).
4. Once satisfied, **Send emails daily** runs automatically on weekdays around `01:23 UTC` (`09:23 Asia/Shanghai`), staggered off the top of the hour to reduce GitHub Actions queue delays.

> [!NOTE]
> If required Secrets are not configured yet (such as on this upstream template repository), scheduled runs exit cleanly with a setup reminder rather than failing.

## Local & Docker Usage

### Local with `uv`

```bash
# Export required environment variables or create a local .env file
uv run main.py --dry_run true
uv run main.py
```

### Run Unit Tests

All unit tests run using the Python standard library alone:

```bash
python -m unittest discover -s tests -v
```

### Docker Compose

See [assets/use_docker.md](assets/use_docker.md) and [docker-compose.yml](docker-compose.yml).

## License & Acknowledgements

- Licensed under **AGPLv3** — see [LICENSE](LICENSE).
- Forked from and grateful to [TideDra/zotero-arxiv-daily](https://github.com/TideDra/zotero-arxiv-daily) (`v0.3.5`). See [docs/上游与自定义改造清单.md](docs/上游与自定义改造清单.md) for the exact upstream-vs-custom boundary.
- Powered by `pyzotero`, `arxiv`, `sentence-transformers`, `llama-cpp-python`, and the Semantic Scholar Graph API.
