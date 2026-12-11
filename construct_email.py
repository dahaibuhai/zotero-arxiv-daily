from __future__ import annotations

import datetime
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr, parseaddr
from html import escape
import math
import smtplib

from daily_delivery import DEFAULT_TIMEZONE, resolve_timezone

try:
    from loguru import logger
except ImportError:
    import logging

    logger = logging.getLogger(__name__)

try:
    from tqdm import tqdm
except ImportError:
    class tqdm:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def update(self, *args, **kwargs):
            pass


FRAMEWORK = """<!DOCTYPE HTML>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    .star-wrapper {
      font-size: 1.05em;
      line-height: 1;
      display: inline-flex;
      align-items: center;
      vertical-align: middle;
    }
    .half-star {
      display: inline-block;
      width: 0.5em;
      overflow: hidden;
      white-space: nowrap;
      vertical-align: middle;
    }
    .full-star {
      vertical-align: middle;
    }
  </style>
</head>
<body style="margin: 0; padding: 16px; background-color: #f4f6f9; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif; color: #1f2937;">
<div style="max-width: 780px; margin: 0 auto;">
__CONTENT__
<div style="margin-top: 24px; padding-top: 12px; border-top: 1px solid #d1d5db; font-size: 12px; color: #6b7280; text-align: center;">
  Delivered by Zotero Daily Digest · To unsubscribe or adjust preferences, update your GitHub Actions settings.
</div>
</div>
</body>
</html>
"""


def _safe_url(url: str | None) -> str:
    value = (url or "").strip()
    if value.lower().startswith(("https://", "http://")):
        return escape(value, quote=True)
    return ""


def _display_date(timezone_name: str = DEFAULT_TIMEZONE, now: datetime.datetime | None = None) -> str:
    tz = resolve_timezone(timezone_name)
    current = now or datetime.datetime.now(datetime.timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=datetime.timezone.utc)
    return current.astimezone(tz).strftime("%Y-%m-%d")


def _score_on_100(paper) -> float:
    if getattr(paper, "is_classic_fallback", False) and getattr(paper, "classic_score", None) is not None:
        return min(max(float(paper.classic_score), 0.0), 100.0)
    combined = getattr(paper, "combined_score", None)
    if combined is not None and float(combined) > 0:
        return min(max(float(combined), 0.0), 100.0)
    raw_score = float(getattr(paper, "score", 0.0) or 0.0)
    if raw_score <= 10.0:
        return min(max(raw_score * 10.0, 0.0), 100.0)
    return min(max(raw_score, 0.0), 100.0)


def get_empty_html() -> str:
    return """
    <table border="0" cellpadding="0" cellspacing="0" width="100%" style="border: 1px solid #e5e7eb; border-radius: 10px; padding: 20px; background-color: #ffffff;">
      <tr>
        <td style="font-size: 20px; font-weight: bold; color: #1f2937;">
          No Matching Papers Today
        </td>
      </tr>
      <tr>
        <td style="font-size: 14px; color: #6b7280; padding-top: 8px;">
          Take a break, or review your arXiv / Semantic Scholar queries and keyword filters if this is unexpected.
        </td>
      </tr>
    </table>
    """


def get_stars(score: float) -> str:
    """Render 0..5 stars from a 0..100 (or legacy 0..10) score on a calibrated 50..90 scale."""
    normalized = float(score or 0.0)
    if normalized <= 10.0:
        normalized *= 10.0
    low = 50.0
    high = 90.0
    full_star = '<span class="full-star">⭐</span>'
    half_star = '<span class="half-star">⭐</span>'
    if normalized <= low:
        return ""
    if normalized >= high:
        return '<span class="star-wrapper">' + full_star * 5 + "</span>"
    interval = (high - low) / 10.0
    half_steps = min(10, max(1, math.ceil((normalized - low) / interval)))
    full_star_num = half_steps // 2
    half_star_num = half_steps % 2
    return (
        '<span class="star-wrapper">'
        + full_star * full_star_num
        + half_star * half_star_num
        + "</span>"
    )


def get_section_header(title: str, description: str = "") -> str:
    safe_title = escape(title or "")
    safe_description = escape(description or "")
    description_html = (
        f'<div style="font-size: 13px; color: #4b5563; margin-top: 4px;">{safe_description}</div>'
        if safe_description
        else ""
    )
    return (
        '<div style="margin: 24px 0 12px 0; padding-bottom: 6px; border-bottom: 2px solid #2563eb;">'
        f'<div style="font-size: 19px; font-weight: 700; color: #1e3a5f;">{safe_title}</div>'
        f"{description_html}</div>"
    )


