from __future__ import annotations
from pathlib import Path
from datetime import date
from typing import Optional
from PIL import Image, ImageChops
import json, html, shutil, re
from .image_quality import is_readable_image
def build_static_site(site_dir: str = "site", issue_date: date | None = None) -> dict[str, str]:
    issue_date = issue_date or _resolve_issue_date("")
    site_root = Path(site_dir)
    latest_root = site_root / "latest"
    issue_root = site_root / "issues" / issue_date.isoformat()

    for root, archive_href in (
        (latest_root, "../issues/index.html"),
        (issue_root, "../index.html"),
    ):
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        _write_site_issue(root, archive_href=archive_href)

    site_root.mkdir(parents=True, exist_ok=True)
    (site_root / ".nojekyll").write_text("", encoding="utf-8")
    _write_history_index(site_root, through_date=issue_date)
    (site_root / "index.html").write_text(_render_home_redirect(issue_date), encoding="utf-8")
    (site_root / "manifest.json").write_text(
        '{\n'
        f'  "latest": "latest/",\n'
        f'  "archive": "issues/",\n'
        f'  "current_issue": "issues/{issue_date.isoformat()}/",\n'
        f'  "issue_date": "{issue_date.isoformat()}"\n'
        '}\n',
        encoding="utf-8",
    )
    return {"latest": str(latest_root), "issue": str(issue_root)}

def _verify_publication_once(
    session: requests.Session,
    *,
    urls: dict[str, str],
    expected_packet: list[dict],
    issue_date: date,
    timeout: int,
) -> dict:
    errors: list[str] = []
    html_results = {}
    packet_results = {}

    for label, url in [("issue_html", urls["issue"]), ("latest_html", urls["latest"]), ("archive_html", urls["archive"])]:
        status, text, error = _fetch_text(session, url, timeout)
        html_results[label] = {"status": status, "error": error}
        errors.extend(_public_html_errors(label, status, text, issue_date))
        if error:
            errors.append(f"{label}: {error}")

    expected_titles = [paper.get("title") or "" for paper in expected_packet]
    expected_count = len(expected_packet)
    for label, url in [("issue_packet", urls["issue_packet"]), ("latest_packet", urls["latest_packet"])]:
        status, payload, error = _fetch_json(session, url, timeout)
        normalized = _normalize_public_packet(payload)
        packet_results[label] = {"status": status, "error": error, "count": len(normalized)}
        if error:
            errors.append(f"{label}: {error}")
        errors.extend(_public_packet_errors(label, status, normalized, expected_titles, expected_count))

    return {
        "ok": not errors,
        "issue_date": issue_date.isoformat(),
        "urls": urls,
        "html": html_results,
        "packets": packet_results,
        "errors": errors,
    }

def _public_urls(public_url: str, issue_date: date) -> dict[str, str]:
    return {
        "issue": _join_url(public_url, f"issues/{issue_date.isoformat()}/"),
        "latest": _join_url(public_url, "latest/"),
        "archive": _join_url(public_url, "issues/"),
        "issue_packet": _join_url(public_url, f"issues/{issue_date.isoformat()}/research_packet.json"),
        "latest_packet": _join_url(public_url, "latest/research_packet.json"),
    }

def _fetch_text(session: requests.Session, url: str, timeout: int) -> tuple[int | None, str, str]:
    try:
        response = session.get(url, timeout=timeout, allow_redirects=True)
        return response.status_code, response.text, ""
    except requests.RequestException as exc:
        return None, "", str(exc)

def _fetch_json(session: requests.Session, url: str, timeout: int) -> tuple[int | None, object, str]:
    try:
        response = session.get(url, timeout=timeout, allow_redirects=True)
    except requests.RequestException as exc:
        return None, None, str(exc)
    try:
        return response.status_code, response.json(), ""
    except ValueError as exc:
        return response.status_code, None, f"invalid json: {exc}"

