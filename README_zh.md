<p align="center">
  <img width="160" height="160" src="assets/logo.svg" alt="Zotero Daily Digest Logo">
</p>

<h1 align="center">Zotero-arXiv-Daily（多源通用开源版）</h1>

<p align="center">
  零成本、面向任意研究方向的每日学术文献推送系统：基于 <strong>Zotero 文献库</strong>、<strong>arXiv</strong>、<strong>Semantic Scholar</strong> 与 <strong>GitHub Actions</strong> 自动抓取、去重、语义排序、生成中文/英文 TL;DR 并发送邮件。
</p>

<p align="center">
  <a href="https://github.com/dahaibuhai/zotero-arxiv-daily/actions/workflows/ci.yml"><img src="https://github.com/dahaibuhai/zotero-arxiv-daily/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/dahaibuhai/zotero-arxiv-daily" alt="License"></a>
  <a href="README.md"><img src="https://img.shields.io/badge/Docs-English-green" alt="English README"></a>
</p>

---

[English README](README.md) | **中文说明** | [完整操作手册](docs/多源文献推送操作手册.md) | [AI 一键配置提示词](docs/AI配置提示词.md) | [上游与改造清单](docs/上游与自定义改造清单.md)

## 核心特性

- **真正零领域硬编码**：所有学科分类、检索式、正向加权词、排除词、配额和时区全部通过 GitHub Repository **Variables** 配置，材料、物理、化学、生物、医学、人工智能、数学等任意方向均可 Fork 即用。
- **双源互补 + 智能补位**：
  - **arXiv**：抓取目标分类当日新投稿；当日不足配额时自动按近 7 天 → 7–14 天回溯初投论文。
  - **Semantic Scholar**：补充非 arXiv 期刊/会议新文献；新文献不足配额时，可自动以高被引、高语义相关度的经典论文补齐缺额（经典补位永久防重）。
- **Zotero Top-K 近期加权相似度**：默认取每篇候选与 Zotero 文献库最相近的前 10 篇（`SIMILARITY_TOP_K=10`）做时间衰减加权平均，避免多子方向文献库互相稀释；关键词加权有界封顶（最多 +20/100），不会压倒语义相关度。
- **完善防重与可审计漏斗**：跨来源按 DOI、版本无关 arXiv ID、规范化标题统一去重；普通历史 90 天防重 + 经典历史永久防重 + 同日防重复定时发送；每次运行自动产出 `logs/eligibility_report.json` 审计漏斗。
- **开箱即用 & 零成本运行（可选外部 LLM API 复筛）**：默认在 GitHub Actions 免费运行本地 `Qwen2.5-3B-Instruct-GGUF`（已配 HuggingFace 模型与 `uv` 缓存）；也支持切换到任意 OpenAI 兼容 API（`USE_LLM_API=true`），并可选开启批量相关性复筛与推荐理由（`ENABLE_LLM_RERANK=true`，默认关闭），API 异常时自动平滑降级不漏发。
- **安全与稳定**：安全解析 LLM 输出（杜绝 `eval` 注入）、零网络开销提取论文代码仓库链接、历史写回自动 `git pull --rebase` 重试、错峰定时调度（避开整点高峰）。

## 5 分钟快速部署

1. **Fork 本仓库**到自己的 GitHub 账号下，进入仓库 **Actions** 页面启用工作流。
2. 在 **Settings → Secrets and variables → Actions → Secrets** 中配置 7 个必填项：
   - Zotero：`ZOTERO_ID`、`ZOTERO_KEY`
   - 邮箱：`SMTP_SERVER`、`SMTP_PORT`、`SENDER`、`SENDER_PASSWORD`、`RECEIVER`
   - （可选）`SEMANTIC_SCHOLAR_API_KEY`，或启用外部 API 所需的 `OPENAI_API_KEY`（`USE_LLM_API`、`OPENAI_API_BASE`、`MODEL_NAME` 填在 Secrets 或 Variables 均可）。
3. 在 **Settings → Secrets and variables → Actions → Variables** 中配置你的研究方向（至少配置 `ARXIV_QUERY` 或 `SEMANTIC_SCHOLAR_QUERIES` 之一）。
   - 不知道怎么写检索词？直接复制 [AI 配置提示词](docs/AI配置提示词.md) 发给任意 AI 助手生成可直接粘贴的 Variables 清单（**切勿向 AI 提供任何 Secret**）。
4. 试运行验证：
   - **仅看选篇不发信**：在 **Actions → Send emails daily → Run workflow** 中勾选 `dry_run = true`，查看日志和 `literature-diagnostics` 诊断附件。
   - **发送测试邮件**：运行 **Actions → Test workflow → Run workflow**（完全隔离在 `.tmp/`，绝不污染生产历史或写回仓库）。
5. 满意后，**Send emails daily** 会在工作日约 **01:23 UTC（北京时间约 09:23）** 自动触发并投递邮件。

详细参数表、调参建议与排障方法见 [多源文献推送操作手册](docs/多源文献推送操作手册.md)；Docker 自托管见 [Docker 部署指南](assets/use_docker.md)。

## 开源协议与致谢

- 本项目遵循 **AGPLv3** 协议，详见 [LICENSE](LICENSE)。
- 基于 [TideDra/zotero-arxiv-daily](https://github.com/TideDra/zotero-arxiv-daily)（`v0.3.5`）二次开发，功能归属与改造边界见 [上游与自定义改造清单](docs/上游与自定义改造清单.md)。