def render_overview_card(papers: list, digest_date: str) -> str:
    arxiv_new = [
        p for p in papers if getattr(p, "source", "") == "arXiv" and not getattr(p, "arxiv_backfill_days", 0)
    ]
    arxiv_backfill = [
        p for p in papers if getattr(p, "source", "") == "arXiv" and getattr(p, "arxiv_backfill_days", 0)
    ]
    s2_new = [
        p
        for p in papers
        if getattr(p, "source", "") == "Semantic Scholar" and not getattr(p, "is_classic_fallback", False)
    ]
    s2_classic = [p for p in papers if getattr(p, "is_classic_fallback", False)]
    ai_vetted = sum(1 for p in papers if getattr(p, "llm_score", None) is not None)

    badges = []
    for label, count, bg, fg in (
        ("arXiv New", len(arxiv_new), "#dbeafe", "#1e40af"),
        ("arXiv Backfill", len(arxiv_backfill), "#e0e7ff", "#3730a3"),
        ("Semantic Scholar", len(s2_new), "#dcfce7", "#166534"),
        ("Classic Fallback", len(s2_classic), "#fef3c7", "#92400e"),
        ("AI Screened", ai_vetted, "#f3e8ff", "#6b21a8"),
    ):
        if count:
            badges.append(
                f'<span style="display: inline-block; margin: 4px 6px 0 0; padding: 3px 10px; '
                f'border-radius: 999px; font-size: 12px; font-weight: 600; background-color: {bg}; color: {fg};">'
                f"{escape(label)}: {count}</span>"
            )

    toc_rows = []
    for idx, paper in enumerate(papers, start=1):
        source = getattr(paper, "source", "")
        if getattr(paper, "is_classic_fallback", False):
            tag = "Classic"
        elif getattr(paper, "arxiv_backfill_days", 0):
            tag = f"arXiv {paper.arxiv_backfill_days}d"
        else:
            tag = source or "Paper"
        score_val = _score_on_100(paper)
        toc_rows.append(
            f'<li style="margin: 4px 0; font-size: 13px; color: #374151;">'
            f'<span style="color: #6b7280;">[{escape(tag)} · {score_val:.0f}/100]</span> '
            f"{escape(getattr(paper, 'title', '') or '')}</li>"
        )

    return (
        '<table border="0" cellpadding="0" cellspacing="0" width="100%" '
        'style="border: 1px solid #dbeafe; border-radius: 10px; padding: 18px; background-color: #ffffff; margin-bottom: 8px;">'
        "<tr><td>"
        f'<div style="font-size: 22px; font-weight: 700; color: #111827;">Daily Literature Digest · {escape(digest_date)}</div>'
        f'<div style="font-size: 14px; color: #4b5563; margin-top: 4px;">{len(papers)} selected paper(s) ranked by Zotero semantic relevance</div>'
        f'<div style="margin-top: 8px;">{"".join(badges)}</div>'
        f'<ol style="margin: 12px 0 0 18px; padding: 0;">{"".join(toc_rows)}</ol>'
        "</td></tr></table>"
    )


def _render_keyword_pills(hits: list[str]) -> str:
    if not hits:
        return '<span style="color: #9ca3af;">None</span>'
    pills = [
        '<span style="display: inline-block; margin: 2px 6px 2px 0; padding: 2px 8px; '
        'border-radius: 4px; font-size: 12px; background-color: #f3f4f6; color: #374151; '
        'border: 1px solid #e5e7eb;">'
        + escape(term)
        + "</span>"
        for term in hits[:8]
    ]
    return "".join(pills)