def _normalize_public_packet(payload: object) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        papers = payload.get("papers", [])
        if isinstance(papers, list):
            return [item for item in papers if isinstance(item, dict)]
    return []

def _public_html_errors(label: str, status: int | None, text: str, issue_date: date) -> list[str]:
    if status != 200:
        return [f"{label}: expected 200, got {status}"]
    required = ["--paper"]
    if label == "archive_html":
        required.append("Paper Radar · Journal Archive")
    else:
        required.extend(["Paper Radar · Journal Edition", 'id="archive-link"', "历史推荐"])
        if label == "issue_html":
            required.append(issue_date.isoformat())
    missing = [marker for marker in required if marker not in text]
    return [f"{label}: missing {marker}" for marker in missing]

def _public_packet_errors(
    label: str,
    status: int | None,
    papers: list[dict],
    expected_titles: list[str],
    expected_count: int,
) -> list[str]:
    if status != 200:
        return [f"{label}: expected 200, got {status}"]
    if len(papers) != expected_count:
        return [f"{label}: expected {expected_count} papers, got {len(papers)}"]
    titles = [paper.get("title") or "" for paper in papers]
    errors = []
    if titles != expected_titles:
        errors.append(f"{label}: titles do not match local issue packet")
    if any(not paper.get("key_figure_path") for paper in papers):
        errors.append(f"{label}: missing key_figure_path in public packet")
    if any("fulltext" in paper and paper.get("fulltext") for paper in papers):
        errors.append(f"{label}: public packet still exposes fulltext")
    return errors

def _write_history_index(site_root: Path, *, through_date: date) -> None:
    issues_root = site_root / "issues"
    issues_root.mkdir(parents=True, exist_ok=True)
    summaries = [summary for summary in _issue_summaries(issues_root) if summary["date"] <= through_date]
    (issues_root / "index.html").write_text(_render_history_index(summaries), encoding="utf-8")

def _issue_summaries(issues_root: Path) -> list[dict]:
    summaries = []
    for packet_path in sorted(issues_root.glob("*/research_packet.json"), reverse=True):
        issue_slug = packet_path.parent.name
        try:
            issue_date = date.fromisoformat(issue_slug)
            payload = json.loads(packet_path.read_text(encoding="utf-8"))
        except (ValueError, OSError, json.JSONDecodeError):
            continue
        papers = payload if isinstance(payload, list) else payload.get("papers", [])
        if not isinstance(papers, list):
            continue
        summaries.append(
            {
                "date": issue_date,
                "slug": issue_slug,
                "paper_count": len(papers),
                "figure_count": sum(1 for paper in papers if isinstance(paper, dict) and paper.get("key_figure_path")),
                "formal_count": sum(
                    1
                    for paper in papers
                    if isinstance(paper, dict) and (paper.get("source") or "").lower() != "arxiv"
                ),
                "papers": [paper for paper in papers if isinstance(paper, dict)],
            }
        )
    return summaries

