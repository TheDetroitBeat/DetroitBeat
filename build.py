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
    ("Detroit Clutch", r"\bclutch\b|\bPWHL\b|detroit.*women.?s hockey"),
    ("Michigan State", r"michigan state|\bspartans\b|\bMSU\b|tom izzo|sparty"),
    ("Western Michigan", r"western michigan|\bwm[u]?\b|\bbroncos\b"),
    ("Central Michigan", r"central michigan|\bcmu\b|\bchippewas\b"),
    ("Michigan", r"\bwolverines\b|\bu-?m\b|university of michigan|jim harbaugh|sherrone moore|dusty may"),
    ("Red Wings", r"red wings|dylan larkin|moritz seider|lucas raymond|alex debrincat|patrick kane|simon edvinsson|cam talbot"),
    ("Lions", r"\blions\b|jared goff|jahmyr gibbs|amon.?ra st\.? brown|aiden hutchinson|dan campbell|david montgomery|sam laporta|jameson williams|kerby joseph|jack campbell"),
    ("Tigers", r"\btigers\b|tarik skubal|riley greene|spencer torkelson|kerry carpenter|colt keith|max clark|jack flaherty|jake rogers|aj hinch"),
    ("Pistons", r"\bpistons\b|cade cunningham|jalen duren|grant williams|jaden ivey|ausar thompson|ron holland|tobias harris|detroit basketball"),
]


def infer_team(text):
    for team, pattern in TEAM_PATTERNS:
        if re.search(pattern, text, re.I):
            return team
    return "Local"


def _host(url):
    from urllib.parse import urlparse
    return urlparse(url).netloc.lower().removeprefix("www.")


def _is_relevant_auto(team, title, summary):
    """Keep broad auto-tagged feeds focused on the Michigan teams we cover."""
    return team != "Local"


def _near_duplicate(title, team, seen):
    from difflib import SequenceMatcher
    candidate = norm_title(title)
    for old_title, old_team in seen:
        if team == old_team and SequenceMatcher(None, candidate, old_title).ratio() >= 0.88:
            return True
    return False


def fetch_all():
    cutoff = time.time() - CONFIG["max_age_days"] * 86400
    items, seen_links, seen_titles = [], set(), []
    source_counts, feed_counts, team_counts = {}, {}, {}
    # Cap both the publisher domain and individual feed. Multiple official
    # WMU sport feeds can contribute, without one feed dominating the wire.
    max_per_source = 18
    max_per_feed = 8
    max_per_team = 24

    for feed in CONFIG["feeds"]:
        if "REPLACE_ME" in feed["url"]:
            continue
        host = _host(feed["url"])
        try:
            parsed = feedparser.parse(
                feed["url"],
                agent="Mozilla/5.0 (compatible; TheDetroitBeat/1.0; +https://thedetroitbeat.github.io/DetroitBeat/)",
            )
        except Exception as exc:
            print(f"FEED ERROR {feed['name']} ({host}): {exc}")
            continue

        status = getattr(parsed, "status", None)
        bozo = getattr(parsed, "bozo", 0)
        if status or bozo:
            print(f"FEED CHECK {feed['name']} ({host}): HTTP {status or 'unknown'}, parse_warning={bool(bozo)}")
        entries_added = 0

        for e in parsed.entries:
            link, title = e.get("link"), clean(e.get("title"), 160)
            if not link or not title:
                continue
            struct = e.get("published_parsed") or e.get("updated_parsed")
            ts = time.mktime(struct) if struct else time.time()
            if ts < cutoff or link in seen_links:
                continue

            summary = e.get("summary", "")
            team = feed["team"] if feed["team"] != "Auto" else infer_team(title + " " + summary)
            if feed["team"] == "Auto" and not _is_relevant_auto(team, title, summary):
                continue

            key = norm_title(title)
            if any(key == old_title or _near_duplicate(title, team, [(old_title, old_team)])
                   for old_title, old_team in seen_titles):
                continue
            feed_key = (host, feed["name"])
            if source_counts.get(host, 0) >= max_per_source:
                continue
            if feed_counts.get(feed_key, 0) >= max_per_feed:
                continue
            if team_counts.get(team, 0) >= max_per_team:
                continue

            seen_links.add(link)
            seen_titles.append((key, team))
            source_counts[host] = source_counts.get(host, 0) + 1
            feed_counts[feed_key] = feed_counts.get(feed_key, 0) + 1
            team_counts[team] = team_counts.get(team, 0) + 1
            items.append({
                "title": title, "link": link, "source": feed["name"],
                "team": team, "ts": ts, "blurb": clean(summary)
            })
            entries_added += 1

        print(
            f"FEED {feed['name']} ({host}): fetched={len(parsed.entries)}, "
            f"kept={entries_added}, HTTP={status or 'n/a'}, parse_warning={bool(bozo)}"
        )

    items.sort(key=lambda i: i["ts"], reverse=True)
    print("NEWS WIRE BALANCE: " + ", ".join(
        f"{team}={count}" for team, count in sorted(team_counts.items())
    ))
    print("NEWS WIRE SOURCES: " + ", ".join(
        f"{host}={count}" for host, count in sorted(source_counts.items())
    ))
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
