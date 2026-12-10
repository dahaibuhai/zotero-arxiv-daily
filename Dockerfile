FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    cmake \
    cron \
    git \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv && uv sync --frozen --no-install-project

COPY . .

RUN mkdir -p /var/log/cron /app/data /root/.cache/huggingface

CMD ["uv", "run", "main.py"]
