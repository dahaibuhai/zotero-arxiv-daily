# AI 配置提示词：为任意研究方向生成每日文献推送

这份提示词用于把你的研究简介转换成 GitHub Actions 的公开 **Variables**。它不需要、也**绝不能**包含 Zotero Key、邮箱授权码、LLM API Key 或任何其他 Secret。

## 使用步骤

1. 先 Fork 本仓库，并按[多源文献推送操作手册](多源文献推送操作手册.md)填好 Zotero 与邮箱 Secrets。
2. 复制下方提示词到任意 AI 对话中，把方括号里的内容替换成自己的研究信息（不确定的项可写“请根据方向建议”）。
3. 将 AI 输出的 Variables 逐项粘贴到 **Settings → Secrets and variables → Actions → Variables**。
4. 先在 **Actions → Send emails daily → Run workflow** 中勾选 **`dry_run = true`** 检查选篇与诊断报告，再跑一次 **Test workflow** 查看实际邮件效果。

---

## 可复制提示词

```text
我正在配置开源 GitHub 仓库 zotero-arxiv-daily（多源通用版）的每日文献推送。请只为我生成 GitHub Actions 的公开 Variables，绝对不要索取、猜测、输出或保存任何 Secret（包括 Zotero Key、邮箱密码、API Key）。

我的研究资料：
- 研究方向（一句话）：[例如：固态电池界面离子输运机制 / 医学影像多模态分割 / 高温合金相变与力学性能]
- 核心科学问题：[问题 1；问题 2]
- 主要材料、对象或体系：[材料 / 样品 / 疾病 / 数据集 / 理论对象]
- 主要方法、模型或实验技术：[方法 1；方法 2]
- 重要英文术语、同义词和缩写：[术语列表]
- 明确不想收到的相邻主题：[主题列表；没有则写“无”]
- 希望 TL;DR 邮件语言：[Chinese 或 English]
- 所在时区：[例如：Asia/Shanghai]
- arXiv 是否覆盖本方向：[是 / 否 / 不确定，请判断]
- 希望每天最多推荐几篇：[建议 6–12，默认 10]

请严格按以下规则生成配置：
1. 先判断这个方向是否有合适的 arXiv 分类。若有，给出 1–3 个最精准的官方分类缩写并用 `+` 连接；若无合适分类，设 `ENABLE_ARXIV=false` 且 `ARXIV_QUERY` 留空，不要硬凑无关分类。
2. 生成 8–20 条 `KEYWORDS_BOOST`，每行格式为 `英文短语:权重`（权重 1–6）。优先写具体对象、方法和核心问题，避免只写 `simulation`、`model`、`experiment` 等过泛词。
3. 将 `KEYWORD_FILTER_MODE` 设为 `boost`，`KEYWORDS_REQUIRE` 默认留空；只有某核心词绝对必不可少时才建议改用 `hard`。
4. `KEYWORDS_EXCLUDE` 只列明确会造成噪声的相邻方向，每行一条，保持精炼（建议 3–10 条）。
5. 生成 4–10 条英文 `SEMANTIC_SCHOLAR_QUERIES`，每行一条。每条用双引号组合核心主题与限定词，兼顾召回率与精确性，避免无意义同义词堆砌。
6. 首轮参数使用程序当前默认值：`ENABLE_ARXIV_BACKFILL=true`、`ARXIV_BACKFILL_MAX_DAYS=14`、`ARXIV_BACKFILL_RESULTS_PER_CATEGORY=200`、`ENABLE_SEMANTIC_SCHOLAR=true`、`SEMANTIC_SCHOLAR_DAYS=14`、`SEMANTIC_SCHOLAR_MAX_RESULTS_PER_QUERY=20`、`ENABLE_CLASSIC_FALLBACK=true`、`CLASSIC_FALLBACK_MIN_CITATIONS=5`、`CLASSIC_FALLBACK_RELEVANCE_THRESHOLD=0.65`、`CLASSIC_FALLBACK_NO_KEYWORD_RELEVANCE_THRESHOLD=0.78`、`CLASSIC_FALLBACK_IMPACT_TOP_FRACTION=0.25`、`SIMILARITY_TOP_K=10`、`KEYWORD_BOOST_WEIGHT=1.0`、`SEND_EMPTY=false`、`SENT_HISTORY_DAYS=90`。每日配额默认 `ARXIV_QUOTA=5`、`SEMANTIC_SCHOLAR_QUOTA=5`、`MAX_PAPER_NUM=10`（若关闭 arXiv，可设为 `ARXIV_QUOTA=0`、`SEMANTIC_SCHOLAR_QUOTA=8`、`MAX_PAPER_NUM=8`）。
7. 不要修改 Python 代码、YAML 工作流或 Secrets；本仓库的全部领域定制只通过 GitHub Variables 完成。

请按下面顺序输出：
A. 研究范围与数据源判断：说明 arXiv 是否适合该方向，以及最可能的噪声来源。
B. 可直接逐项粘贴的 Variables 表格/代码块，必须包含下列每一项（多行值保留真实换行）：
   ENABLE_ARXIV
   ARXIV_QUERY
   ENABLE_ARXIV_BACKFILL
   ARXIV_BACKFILL_MAX_DAYS
   ARXIV_BACKFILL_RESULTS_PER_CATEGORY
   ENABLE_SEMANTIC_SCHOLAR
   SEMANTIC_SCHOLAR_QUERIES
   SEMANTIC_SCHOLAR_DAYS
   SEMANTIC_SCHOLAR_MAX_RESULTS_PER_QUERY
   ENABLE_CLASSIC_FALLBACK
   CLASSIC_FALLBACK_MIN_CITATIONS
   CLASSIC_FALLBACK_RELEVANCE_THRESHOLD
   CLASSIC_FALLBACK_NO_KEYWORD_RELEVANCE_THRESHOLD
   CLASSIC_FALLBACK_IMPACT_TOP_FRACTION
   ARXIV_QUOTA
   SEMANTIC_SCHOLAR_QUOTA
   MAX_PAPER_NUM
   SIMILARITY_TOP_K
   KEYWORD_FILTER_MODE
   KEYWORDS_BOOST
   KEYWORDS_REQUIRE
   KEYWORDS_EXCLUDE
   KEYWORD_BOOST_WEIGHT
   LANGUAGE
   TIMEZONE
   SEND_EMPTY
   SENT_HISTORY_DAYS
C. 运行一次 `dry_run=true` 后，我应该重点检查的 3 项指标与微调方向。
D. 只给出一套明确的首轮配置，不要同时给出多个互相冲突的备选方案。
```

---

## 安全提醒

- AI 只需要公开的研究方向和学术术语，**绝不要粘贴任何 Secrets 值或配置截图**。
- `SEMANTIC_SCHOLAR_API_KEY` 与 LLM API Secrets 均非必填；首次验证完全可以用免费匿名 Semantic Scholar + 本地模型直接跑通。
- 若后续想提速并提升主题过滤精度，可在 Secrets 填入 `OPENAI_API_KEY`（并设 `USE_LLM_API=true`、`OPENAI_API_BASE`、`MODEL_NAME`），再在 Variables 中把 `ENABLE_LLM_RERANK` 设为 `true`、填入简短的 `LLM_RESEARCH_PROFILE` 即可开启批量 AI 相关性复筛（API 异常时自动降级，不会漏发）。
- AI 生成的是首轮检索假设，建议跑一次 `dry_run=true` 下载 `literature-diagnostics` 检查前 10 篇候选和淘汰理由后再做小步微调。
