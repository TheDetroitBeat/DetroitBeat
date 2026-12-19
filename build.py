#!/usr/bin/env python3
"""Build The Detroit Beat static publication."""
import html
import json
import re
import time
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import feedparser
import frontmatter
import markdown

from scores import render_gameday, render_scores

ROOT = Path(__file__).parent
CONFIG = json.loads((ROOT / "feeds.json").read_text())
OUT = ROOT / "docs"


def clean(text, limit=220):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(re.sub(r"\s+", " ", text)).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def esc(value):
    return html.escape(str(value or ""), quote=True)


def norm_title(title):
    return re.sub(r"[^a-z0-9 ]", "", title.lower()).strip()


TEAM_PATTERNS = [
    ("Detroit Clutch", r"\bclutch\b|\bPWHL\b"),
    ("Michigan State", r"michigan state|\bspartans\b|\bMSU\b"),
    ("Michigan", r"\bwolverines\b|\bu-?m\b|university of michigan|\bmichigan\b"),
    ("Red Wings", r"red wings"), ("Lions", r"\blions\b"),
    ("Tigers", r"\btigers\b"), ("Pistons", r"\bpistons\b"),
]


def infer_team(text):
    for team, pattern in TEAM_PATTERNS:
        if re.search(pattern, text, re.I):
            return team
    return "Local"


def fetch_all():
    cutoff = time.time() - CONFIG["max_age_days"] * 86400
    items, seen_links, seen_titles = [], set(), set()
    for feed in CONFIG["feeds"]:
        if "REPLACE_ME" in feed["url"]:
            continue
        try:
            parsed = feedparser.parse(feed["url"], agent="TheDetroitBeat/1.0")
        except Exception as exc:
            print(f"skip {feed['name']}: {exc}")
            continue
        for e in parsed.entries:
            link, title = e.get("link"), clean(e.get("title"), 160)
            if not link or not title:
                continue
            struct = e.get("published_parsed") or e.get("updated_parsed")
            ts = time.mktime(struct) if struct else time.time()
            key = norm_title(title)
            if ts < cutoff or link in seen_links or key in seen_titles:
                continue
            seen_links.add(link); seen_titles.add(key)
            items.append({"title": title, "link": link, "source": feed["name"],
                "team": infer_team(title + " " + e.get("summary", "")) if feed["team"] == "Auto" else feed["team"],
                "ts": ts, "blurb": clean(e.get("summary", ""))})
        print(f"{feed['name']}: {len(parsed.entries)} entries")
    items.sort(key=lambda i: i["ts"], reverse=True)
    return items[:CONFIG["max_items"]]


def ago(ts):
    mins = int((time.time() - ts) / 60)
    if mins < 60: return f"{max(mins, 1)}m ago"
    if mins < 1440: return f"{mins // 60}h ago"
    return f"{mins // 1440}d ago"


def render_radio():
    links = CONFIG.get("radio", [])
    if not links: return ""
    buttons = "".join(f'<a class="radio-btn" href="{esc(r["url"])}" target="_blank" rel="noopener"><b>{esc(r["label"])}</b><small>{esc(r["sub"])}</small></a>' for r in links)
    return f'<section class="radio"><h3>Listen &amp; watch live</h3>{buttons}</section>'


def render_official_sources():
    sources = CONFIG.get("official_sources", [])
    if not sources:
        return ""
    links = "".join(
        f'<a class="official-source" href="{esc(s["url"])}" target="_blank" rel="noopener">'
        f'<span class="official-logo">'
        + (f'<img class="{"clutch-logo" if s["team"] == "Detroit Clutch" else ""}" src="{esc(s["logo"])}" alt="{esc(s["name"])} logo" loading="lazy">' if s.get("logo") else f'<span class="official-monogram" aria-hidden="true">DC</span>')
        + f'</span><b>{esc(s["name"])}</b><small>{esc(s.get("label", "Official source"))}</small></a>'
        for s in sources
    )
    return f'<section class="official-sources"><div class="official-heading"><h3>Official team sources</h3><span>Direct from the teams</span></div><div class="official-grid">{links}</div></section>'


def slugify(value):
    return re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-") or "story"


def load_authors():
    authors = {}
    folder = ROOT / "content" / "authors"
    for path in sorted(folder.glob("*.json")) if folder.exists() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            authors[data.get("slug", path.stem)] = data
        except (json.JSONDecodeError, OSError) as exc:
            print(f"Skipping author {path}: {exc}")
    return authors