def _render_history_index(summaries: list[dict]) -> str:
    issue_cards = "\n".join(_render_history_issue(summary) for summary in summaries)
    total_papers = sum(summary["paper_count"] for summary in summaries)
    total_figures = sum(summary["figure_count"] for summary in summaries)
    total_formal = sum(summary["formal_count"] for summary in summaries)
    if not issue_cards:
        issue_cards = '<section class="empty">暂无历史推荐。</section>'
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Paper Radar · 历史推荐</title>
  <style>
    :root {{
      color-scheme: light;
      --paper:#f4f1e8;
      --paper-strong:#fbfaf4;
      --ink:#181410;
      --ink-soft:#4a4037;
      --muted:#73695f;
      --line:#2a2119;
      --line-soft:rgba(42,33,25,.24);
      --rule:rgba(42,33,25,.44);
      --accent:#a93522;
      --accent-dark:#401d15;
      --signal:#2d6d65;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background:
        linear-gradient(90deg, var(--accent) 0 18px, transparent 18px),
        repeating-linear-gradient(0deg, rgba(42,33,25,.026), rgba(42,33,25,.026) 1px, transparent 1px, transparent 8px),
        var(--paper);
      color: var(--ink);
      font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", serif;
    }}
    .wrap {{ width: min(1150px, calc(100vw - 40px)); margin: 0 auto; }}
    header {{ padding: 44px 0 26px; }}
    .masthead {{
      display: grid;
      grid-template-columns: minmax(0, 1.04fr) minmax(280px, .96fr);
      gap: 42px;
      padding-bottom: 26px;
      border-bottom: 2px solid var(--line);
    }}
    .eyebrow {{
      font-size: 13px;
      font-weight: 800;
      letter-spacing: 0;
      text-transform: uppercase;
      color: var(--accent);
      margin-bottom: 10px;
    }}
    h1 {{
      margin: 0 0 16px;
      font-family: "Songti SC", "STSong", "Noto Serif CJK SC", Georgia, serif;
      font-size: 74px;
      line-height: .93;
      letter-spacing: 0;
    }}
    .sub {{ margin: 0; max-width: 680px; color: var(--ink-soft); line-height: 1.8; font-size: 19px; }}
    .archive-stats {{
      align-self: end;
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 10px;
    }}
    .stat {{ min-height: 104px; border: 1px solid var(--line); background: rgba(255,255,255,.22); padding: 18px 15px; }}
    .stat strong {{ display: block; font-size: 34px; line-height: 1; font-weight: 800; }}
    .stat span {{ display: block; margin-top: 14px; color: var(--muted); font-size: 12px; letter-spacing: 0; text-transform: uppercase; }}
    nav {{ margin-top: 18px; display: flex; gap: 8px; flex-wrap: wrap; }}
    nav a {{ color: var(--ink); text-decoration: none; border: 1px solid var(--line-soft); background: rgba(255,255,255,.24); padding: 8px 10px; font-size: 13px; }}
    nav a.primary {{ background: var(--ink); border-color: var(--ink); color: var(--paper-strong); }}
    main {{ padding: 0 0 58px; }}
    .archive-layout {{ display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 28px; align-items: start; margin-top: 26px; }}
    .issue {{ border-top: 1px solid var(--rule); padding: 18px 0 20px; }}
    .issue-head {{ display: grid; grid-template-columns: 72px minmax(0, 1fr) 170px; gap: 16px; align-items: start; }}
    .issue-date {{ color: var(--accent); font-family: "Songti SC", "STSong", "Noto Serif CJK SC", Georgia, serif; font-size: 28px; line-height: 1; }}
    .issue-title {{ margin: 0; font-family: "Songti SC", "STSong", "Noto Serif CJK SC", Georgia, serif; font-size: 28px; line-height: 1.16; }}
    .issue-title a {{ color: var(--ink); text-decoration: none; }}
    .issue-title a:hover {{ color: var(--accent); }}
    .stats {{ justify-self: end; border: 1px solid var(--accent); color: var(--accent); padding: 8px 10px; font-size: 12px; line-height: 1.5; text-align: right; }}
    ol {{ list-style: none; margin: 14px 0 0 88px; padding: 0; border-top: 1px solid var(--line-soft); }}
    li {{ display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 12px; padding: 10px 0; line-height: 1.55; border-bottom: 1px solid rgba(42,33,25,.14); }}
    .paper-index {{ color: var(--accent); font-family: "SF Mono", "Menlo", monospace; font-size: 12px; padding-top: 2px; }}
    .paper a {{ color: var(--ink); text-decoration: none; }}
    .paper a:hover {{ color: var(--accent); }}
    .meta {{ color: var(--muted); font-size: 13px; margin-top: 2px; }}
    .archive-panel {{
      position: sticky;
      top: 18px;
      min-height: 430px;
      background: linear-gradient(180deg, var(--accent-dark), #17130f);
      color: var(--paper-strong);
      padding: 26px;
      overflow: hidden;
    }}
    .archive-panel::before {{ content: ""; position: absolute; inset: 0; background: linear-gradient(145deg, rgba(169,53,34,.5), transparent 38%); pointer-events: none; }}
    .archive-panel > * {{ position: relative; }}
    .panel-label {{ color: #d2c5b4; font-size: 12px; letter-spacing: 0; text-transform: uppercase; }}
    .panel-title {{ margin: 10px 0 24px; font-family: "Songti SC", "STSong", "Noto Serif CJK SC", Georgia, serif; font-size: 38px; line-height: 1; }}
    .panel-stat {{ border-top: 1px solid rgba(244,241,232,.26); padding: 14px 0; }}
    .panel-stat strong {{ display: block; font-size: 30px; line-height: 1; }}
    .panel-stat span {{ display: block; margin-top: 6px; color: #d2c5b4; font-size: 13px; }}
    .panel-note {{ position: relative; margin-top: 22px; color: #d2c5b4; font-size: 13px; line-height: 1.7; }}
    .empty {{ border: 1px solid var(--line-soft); padding: 24px; color: var(--muted); background: rgba(255,255,255,.18); }}
    @media (max-width: 680px) {{
      .wrap {{ width: auto; margin: 0 24px 0 42px; }}
      header {{ padding-top: 28px; }}
      .masthead {{ grid-template-columns: 1fr; gap: 20px; }}
      h1 {{ font-size: 40px; line-height: 1; }}
      .sub {{ font-size: 16px; }}
      .archive-stats {{ grid-template-columns: repeat(3, 1fr); }}
      .stat {{ min-height: 82px; padding: 12px 10px; }}
      .archive-layout {{ grid-template-columns: 1fr; }}
      .archive-panel {{ display: block; position: relative; top: auto; margin-top: 24px; }}
      .issue-head {{ grid-template-columns: 54px minmax(0, 1fr); }}
      .stats {{ grid-column: 1 / 3; justify-self: start; text-align: left; margin-left: 70px; }}
      ol {{ margin-left: 70px; }}
    }}
  </style>
</head>
<body>
  <header>
    <div class="wrap">
      <section class="masthead">
        <div>
          <div class="eyebrow">Paper Radar · Archive</div>
          <h1>历史推荐<br>归档</h1>
          <p class="sub">按期汇总已发布的 Paper Radar 永久链接和每期推荐论文，方便回看、检索和避免重复阅读。</p>
        </div>
        <div class="archive-stats">
          <div class="stat"><strong>{len(summaries)}</strong><span>issues</span></div>
          <div class="stat"><strong>{total_papers}</strong><span>papers</span></div>
          <div class="stat"><strong>{total_figures}</strong><span>figures</span></div>
        </div>
      </section>
      <nav>
        <a class="primary" href="../latest/index.html">最新一期</a>
        <a href="../index.html">首页</a>
      </nav>
    </div>
  </header>
  <main>
    <div class="wrap archive-layout">
      <div>{issue_cards}</div>
      <aside class="archive-panel">
        <div class="panel-label">Paper Radar · Journal Archive</div>
        <h2 class="panel-title">研究线索<br>时间轴</h2>
        <div class="panel-stat"><strong>{len(summaries)}</strong><span>已归档期数</span></div>
        <div class="panel-stat"><strong>{total_papers}</strong><span>累计推荐论文</span></div>
        <div class="panel-stat"><strong>{total_formal}</strong><span>正式来源论文</span></div>
        <div class="panel-note">每一期都是独立永久链接，邮件中的旧链接不会被 latest 覆盖。</div>
      </aside>
    </div>
  </main>
</body>
</html>"""

def _render_history_issue(summary: dict) -> str:
    issue_href = f"{summary['slug']}/index.html"
    papers = "\n".join(_render_history_paper(paper, idx) for idx, paper in enumerate(summary["papers"], start=1))
    issue_label = summary["slug"][5:] if isinstance(summary.get("slug"), str) and len(summary["slug"]) >= 10 else summary["slug"]
    return f"""<section class="issue">
  <div class="issue-head">
    <div class="issue-date">{html.escape(issue_label)}</div>
    <h2 class="issue-title"><a href="{issue_href}">Paper Radar · {html.escape(summary['slug'])}</a></h2>
    <div class="stats">{summary['paper_count']} 篇 · {summary['figure_count']} 图 · formal {summary['formal_count']}</div>
  </div>
  <ol>
    {papers}
  </ol>
</section>"""

def _render_history_paper(paper: dict, idx: int) -> str:
    title = html.escape(str(paper.get("title") or "Untitled"))
    venue = html.escape(str(paper.get("venue") or paper.get("source") or "Unknown venue"))
    published = html.escape(str(paper.get("published_at") or ""))
    url = str(paper.get("url") or paper.get("pdf_url") or "").strip()
    if url:
        title_html = f'<a href="{html.escape(url, quote=True)}">{title}</a>'
    else:
        title_html = title
    meta = " · ".join(part for part in [venue, published] if part)
    return f'<li><div class="paper-index">{idx:02d}</div><div><div class="paper">{title_html}</div><div class="meta">{meta}</div></div></li>'

def _write_site_issue(root: Path, archive_href: str = "../issues/index.html") -> None:
    copies = [
        (Path("output/email.html"), root / "email.html"),
        (Path("output/digest.json"), root / "digest.json"),
        (Path("output/digest.md"), root / "digest.md"),
        (Path("output/analyses.json"), root / "analyses.json"),
    ]
    digest = Path("output/digest.html")
    if digest.exists():
        # For hosted pages, keep HTML light and publish figures as static assets.
        # Inlining was useful for email bundles, but it makes GitHub API uploads fragile.
        html_text = _rewrite_issue_navigation(digest.read_text(encoding="utf-8"), archive_href)
        (root / "index.html").write_text(html_text, encoding="utf-8")
    for source, target in copies:
        if source.exists():
            shutil.copy2(source, target)
    _write_public_research_packet(Path("output/research_packet.json"), root / "research_packet.json")
    for figure in _referenced_figure_paths():
        target = root / "figures" / figure.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(figure, target)

def _rewrite_issue_navigation(html_text: str, archive_href: str) -> str:
    html_text = re.sub(
        r'(<a\b[^>]*\bid="archive-link"[^>]*\bhref=")[^"]*(")',
        rf"\1{archive_href}\2",
        html_text,
        count=1,
    )
    return re.sub(
        r'archiveLink\.href\s*=\s*isPermanentIssue\s*\?\s*"[^"]*"\s*:\s*"[^"]*";',
        f'archiveLink.href = "{archive_href}";',
        html_text,
        count=1,
    )

def _write_public_research_packet(source: Path, target: Path) -> None:
    if not source.exists():
        return
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError("Invalid private packet") from error
    if not isinstance(payload, list):
        raise ValueError("Expected a list of papers")
    public_payload = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        public_item = dict(item)
        public_item.pop("fulltext", None)
        if public_item.get("key_figure_path"):
            public_item["key_figure_path"] = f"figures/{Path(public_item['key_figure_path']).name}"
        public_payload.append(public_item)
    target.write_text(json.dumps(public_payload, ensure_ascii=False, indent=2), encoding="utf-8")

def _referenced_figure_paths(packet_path: str = "output/research_packet.json") -> list[Path]:
    try:
        payload = json.loads(Path(packet_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    figures = []
    seen = set()
    for item in payload if isinstance(payload, list) else []:
        if not isinstance(item, dict):
            continue
        figure = item.get("key_figure_path")
        if not figure:
            continue
        path = Path(figure)
        if not path.exists() or path in seen:
            continue
        seen.add(path)
        figures.append(path)
    return figures

def _render_home_redirect(issue_date: date) -> str:
    issue = issue_date.isoformat()
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta http-equiv="refresh" content="0; url=latest/index.html" />
  <title>Paper Radar</title>
  <style>body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#08111f;color:#f8fafc;display:grid;place-items:center;min-height:100vh;margin:0}}a{{color:#67e8f9}}</style>
</head>
<body>
  <main>
    <h1>Paper Radar</h1>
    <p>正在打开最新一期；本期永久归档：<a href="issues/{issue}/index.html">{issue}</a></p>
    <p><a href="latest/index.html">打开 latest</a> · <a href="issues/index.html">查看历史推荐</a></p>
  </main>
</body>
</html>"""

def _join_url(base: str, suffix: str) -> str:
    return base.rstrip("/") + "/" + suffix.lstrip("/")
def choose_key_figure_caption(fulltext: str) -> Optional[str]:
    if not fulltext:
        return None
    # Captions are normally emitted at the beginning of a PDF text line.  The
    # label itself may be ``Fig 1``, ``Fig. 1`` or ``Figure 1`` and publishers
    # do not consistently keep a colon/period separator in extracted text.
    # Accept all those label forms, but never promote an inline body reference
    # to a caption merely because it contains "Fig. 1".
    candidates = re.findall(
        r"(?:^|\n)\s*((?:Fig\.?|Figure)\s*\d+[A-Za-z]?(?:\s*[:\.|])?[^\n]{0,260})",
        fulltext,
        flags=re.IGNORECASE,
    )
    if not candidates:
        return None
    fig1_candidates = [
        candidate
        for candidate in candidates
        if re.search(r"(?:Fig\.|Figure)\s*1(?:[A-Za-z])?\b", candidate, flags=re.IGNORECASE)
    ]
    if fig1_candidates:
        # Figure identity is a hard gate.  Inline references and heuristic
        # "overview" matches are not evidence that an image is Figure 1.
        explicit = [
            candidate
            for candidate in fig1_candidates
            if is_verified_figure_one_caption(candidate)
        ]
        if explicit:
            # Publisher HTML commonly uses ``|`` and article PDFs commonly use
            # ``:`` or ``.``. Prefer those explicit caption separators over a
            # line-broken body reference such as ``Figure 1C illustrates``.
            main_captions = [item for item in explicit if re.match(r"\s*(?:Fig\.?|Figure)\s*1\s*[:.|]", item, re.I)]
            explicit = main_captions or explicit
            strong = [item for item in explicit if _has_explicit_figure_separator(item)]
            return (strong or explicit)[0].strip()
    return None

def _has_explicit_figure_separator(caption: str) -> bool:
    return bool(
        re.match(
            r"\s*(?:Fig\.?|Figure)\s*1[A-Za-z]?\s*[:.|]",
            caption or "",
            flags=re.IGNORECASE,
        )
    )

def _looks_like_inline_figure_reference(caption: str) -> bool:
    """Detect a body sentence that was line-broken before its Figure 1 token."""

    remainder = re.sub(
        r"^\s*(?:Fig\.?|Figure)\s*1[A-Za-z]?\s*[:.|]?\s*",
        "",
        caption or "",
        flags=re.IGNORECASE,
    )
    return bool(
        re.match(
            r"(?:illustrates?|shows?|demonstrates?|depicts?|compares?|presents?|is|are|was|were|can|may)\b",
            remainder,
            flags=re.IGNORECASE,
        )
    )

def is_verified_figure_one_caption(caption: str) -> bool:
    """Accept an explicit Figure 1 label from a successful caption extraction.

    This deliberately does not impose a punctuation or image-aesthetic rule.
    ``choose_key_figure_caption`` establishes the caption line; this helper
    only confirms that the extracted asset is for Figure 1 rather than another
    numbered figure.
    """

    return bool(
        re.match(
            r"\s*(?:Fig\.?|Figure)\s*1(?:[A-Za-z])?\b",
            caption or "",
            flags=re.IGNORECASE,
        )
    )