def get_block_html(
    title: str,
    authors: str,
    rate: str,
    paper_id: str,
    abstract: str,
    pdf_url: str,
    code_url: str | None = None,
    affiliations: str | None = None,
    keyword_hits_html: str = '<span style="color: #9ca3af;">None</span>',
    source: str = "",
    venue: str = "",
    link_label: str = "PDF",
    score_details: str = "",
    score_label: str = "Overall score",
    ai_note_html: str = "",
) -> str:
    safe_title = escape(title or "")
    safe_authors = escape(authors or "Unknown authors")
    safe_paper_id = escape(paper_id or "")
    safe_abstract = escape(abstract or "")
    safe_affiliations = escape(affiliations) if affiliations else ""
    safe_source = escape(source or "Unknown source")
    safe_venue = escape(venue or "")
    safe_pdf_url = _safe_url(pdf_url)
    safe_link_label = escape(link_label or "Paper link")
    safe_code_url = _safe_url(code_url)
    safe_score_label = escape(score_label or "Overall score")

    affiliation_html = (
        f'<br><i style="color: #6b7280;">{safe_affiliations}</i>' if safe_affiliations else ""
    )
    venue_html = f" &middot; <strong>Venue:</strong> {safe_venue}" if safe_venue else ""
    primary_btn = (
        f'<a href="{safe_pdf_url}" style="display: inline-block; text-decoration: none; font-size: 13px; '
        f'font-weight: 600; color: #ffffff; background-color: #dc2626; padding: 7px 14px; border-radius: 5px;">'
        f"{safe_link_label}</a>"
        if safe_pdf_url
        else ""
    )
    code_btn = (
        f'<a href="{safe_code_url}" style="display: inline-block; text-decoration: none; font-size: 13px; '
        f'font-weight: 600; color: #ffffff; background-color: #0284c7; padding: 7px 14px; border-radius: 5px; margin-left: 8px;">Code</a>'
        if safe_code_url
        else ""
    )
    ai_note_row = (
        f'<tr><td style="padding: 6px 0 4px 0;">{ai_note_html}</td></tr>'
        if ai_note_html
        else ""
    )

    return f"""
    <table border="0" cellpadding="0" cellspacing="0" width="100%" style="border: 1px solid #e5e7eb; border-radius: 10px; padding: 16px; background-color: #ffffff; margin-bottom: 12px;">
      <tr>
        <td style="font-size: 18px; font-weight: 700; color: #111827; line-height: 1.35;">
          {safe_title}
        </td>
      </tr>
      <tr>
        <td style="font-size: 13px; color: #4b5563; padding: 6px 0 10px 0;">
          {safe_authors}{affiliation_html}
        </td>
      </tr>
      <tr>
        <td style="font-size: 13px; color: #1f2937; padding: 4px 0;">
          <strong>{safe_score_label}:</strong> {rate}{score_details}
        </td>
      </tr>
      {ai_note_row}
      <tr>
        <td style="font-size: 13px; color: #1f2937; padding: 4px 0;">
          <strong>Keywords:</strong> {keyword_hits_html}
        </td>
      </tr>
      <tr>
        <td style="font-size: 13px; color: #4b5563; padding: 4px 0;">
          <strong>Source:</strong> {safe_source}{venue_html} &middot; <strong>ID:</strong> {safe_paper_id}
        </td>
      </tr>
      <tr>
        <td style="font-size: 14px; color: #1f2937; padding: 10px 0; line-height: 1.55;">
          <strong>TL;DR:</strong> {safe_abstract}
        </td>
      </tr>
      <tr>
        <td style="padding-top: 6px;">
          {primary_btn}{code_btn}
        </td>
      </tr>
    </table>
    """


def render_paper_block(paper) -> str:
    overall_100 = _score_on_100(paper)
    stars = get_stars(overall_100)
    rate = f'<span style="font-weight: 700; color: #111827;">{overall_100:.0f}/100</span> {stars}'.strip()

    raw_authors = getattr(paper, "authors", []) or []
    author_names = [getattr(a, "name", str(a)) for a in raw_authors[:5]]
    authors = ", ".join(author_names)
    if len(raw_authors) > 5:
        authors += ", et al."

    raw_affiliations = getattr(paper, "affiliations", None)
    if raw_affiliations:
        affiliations = ", ".join(raw_affiliations[:5])
        if len(raw_affiliations) > 5:
            affiliations += ", ..."
    else:
        affiliations = None

    keyword_hits_html = _render_keyword_pills(list(getattr(paper, "keyword_hits", []) or []))

    detail_parts: list[str] = []
    llm_score = getattr(paper, "llm_score", None)
    llm_reason = (getattr(paper, "llm_reason", "") or "").strip()

    if getattr(paper, "is_classic_fallback", False):
        publication_date = escape(getattr(paper, "publication_date", "") or "Unknown")
        ai_part = f" &middot; <strong>AI Relevance:</strong> {float(llm_score):.0f}/100" if llm_score is not None else ""
        detail_parts.append(
            "<br>"
            f'<strong>Relevance:</strong> {float(getattr(paper, "relevance_percent", 0.0)):.0f}/100'
            f"{ai_part}"
            f' &middot; <strong>Citation impact:</strong> {float(getattr(paper, "impact_percent", 0.0)):.0f}/100'
            f' &middot; <strong>Citations:</strong> {int(getattr(paper, "citation_count", 0) or 0)}'
            f' (Influential: {int(getattr(paper, "influential_citation_count", 0) or 0)})'
            f" &middot; <strong>Published:</strong> {publication_date}"
        )
    else:
        semantic_val = float(getattr(paper, "semantic_score", 0.0) or 0.0)
        bonus_val = float(getattr(paper, "keyword_bonus", 0.0) or 0.0)
        breakdown_items = []
        if semantic_val > 0 or bonus_val > 0:
            bonus_text = f" + {bonus_val:.0f} keyword boost" if bonus_val >= 0.5 else ""
            breakdown_items.append(f"Semantic {semantic_val:.0f}/100{bonus_text}")
        if llm_score is not None:
            breakdown_items.append(f"AI {float(llm_score):.0f}/100")
        if breakdown_items:
            detail_parts.append(
                f' <span style="color: #6b7280;">({" · ".join(breakdown_items)})</span>'
            )
        published = (getattr(paper, "publication_date", "") or "")[:10]
        if published:
            detail_parts.append(f"<br><strong>Published:</strong> {escape(published)}")

    ai_note_html = ""
    if llm_reason:
        ai_note_html = (
            '<div style="padding: 8px 12px; background-color: #eff6ff; border-left: 3px solid #2563eb; '
            'border-radius: 4px; font-size: 13px; color: #1e3a5f; line-height: 1.5;">'
            f"<strong>AI Relevance Note:</strong> {escape(llm_reason)}</div>"
        )

    source = getattr(paper, "source", "")
    if getattr(paper, "is_classic_fallback", False):
        source = f"{source} · Classic fallback"
    elif getattr(paper, "arxiv_backfill_days", 0):
        source = f"{source} · Recent {paper.arxiv_backfill_days}-day backfill"

    return get_block_html(
        title=getattr(paper, "title", ""),
        authors=authors,
        rate=rate,
        paper_id=getattr(paper, "arxiv_id", ""),
        abstract=getattr(paper, "tldr", ""),
        pdf_url=getattr(paper, "pdf_url", ""),
        code_url=getattr(paper, "code_url", None),
        affiliations=affiliations,
        keyword_hits_html=keyword_hits_html,
        source=source,
        venue=getattr(paper, "venue", ""),
        link_label=getattr(paper, "link_label", "PDF"),
        score_details="".join(detail_parts),
        score_label="Classic score" if getattr(paper, "is_classic_fallback", False) else "Overall score",
        ai_note_html=ai_note_html,
    )