def load_articles(authors):
    articles = []
    folder = ROOT / "content" / "articles"
    if not folder.exists(): return articles
    for path in folder.glob("*.md"):
        try:
            post = frontmatter.load(path)
            meta = post.metadata
            if str(meta.get("status", "published")).lower() != "published": continue
            title = str(meta.get("title", "")).strip()
            if not title: continue
            slug = slugify(meta.get("slug") or path.stem)
            author_slug = str(meta.get("author", ""))
            author = authors.get(author_slug, {"name": "The Detroit Beat Staff", "slug": "staff", "bio": ""})
            body = markdown.markdown(post.content, extensions=["extra", "sane_lists"])
            excerpt = str(meta.get("excerpt", "")).strip() or clean(re.sub(r"<[^>]+>", " ", post.content), 210)
            articles.append({"title": title, "slug": slug, "team": str(meta.get("team", "Michigan Sports")),
                "category": str(meta.get("category", "Feature")), "date": str(meta.get("date", "")),
                "excerpt": excerpt, "body": body, "author": author, "path": path})
        except Exception as exc:
            print(f"Skipping article {path}: {exc}")
    articles.sort(key=lambda a: a["date"], reverse=True)
    return articles


def article_card(article):
    return f'''<article class="original-card">
      <div class="meta"><span class="tag">{esc(article['team'])}</span><span>{esc(article['category'])}</span></div>
      <h3><a href="articles/{quote(article['slug'])}/">{esc(article['title'])}</a></h3>
      <p>{esc(article['excerpt'])}</p>
      <div class="byline">By {esc(article['author'].get('name', 'The Detroit Beat Staff'))} · {esc(article['date'])}</div>
    </article>'''


def write_article_pages(articles):
    for article in articles:
        folder = OUT / "articles" / article["slug"]
        folder.mkdir(parents=True, exist_ok=True)
        author = article["author"]
        page = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(article['title'])} | The Detroit Beat</title><meta name="description" content="{esc(article['excerpt'])}">
<link rel="stylesheet" href="../../assets/site.css"></head><body><header class="site-header"><a class="brand" href="../../">THE DETROIT BEAT</a><div class="tagline">MICHIGAN SPORTS. ALL DAY. EVERY DAY.</div></header>
<main class="article-wrap"><a class="back-link" href="../../">← Back to The Detroit Beat</a><div class="article-kicker">{esc(article['team'])} / {esc(article['category'])}</div><h1>{esc(article['title'])}</h1><p class="article-byline">By {esc(author.get('name', 'The Detroit Beat Staff'))} · {esc(article['date'])}</p><article class="article-body">{article['body']}</article>
<section class="author-box"><b>{esc(author.get('name', 'The Detroit Beat Staff'))}</b><p>{esc(author.get('bio', ''))}</p></section></main><footer class="site-footer">The Detroit Beat · Michigan sports, from every angle.</footer></body></html>'''
        (folder / "index.html").write_text(page, encoding="utf-8")


def render(items, articles):
    cards = "\n".join(f'''<article class="card" data-team="{esc(i['team'])}"><div class="meta"><span class="tag">{esc(i['team'])}</span><span>{esc(i['source'])} · {ago(i['ts'])}</span></div><h2><a href="{esc(i['link'])}" target="_blank" rel="noopener">{esc(i['title'])}</a></h2><p>{esc(i['blurb'])}</p></article>''' for i in items)
    buttons = '<button class="on" data-f="All">All</button>' + "".join(f'<button data-f="{esc(t)}">{esc(t)}</button>' for t in CONFIG["teams"])
    scores_html = render_scores()
    gameday_html = render_gameday(CONFIG.get("radio", []))
    template = (ROOT / "template.html").read_text(encoding="utf-8")
    updated = datetime.now(timezone.utc).strftime("%b %d, %Y %H:%M UTC")
    originals = "".join(article_card(a) for a in articles) or '<p class="empty">Original reporting and commentary coming soon.</p>'
    return (template.replace("{{TITLE}}", esc(CONFIG["site_title"]))
        .replace("{{TAGLINE}}", esc(CONFIG["tagline"]))
        .replace("{{BUTTONS}}", buttons).replace("{{RADIO}}", render_radio())
        .replace("{{OFFICIAL_SOURCES}}", render_official_sources())
        .replace("{{SCORES}}", scores_html).replace("{{GAMEDAY}}", gameday_html)
        .replace("{{CARDS}}", cards or '<p class="empty">No headlines found right now. Check back soon.</p>')
        .replace("{{ORIGINALS}}", originals).replace("{{UPDATED}}", updated))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    (OUT / "assets").mkdir(exist_ok=True)
    (OUT / "assets" / "site.css").write_text((ROOT / "site.css").read_text(encoding="utf-8"), encoding="utf-8")
    if (ROOT / "admin").exists():
        shutil.copytree(ROOT / "admin", OUT / "admin", dirs_exist_ok=True)
    authors = load_authors()
    articles = load_articles(authors)
    items = fetch_all()
    (OUT / "index.html").write_text(render(items, articles), encoding="utf-8")
    write_article_pages(articles)
    print(f"Wrote {len(items)} aggregated stories and {len(articles)} original articles")
