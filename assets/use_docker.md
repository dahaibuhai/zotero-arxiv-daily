# Docker Deployment Guide

Run the multi-source literature digest on your own server or workstation using Docker Compose.

## Prerequisites

- Docker Engine & Docker Compose plugin
- Zotero User ID and API Key
- SMTP credentials (server, port, sender, app password, receiver)

## Quick Start

1. Clone your fork:

```bash
git clone https://github.com/dahaibuhai/zotero-arxiv-daily.git
cd zotero-arxiv-daily
```

2. Create persistent directories for sent-paper history, logs, and HuggingFace model cache:

```bash
mkdir -p data logs hf-cache
```

3. Edit `docker-compose.yml` with your Zotero credentials, SMTP settings, `ARXIV_QUERY`, `SEMANTIC_SCHOLAR_QUERIES`, and keyword rules.

4. Build and start the container:

```bash
docker compose up -d --build
```

5. Trigger a one-off dry run to verify candidate selection before waiting for cron:

```bash
docker compose run --rm -e DRY_RUN=true zotero-arxiv-daily uv run main.py
```

## Notes

- **Model caching**: `./hf-cache` persists both `GIST-small-Embedding-v0` and `Qwen2.5-3B-Instruct-GGUF` across restarts. Set `HF_ENDPOINT=https://hf-mirror.com` if you need a mirror.
- **History persistence**: `./data` stores `sent_history.json`, `classic_sent_history.json`, and `daily_delivery.json`.
- **Schedule**: The default container cron runs weekdays at `09:23` container local time (`23 9 * * 1-5`).
- **Logs**: View logs via `docker logs -f zotero-arxiv-daily` or `./logs/cron.log`.