def render_email(
    papers: list,
    timezone_name: str = DEFAULT_TIMEZONE,
    now: datetime.datetime | None = None,
) -> str:
    if len(papers) == 0:
        return FRAMEWORK.replace("__CONTENT__", get_empty_html())

    digest_date = _display_date(timezone_name, now=now)
    arxiv_papers = [paper for paper in papers if getattr(paper, "source", "") == "arXiv"]
    new_semantic_papers = [
        paper
        for paper in papers
        if getattr(paper, "source", "") == "Semantic Scholar"
        and not getattr(paper, "is_classic_fallback", False)
    ]
    classic_papers = [paper for paper in papers if getattr(paper, "is_classic_fallback", False)]

    sections = [render_overview_card(papers, digest_date)]
    with tqdm(total=len(papers), desc="Rendering Email") as progress:
        for title, section_papers in (
            ("arXiv Papers", arxiv_papers),
            ("New Semantic Scholar Papers", new_semantic_papers),
        ):
            if section_papers:
                parts = []
                for paper in section_papers:
                    parts.append(render_paper_block(paper))
                    progress.update(1)
                sections.append(get_section_header(f"{title} ({len(section_papers)})") + "".join(parts))

        if classic_papers:
            classic_parts = []
            for paper in classic_papers:
                classic_parts.append(render_paper_block(paper))
                progress.update(1)
            sections.append(
                get_section_header(
                    f"Classic Selected Papers ({len(classic_papers)})",
                    "New Semantic Scholar papers did not fill today's quota. "
                    "These historical papers passed the semantic relevance and citation-impact gates.",
                )
                + "".join(classic_parts)
            )

    return FRAMEWORK.replace("__CONTENT__", "".join(sections))


def send_email(
    sender: str,
    receiver: str,
    password: str,
    smtp_server: str,
    smtp_port: int,
    html: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> None:
    def _format_addr(addr_str: str) -> str:
        name, addr = parseaddr(addr_str)
        return formataddr((Header(name, "utf-8").encode(), addr))

    msg = MIMEText(html, "html", "utf-8")
    msg["From"] = _format_addr(f"Zotero Daily Digest <{sender}>")
    msg["To"] = _format_addr(f"You <{receiver}>")
    today = _display_date(timezone_name)
    msg["Subject"] = Header(f"Daily Literature Digest · {today}", "utf-8").encode()

    try:
        server = smtplib.SMTP(smtp_server, smtp_port, timeout=30)
        server.starttls()
    except Exception as exc:
        logger.warning(f"Failed to use STARTTLS ({exc}); falling back to SMTP_SSL.")
        server = smtplib.SMTP_SSL(smtp_server, smtp_port, timeout=30)

    server.login(sender, password)
    server.sendmail(sender, [receiver], msg.as_string())
    server.quit()
