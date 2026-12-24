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
from html.parser import HTMLParser
from urllib.request import Request, urlopen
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
    ("Detroit Clutch", r"\bclutch\b|\bPWHL\b|detroit.*women.?s hockey|hilary knight|jesse compher|daryl watts|hannah bilka|shiann darkangelo|taylor girard|britta curl|sena catterall|gabby jones|kira juodikis|mk o.?brien|akane shiga|vanessa upson|olivia wallin|jessica adolfsson|sydney bard|cayla barnes|mia biotti|casey borgiel|mellissa channell|nina jobst|stephanie markowski|andrea br[aä]ndli|michelle pasiechnyk|alice philbert|manon rh[eé]aume|josh sciba|jimmy howard"),
    ("Michigan State", r"michigan state|\bspartans\b|\bMSU\b|tom izzo|sparty"),
    ("Western Michigan", r"western michigan|\bwm[u]?\b|\bbroncos\b"),
    ("Central Michigan", r"central michigan|\bcmu\b|\bchippewas\b"),
    ("Michigan", r"\bwolverines\b|\bu-?m\b|university of michigan|jim harbaugh|sherrone moore|dusty may"),
    ("Red Wings", r"red wings|dylan larkin|moritz seider|lucas raymond|alex debrincat|patrick kane|simon edvinsson|cam talbot"),
    ("Lions", r"\blions\b|jared goff|jahmyr gibbs|amon.?ra st\.? brown|aiden hutchinson|dan campbell|david montgomery|sam laporta|jameson williams|kerby joseph|jack campbell"),
    ("Tigers", r"\btigers\b|tarik skubal|riley greene|spencer torkelson|kerry carpenter|colt keith|max clark|jack flaherty|jake rogers|aj hinch"),
    ("Pistons", r"\bpistons\b|cade cunningham|jalen duren|grant williams|jaden ivey|ausar thompson|ron holland|tobias harris|detroit basketball"),
]


TEAM_TAG_CLASSES = {
    "lions": "team-lions", "detroit lions": "team-lions",
    "tigers": "team-tigers", "detroit tigers": "team-tigers",
    "pistons": "team-pistons", "detroit pistons": "team-pistons",
    "red wings": "team-red-wings", "detroit red wings": "team-red-wings",
    "detroit clutch": "team-clutch", "clutch": "team-clutch",
    "michigan": "team-michigan", "michigan football": "team-michigan", "michigan basketball": "team-michigan",
    "michigan state": "team-msu", "msu": "team-msu", "msu football": "team-msu", "msu basketball": "team-msu",
    "western michigan": "team-western", "central michigan": "team-central",
}


def team_tag_class(team):
    """Return a stable CSS class for team-colored category labels."""
    return TEAM_TAG_CLASSES.get(str(team or "").strip().lower(), "team-default")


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



class _PWHLNewsParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.entries = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            if "/news/" in href:
                self.current = {"link": href, "title": ""}

    def handle_data(self, data):
        if self.current is not None:
            self.current["title"] += " " + data

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            title = clean(self.current["title"], 180)
            link = self.current["link"]
            if title and link:
                if link.startswith("/"):
                    link = "https://www.thepwhl.com" + link
                match = re.search(r"/(20\d{2})/([a-z]+)/([0-3]?\d)/", link, re.I)
                published = None
                if match:
                    try:
                        published = time.strptime(
                            "{} {} {}".format(match.group(1), match.group(2), match.group(3)),
                            "%Y %B %d"
                        )
                    except ValueError:
                        pass
                self.entries.append({"title": title, "link": link, "published_parsed": published})
            self.current = None


def _fetch_pwhl_entries(url):
    request = Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; TheDetroitBeat/1.0; +https://thedetroitbeat.github.io/DetroitBeat/)"
    })
    with urlopen(request, timeout=20) as response:
        html_text = response.read().decode("utf-8", errors="replace")
        status = response.status
    parser = _PWHLNewsParser()
    parser.feed(html_text)
    terms = re.compile(
        r"detroit|clutch|hilary knight|jesse compher|daryl watts|hannah bilka|"
        r"shiann darkangelo|taylor girard|britta curl|sena catterall|gabby jones|"
        r"kira juodikis|mk o.?brien|akane shiga|vanessa upson|olivia wallin|"
        r"jessica adolfsson|sydney bard|cayla barnes|mia biotti|casey borgiel|"
        r"mellissa channell|nina jobst|stephanie markowski|andrea br[aä]ndli|"
        r"michelle pasiechnyk|alice philbert|manon rh[eé]aume|josh sciba|jimmy howard",
        re.I
    )
    return [entry for entry in parser.entries if terms.search(entry["title"])], status


def fetch_all():
    items, seen_links, seen_titles = [], set(), []
    source_counts, feed_counts, team_counts = {}, {}, {}
    # Cap both the publisher domain and individual feed. Multiple official
    # WMU sport feeds can contribute, without one feed dominating the wire.
    max_per_source = 24
    max_per_feed = 12
    max_per_team = 24

    for feed in CONFIG["feeds"]:
        # Give the brand-new Clutch a longer discovery window so founding-season
        # roster moves, signings, and early coverage remain visible between updates.
        feed_age_days = feed.get("max_age_days", 30 if feed["team"] == "Detroit Clutch" else CONFIG["max_age_days"])
        cutoff = time.time() - feed_age_days * 86400
        if "REPLACE_ME" in feed["url"]:
            continue
        host = _host(feed["url"])
        try:
            if feed.get("type") == "html":
                entries, status = _fetch_pwhl_entries(feed["url"])
                bozo = 0
            else:
                parsed = feedparser.parse(
                    feed["url"],
                    agent="Mozilla/5.0 (compatible; TheDetroitBeat/1.0; +https://thedetroitbeat.github.io/DetroitBeat/)",
                )
                entries = parsed.entries
                status = getattr(parsed, "status", None)
                bozo = getattr(parsed, "bozo", 0)
        except Exception as exc:
            print(f"FEED ERROR {feed['name']} ({host}): {exc}")
            continue

        if status or bozo:
            print(f"FEED CHECK {feed['name']} ({host}): HTTP {status or 'unknown'}, parse_warning={bool(bozo)}")
        entries_added = 0

        for e in entries:
            link, title = e.get("link"), clean(e.get("title"), 160)
            if not link or not title:
                continue
            struct = e.get("published_parsed") or e.get("updated_parsed")
            ts = time.mktime(struct) if struct else time.time()
            if ts < cutoff or link in seen_links:
                continue
            summary = e.get("summary", "")
            # Yahoo's broad feeds often mention a Michigan team only in passing.
            # Require the actual headline to identify a covered team.
            is_yahoo = feed["name"].startswith("Yahoo Sports")
            match_text = title if is_yahoo else title + " " + summary
            team = feed["team"] if feed["team"] != "Auto" else infer_team(match_text)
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
            team_limit = 36 if team == "Detroit Clutch" else max_per_team
            if team_counts.get(team, 0) >= team_limit:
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
            f"FEED {feed['name']} ({host}): fetched={len(entries)}, "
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
    buttons = []
    for r in links:
        logo = f'<img class="radio-logo" src="{esc(r["logo"])}" alt="{esc(r["label"])} logo" loading="lazy">' if r.get("logo") else ""
        buttons.append(f'<a class="radio-btn" href="{esc(r["url"])}" target="_blank" rel="noopener">{logo}<span class="radio-copy"><b>{esc(r["label"])}</b><small>{esc(r["sub"])}</small></span></a>')
    return f'<section class="radio"><h3>Michigan Sports Radio</h3>{"".join(buttons)}</section>'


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
                "excerpt": excerpt, "body": body, "author": author, "image": str(meta.get("image", meta.get("social_image", ""))).strip(), "path": path})
        except Exception as exc:
            print(f"Skipping article {path}: {exc}")
    articles.sort(key=lambda a: a["date"], reverse=True)
    return articles



def share_toolbar(title, url):
    url_q = quote(str(url), safe="")
    threads_q = quote(f"{title} {url}", safe="")
    return (
        f'<div class="share-tools" aria-label="Share this original work">'
        f'<span class="share-label">Share</span>'
        f'<a class="share-button share-icon facebook-share" href="https://www.facebook.com/sharer/sharer.php?u={url_q}" target="_blank" rel="noopener noreferrer" aria-label="Share on Facebook" title="Share on Facebook">'
        f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13.5 21v-8.2h2.8l.4-3.2h-3.2V7.5c0-.9.3-1.6 1.6-1.6h1.7V3.1c-.3 0-1.4-.1-2.6-.1-2.6 0-4.4 1.6-4.4 4.6v2H7v3.2h2.8V21h3.7z"/></svg></a>'
        f'<a class="share-button share-icon x-share" href="https://twitter.com/intent/tweet?text={threads_q}" target="_blank" rel="noopener noreferrer" aria-label="Share on X" title="Share on X">'
        f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.9 2H22l-6.8 7.8L23.2 22h-6.3l-5-7.1L5.7 22H2.5l7.3-8.4L1.9 2h6.5l4.5 6.6L18.9 2zm-1.1 18h1.7L7.4 3.9H5.6L17.8 20z"/></svg></a>'
        f'<a class="share-button share-icon threads-share" href="https://www.threads.net/intent/post?text={threads_q}" target="_blank" rel="noopener noreferrer" aria-label="Share on Threads" title="Share on Threads">'
        f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.1c-5.5 0-9.1 3.8-9.1 9.8 0 6.1 3.6 10 9.1 10 4.8 0 8.1-2.8 8.1-7 0-3.4-2.1-5.5-5.4-5.5-2.5 0-4.2 1.3-4.2 3.4 0 1.7 1.2 2.8 3 2.8 1.4 0 2.6-.7 3.2-1.9.1.4.2.8.2 1.3 0 2.4-1.8 3.9-4.8 3.9-3.8 0-6.2-2.7-6.2-7 0-4.4 2.3-6.9 6.2-6.9 2.7 0 4.5 1.2 5.3 3.5l2.1-.8C18.3 4 15.8 2.1 12 2.1zm1.4 11.4c-.4.8-1.1 1.3-1.9 1.3-.6 0-1-.3-1-.9 0-.8.7-1.3 1.9-1.3.4 0 .8 0 1.2.1l-.2.8z"/></svg></a>'
        f'<button class="share-button share-copy" type="button" data-copy-url="{esc(url)}">Copy link</button>'
        f'</div>'
    )


def share_script():
    return """<script>
document.addEventListener('click',function(event){
  var button=event.target.closest('[data-copy-url]');
  if(!button)return;
  var url=button.getAttribute('data-copy-url');
  function copied(){
    var old=button.textContent;button.textContent='Copied!';
    window.setTimeout(function(){button.textContent=old},1600);
  }
  if(navigator.clipboard&&window.isSecureContext){
    navigator.clipboard.writeText(url).then(copied).catch(function(){window.prompt('Copy this link:',url)});
  }else{window.prompt('Copy this link:',url)}
});
</script>"""


def article_card(article):
    article_url = f"https://thedetroitbeat.com/articles/{quote(article['slug'])}/"
    return f'''<article class="original-card">
      <div class="meta"><span class="tag team-tag {team_tag_class(article['team'])}">{esc(article['team'])}</span><span>{esc(article['category'])}</span></div>
      <h3><a href="articles/{quote(article['slug'])}/">{esc(article['title'])}</a></h3>
      <p>{esc(article['excerpt'])}</p>
      <div class="byline">By {esc(article['author'].get('name', 'The Detroit Beat Staff'))} · {esc(article['date'])}</div>
      {share_toolbar(article['title'], article_url)}
    </article>'''

def audio_original_card(episode):
    category = esc(episode.get("category", "The Daily Beat"))
    title = esc(episode["title"])
    description = esc(episode.get("description", ""))
    date = esc(episode.get("date", ""))
    author = esc(episode.get("author", "The Detroit Beat"))
    audio_file = quote(episode["file"])
    audio_url = f"https://thedetroitbeat.com/audio/#{slugify(episode['title'])}"
    return (
        f'<article class="original-card audio-original-card">'
        f'<div class="meta"><span class="tag">{category}</span><span>Audio · {date}</span></div>'
        f'<h3><a href="audio/">{title}</a></h3>'
        f'<p>{description}</p>'
        f'<audio controls preload="none" style="display:block;width:100%;margin-top:12px" src="audio/episodes/{audio_file}">Your browser does not support audio playback.</audio>'
        f'<div class="byline">By {author}</div>'
        f'{share_toolbar(episode["title"], audio_url)}</article>'
    )


def write_article_pages(articles):
    for article in articles:
        folder = OUT / "articles" / article["slug"]
        folder.mkdir(parents=True, exist_ok=True)
        author = article["author"]
        article_url = f"https://thedetroitbeat.com/articles/{quote(article['slug'])}/"
        # Use the wide site masthead for social previews; article photos can be portrait-oriented and get badly cropped by social platforms.
        image_url = "https://thedetroitbeat.com/detroit-beat-header.jpg?v=2"
        page = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(article['title'])} | The Detroit Beat</title><meta name="description" content="{esc(article['excerpt'])}">
<link rel="canonical" href="{article_url}">
<meta property="og:type" content="article"><meta property="og:site_name" content="The Detroit Beat"><meta property="og:title" content="{esc(article['title'])}"><meta property="og:description" content="{esc(article['excerpt'])}"><meta property="og:url" content="{article_url}"><meta property="og:image" content="{esc(image_url)}">
<meta property="article:published_time" content="{esc(article['date'])}"><meta property="article:author" content="{esc(author.get('name', 'The Detroit Beat Staff'))}">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{esc(article['title'])}"><meta name="twitter:description" content="{esc(article['excerpt'])}"><meta name="twitter:image" content="{esc(image_url)}">
<link rel="stylesheet" href="../../assets/site.css"></head><body><header class="site-header"><a class="brand" href="../../">THE DETROIT BEAT</a><div class="tagline">MICHIGAN SPORTS. ALL DAY. EVERY DAY.</div></header>
<main class="article-wrap"><a class="back-link" href="../../">← Back to The Detroit Beat</a><div class="article-kicker team-tag {team_tag_class(article['team'])}">{esc(article['team'])} / {esc(article['category'])}</div><h1>{esc(article['title'])}</h1><p class="article-byline">By {esc(author.get('name', 'The Detroit Beat Staff'))} · {esc(article['date'])}</p>
{share_toolbar(article['title'], article_url)}
<article class="article-body">{article['body']}</article>
<section class="author-box"><b>{esc(author.get('name', 'The Detroit Beat Staff'))}</b><p>{esc(author.get('bio', ''))}</p></section></main><footer class="site-footer">The Detroit Beat · Michigan sports, from every angle. · <a href="../../advertise/">Advertise &amp; Sponsor</a> · TheDetroitBeat is powered by Strohs Beer, Koegel Hot Dogs and Better Made potato chips.</footer>{share_script()}</body></html>'''
        (folder / "index.html").write_text(page, encoding="utf-8")



def load_audio_episodes():
    path = ROOT / "content" / "audio.json"
    if not path.exists():        return []
    try:
        episodes = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(episodes, list):
            raise ValueError("content/audio.json must contain a JSON list")
        valid = []
        for episode in episodes:
            if not isinstance(episode, dict) or not episode.get("title") or not episode.get("file"):
                continue
            filename = Path(str(episode["file"])).name
            if filename != str(episode["file"]) or not filename.lower().endswith((".mp3", ".m4a", ".ogg", ".wav")):
                continue
            valid.append({**episode, "file": filename})
        return sorted(valid, key=lambda e: str(e.get("date", "")), reverse=True)
    except (json.JSONDecodeError, OSError, ValueError) as exc:
        print(f"Could not load audio episodes: {exc}")
        return []


def write_audio_page():
    episodes = load_audio_episodes()
    cards = []
    for episode in episodes:
        category = esc(episode.get("category", "The Daily Beat"))
        title = esc(episode["title"])
        description = esc(episode.get("description", ""))
        date = esc(episode.get("date", ""))
        author = esc(episode.get("author", "The Detroit Beat"))
        audio_file = quote(episode["file"])
        audio_slug = slugify(episode["title"])
        audio_url = f"https://thedetroitbeat.com/audio/#{audio_slug}"
        cards.append(
            f'<article class="original-card audio-card" id="{audio_slug}"><div class="meta"><span class="tag">{category}</span><span>{date}</span></div>'
            f'<h2>{title}</h2><p>{description}</p><audio controls preload="none" src="episodes/{audio_file}">Your browser does not support audio playback.</audio>'
            f'<div class="byline">{author}</div>'
            f'{share_toolbar(episode["title"], audio_url)}</article>'
        )
    archive = "".join(cards) or '<div class="audio-empty"><h2>First reports coming soon</h2><p>We are getting the microphones ready. Check back for quick Detroit sports updates, team reports, interviews, and original commentary.</p></div>'
    page = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audio | The Detroit Beat</title><meta name="description" content="Listen to Detroit sports updates, team reports, interviews, and original commentary from The Detroit Beat.">
<link rel="canonical" href="https://thedetroitbeat.com/audio/"><meta property="og:type" content="website"><meta property="og:site_name" content="The Detroit Beat"><meta property="og:title" content="The Detroit Beat Audio"><meta property="og:description" content="Original Detroit sports updates, team reports, interviews, and commentary."><meta property="og:url" content="https://thedetroitbeat.com/audio/"><meta property="og:image" content="https://thedetroitbeat.com/detroit-beat-header.jpg?v=2"><meta property="og:image:alt" content="The Detroit Beat masthead"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="https://thedetroitbeat.com/detroit-beat-header.jpg?v=2">
<link rel="stylesheet" href="../assets/site.css?v=audio-banner-2">
<style>
.audio-intro{{background:var(--navy);color:#fff;border-left:5px solid var(--red);padding:20px;border-radius:8px;margin:18px 0 24px}}
.audio-title{{display:flex;align-items:center;gap:15px;margin:0 0 8px}}\n.audio-radio{{width:76px;height:58px;flex:none;filter:drop-shadow(0 2px 2px rgba(0,0,0,.25))}}\n.audio-intro h1{{margin:0;font-size:clamp(1.8rem,5vw,2.5rem);line-height:1.1}}\n@media(max-width:420px){{.audio-radio{{width:60px;height:46px}}.audio-title{{gap:11px}}}}
.audio-intro p{{margin:0;color:#c7d0df;max-width:700px}}
.audio-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:12px}}
.audio-card h2{{font-size:1.15rem;margin:10px 0 5px}}
.audio-card audio{{display:block;width:100%;margin-top:14px}}
.audio-empty{{background:var(--card);border:1px solid var(--line);border-radius:9px;padding:22px}}
.audio-empty h2{{margin:0 0 6px;font-size:1.1rem}}
.audio-empty p{{margin:0;color:var(--muted)}}
.audio-types{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;margin:18px 0 28px}}
.audio-type{{background:var(--card);border:1px solid var(--line);border-radius:9px;padding:14px}}
.audio-type b{{display:block;margin-bottom:4px}}
.audio-type p{{margin:0;color:var(--muted);font-size:.88rem}}
</style></head><body>
<header class="site-header"><a class="brand" href="../">THE DETROIT BEAT</a><div class="tagline">MICHIGAN SPORTS. ALL DAY. EVERY DAY.</div></header>
<nav class="mast-nav"><a href="../">Home</a><a href="../#originals">Originals</a><a href="../#headlines">Headlines</a><a href="../#scores">Scoreboard</a><a href="./">Audio</a><a href="../admin/">Newsroom</a></nav>
<main class="wrap"><section class="audio-intro"><div class="audio-title"><svg class="audio-radio" viewBox="0 0 100 72" role="img" aria-label="Vintage tabletop radio" xmlns="http://www.w3.org/2000/svg"><path d="M17 18L77 3" stroke="#e7b64a" stroke-width="3" stroke-linecap="round"/><rect x="7" y="19" width="86" height="48" rx="7" fill="#c82032" stroke="#e7b64a" stroke-width="2.5"/><rect x="13" y="25" width="42" height="34" rx="3" fill="#101b31" stroke="#e7b64a" stroke-width="1.5"/><path d="M18 31H50M18 35H50" stroke="#c7d0df" stroke-width="1.5" opacity=".8"/><circle cx="34" cy="47" r="8" fill="#172234" stroke="#e7b64a" stroke-width="2"/><circle cx="34" cy="47" r="2" fill="#e7b64a"/><circle cx="72" cy="36" r="9" fill="#101b31" stroke="#e7b64a" stroke-width="2"/><circle cx="72" cy="36" r="3" fill="#e7b64a"/><circle cx="72" cy="54" r="3" fill="#e7b64a"/><path d="M15 67V70M85 67V70" stroke="#e7b64a" stroke-width="3" stroke-linecap="round"/></svg><h1>The Detroit Beat Audio</h1></div><p>Detroit sports, in your ears. Quick updates, team reports, interviews, and commentary from around Michigan.</p></section>
<div class="audio-types"><section class="audio-type"><b>Daily Update</b><p>A quick narrated rundown of the latest Detroit sports headlines.</p></section><section class="audio-type"><b>Team Reports</b><p>Short updates focused on the teams and programs you follow.</p></section><section class="audio-type"><b>The Daily Beat</b><p>Original commentary, interviews, reactions, and special reports.</p></section></div>
<div class="section-heading"><h2>Latest audio</h2><span>New episodes will appear here</span></div><section class="audio-grid">{archive}</section></main>
<footer class="site-footer">The Detroit Beat · Michigan sports, from every angle. · <a href="../advertise/">Advertise &amp; Sponsor</a> · TheDetroitBeat is powered by Strohs Beer, Koegel Hot Dogs and Better Made potato chips.</footer>{share_script()}</body></html>'''
    folder = OUT / "audio"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(page, encoding="utf-8")
    source_audio = ROOT / "content" / "audio" / "episodes"
    if source_audio.exists():
        shutil.copytree(source_audio, folder / "episodes", dirs_exist_ok=True)
    print(f"Wrote audio page with {len(episodes)} published episodes")



def write_advertise_page():
    page = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Advertise &amp; Sponsor | The Detroit Beat</title><meta name="description" content="Explore advertising, sponsorship, and partnership opportunities with The Detroit Beat.">
<link rel="stylesheet" href="../assets/site.css">
<style>
.advertise-intro{background:var(--navy);color:#fff;border-left:5px solid var(--red);padding:22px;border-radius:8px;margin:22px 0 26px}
.advertise-intro h1{font-size:clamp(1.8rem,5vw,2.5rem);line-height:1.1;margin:0 0 10px}
.advertise-intro p{color:#d1d8e3;max-width:780px;margin:0;font-size:1rem;line-height:1.65}
.opportunity-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:12px;margin:18px 0 30px}
.opportunity-card{background:var(--card);border:1px solid var(--line);border-top:4px solid var(--gold);border-radius:8px;padding:18px}
.opportunity-card h2{font-size:1.12rem;margin:0 0 8px}
.opportunity-card p{color:var(--muted);margin:0;line-height:1.6}
.advertise-note{background:var(--navy);color:#fff;border-radius:8px;padding:18px 20px;margin:24px 0}
.advertise-note h2{font-size:1.15rem;margin:0 0 7px}
.advertise-note p{color:#d1d8e3;margin:0;line-height:1.65}
.advertise-contact{padding:8px 0 34px}
.advertise-contact h2{font-size:1.25rem;margin-bottom:6px}
.advertise-contact p{color:var(--muted);max-width:760px}
</style></head><body>
<header class="site-header"><a class="brand" href="../">THE DETROIT BEAT</a><div class="tagline">MICHIGAN SPORTS. ALL DAY. EVERY DAY.</div></header>
<nav class="mast-nav"><a href="../">Home</a><a href="../#originals">Originals</a><a href="../#headlines">Headlines</a><a href="../#scores">Scoreboard</a><a href="../audio/">Audio</a><a href="../letters/">Letters to the Editor</a><a href="../advertise/">Advertise</a><a href="../admin/">Newsroom</a></nav>
<main class="wrap">
<section class="advertise-intro"><h1>Advertise &amp; Sponsor The Detroit Beat</h1><p>Connect your business or organization with an independent Michigan sports publication. The Detroit Beat welcomes partnerships that support local sports coverage and bring value to the communities and fans we serve.</p></section>
<div class="section-heading"><h2>Ways to partner with us</h2><span>Advertising and sponsorship opportunities</span></div>
<section class="opportunity-grid">
<article class="opportunity-card"><h2>Website Advertising</h2><p>Promote your business through advertising placements on The Detroit Beat website, helping introduce your brand to readers following Detroit and Michigan sports.</p></article>
<article class="opportunity-card"><h2>Team &amp; Section Sponsorships</h2><p>Support coverage of a favorite team, sport, or recurring feature. Sponsorship recognition can be associated with the coverage your customers and fellow fans care about.</p></article>
<article class="opportunity-card"><h2>Audio Sponsorships</h2><p>Partner with The Detroit Beat Audio through sponsor acknowledgements connected to daily updates, team reports, interviews, and special features.</p></article>
<article class="opportunity-card"><h2>Sponsored Features</h2><p>Work with us on clearly identified sponsored content or business features that introduce your organization to our readers while keeping advertising distinct from independent reporting.</p></article>
<article class="opportunity-card"><h2>Community Partnerships</h2><p>Explore collaborations around Michigan sports, local organizations, community events, and initiatives that bring fans and businesses together.</p></article>
</section>
<section class="advertise-note"><h2>Let’s grow together</h2><p>The Detroit Beat is building its audience one reader and listener at a time. We want to grow alongside the businesses and organizations that believe in Michigan sports and the communities around them. As more fans discover our reporting, features, and audio coverage, our partnerships can grow with us. Whether you are an established local business or a new organization looking to connect with sports fans, we welcome a conversation about building a relationship that can develop over time.</p></section>
<section class="advertise-note"><h2>Our commitment to readers</h2><p>Partnerships help support independent sports coverage, but they do not buy editorial control. Sponsored material is identified, and advertisers do not determine our reporting, opinions, or coverage decisions.</p></section>
<section class="advertise-contact"><h2>Let's talk</h2><p>Every business and partnership is different. If you're interested in advertising, sponsoring a feature, or exploring a collaboration with The Detroit Beat, get in touch and let's talk about an opportunity that makes sense.</p><p><strong>The Detroit Beat</strong><br>Michigan sports. All day. Every day.</p></section>
</main>
<footer class="site-footer">The Detroit Beat · Michigan sports, from every angle. · <a href="./">Advertise &amp; Sponsor</a> · TheDetroitBeat is powered by Strohs Beer, Koegel Hot Dogs and Better Made potato chips.</footer>
</body></html>'''
    folder = OUT / "advertise"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(page, encoding="utf-8")
    print("Wrote Advertise & Sponsor page")



def render(items, articles):
    cards = "\n".join(f'''<article class="card" data-team="{esc(i['team'])}"><div class="meta"><span class="tag team-tag {team_tag_class(i['team'])}">{esc(i['team'])}</span><span>{esc(i['source'])} · {ago(i['ts'])}</span></div><h2><a href="{esc(i['link'])}" target="_blank" rel="noopener">{esc(i['title'])}</a></h2><p>{esc(i['blurb'])}</p></article>''' for i in items)
    buttons = '<button class="on" data-f="All">All</button>' + "".join(f'<button class="filter-team {team_tag_class(t)}" data-f="{esc(t)}">{esc(t)}</button>' for t in CONFIG["teams"])
    scores_html = render_scores()
    gameday_html = render_gameday(CONFIG.get("radio", []))
    template = (ROOT / "template.html").read_text(encoding="utf-8")
    updated = datetime.now(timezone.utc).strftime("%b %d, %Y %H:%M UTC")
    original_items = [(str(a.get("date", "")), article_card(a)) for a in articles]
    original_items.extend((str(e.get("date", "")), audio_original_card(e)) for e in load_audio_episodes())
    originals = "".join(card for _, card in sorted(original_items, key=lambda item: item[0], reverse=True)) or '<p class="empty">Original reporting and commentary coming soon.</p>'
    return (template.replace("{{TITLE}}", esc(CONFIG["site_title"]))
        .replace("{{TAGLINE}}", esc(CONFIG["tagline"]))
        .replace("{{BUTTONS}}", buttons).replace("{{RADIO}}", render_radio())
        .replace("{{OFFICIAL_SOURCES}}", render_official_sources())
        .replace("{{SCORES}}", scores_html).replace("{{GAMEDAY}}", gameday_html)
        .replace("{{CARDS}}", cards or '<p class="empty">No headlines found right now. Check back soon.</p>')
        .replace("{{ORIGINALS}}", originals).replace("{{UPDATED}}", updated)
        .replace("{{SHARE_SCRIPT}}", share_script()))


def write_letters_page():
    page = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Letters to the Editor | The Detroit Beat</title><meta name="description" content="Have something to say about Detroit and Michigan sports? Send The Detroit Beat a letter to the editor.">
<link rel="stylesheet" href="../assets/site.css">
<style>
.letters-intro{background:var(--navy);color:#fff;border-left:5px solid var(--red);padding:22px;border-radius:8px;margin:22px 0 24px}
.letters-intro h1{font-size:clamp(1.8rem,5vw,2.5rem);line-height:1.1;margin:0 0 10px}
.letters-intro p{color:#d1d8e3;max-width:780px;margin:0;line-height:1.65}
.letter-form{max-width:760px;background:var(--card);border:1px solid var(--line);border-radius:9px;padding:clamp(16px,4vw,26px);margin:18px 0 28px}
.letter-form label{display:block;font-weight:800;margin:15px 0 6px}
.letter-form input,.letter-form select,.letter-form textarea{display:block;width:100%;font:inherit;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:11px 12px}
.letter-form textarea{min-height:210px;resize:vertical}
.letter-form .consent{display:flex;align-items:flex-start;gap:10px;font-weight:500;line-height:1.45;margin:18px 0}
.letter-form .consent input{width:auto;margin-top:5px;flex:none}
.letter-form button{background:var(--red);color:white;border:0;border-radius:6px;padding:12px 20px;font:inherit;font-weight:850;cursor:pointer}
.letter-form button:hover{filter:brightness(1.08)}
.letters-note{color:var(--muted);font-size:.88rem;max-width:760px}
.letter-thanks{background:var(--card);border:1px solid var(--line);border-radius:9px;padding:24px;margin:24px 0}
.letter-thanks h1{margin-top:0}
</style></head><body>
<header class="site-header"><a class="brand" href="../">THE DETROIT BEAT</a><div class="tagline">MICHIGAN SPORTS. ALL DAY. EVERY DAY.</div></header>
<nav class="mast-nav"><a href="../">Home</a><a href="../#originals">Originals</a><a href="../#headlines">Headlines</a><a href="../#scores">Scoreboard</a><a href="../audio/">Audio</a><a href="./">Letters to the Editor</a><a href="../advertise/">Advertise</a><a href="../admin/">Newsroom</a></nav>
<main class="wrap">
<section class="letters-intro"><h1>Letters to the Editor</h1><p>Got something to say about Detroit sports? We want to hear it. Celebrate a big win, question a coaching decision, sound off about your favorite team, or share what Michigan sports means to you. This is your space to join the conversation.</p></section>
<div class="section-heading"><h2>Have your say</h2><span>Send a letter to The Detroit Beat</span></div>
<form class="letter-form" action="https://formsubmit.co/bwbdennis@gmail.com" method="POST">
<input type="hidden" name="_subject" value="New Letter to the Editor - The Detroit Beat">
<input type="hidden" name="_template" value="table">
<input type="hidden" name="_next" value="https://thedetroitbeat.com/letters/thanks.html">
<input type="text" name="_honey" style="display:none" tabindex="-1" autocomplete="off" aria-hidden="true">
<label for="letter-name">Your name</label><input id="letter-name" name="Name" type="text" maxlength="100" autocomplete="name" required>
<label for="letter-email">Email address</label><input id="letter-email" name="email" type="email" maxlength="160" autocomplete="email" required><p class="letters-note">Your email address is for editorial follow-up only. It will not be published.</p>
<label for="letter-topic">Team or topic</label><select id="letter-topic" name="Team or topic" required><option value="">Choose a team or topic</option><option>Detroit Lions</option><option>Detroit Tigers</option><option>Detroit Red Wings</option><option>Detroit Pistons</option><option>Detroit Clutch</option><option>Michigan Wolverines</option><option>Michigan State Spartans</option><option>Western Michigan</option><option>Central Michigan</option><option>Other Michigan sports</option></select>
<label for="letter-subject">Subject</label><input id="letter-subject" name="Subject" type="text" maxlength="140" required>
<label for="letter-body">Your letter</label><textarea id="letter-body" name="Letter" minlength="30" maxlength="10000" required placeholder="Tell us what’s on your mind..."></textarea>
<label class="consent"><input type="checkbox" name="Publication permission" value="I agree" required><span>I understand my letter will be reviewed before publication. I give The Detroit Beat permission to publish it and to make reasonable edits for length, spelling, and clarity. I understand publication is not guaranteed.</span></label>
<button type="submit">Submit your letter</button>
</form>
<p class="letters-note">All submissions are reviewed by the editorial team and are not published automatically. We may decline letters containing threats, hate speech, personal attacks, private information, or material unrelated to the conversation. We may contact you using the email address provided to verify a submission or request clarification.</p>
</main>
<footer class="site-footer">The Detroit Beat · Michigan sports, from every angle. · <a href="../advertise/">Advertise &amp; Sponsor</a> · TheDetroitBeat is powered by Strohs Beer, Koegel Hot Dogs and Better Made potato chips.</footer>
</body></html>'''
    folder = OUT / "letters"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(page, encoding="utf-8")
    thanks = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Thank You | The Detroit Beat</title><link rel="stylesheet" href="../assets/site.css"></head><body><header class="site-header"><a class="brand" href="../">THE DETROIT BEAT</a><div class="tagline">MICHIGAN SPORTS. ALL DAY. EVERY DAY.</div></header><main class="wrap"><section class="letter-thanks"><h1>Thanks for speaking up.</h1><p>Your letter has been submitted to The Detroit Beat for editorial review. We appreciate you being part of the conversation.</p><p><a href="../">Back to The Detroit Beat</a></p></section></main></body></html>'''
    (folder / "thanks.html").write_text(thanks, encoding="utf-8")
    print("Wrote Letters to the Editor page")


def write_standings_page():
    page = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Standings | The Detroit Beat</title><meta name="description" content="Current MLB, NFL, NBA, and NHL standings, updated automatically.">
<link rel="stylesheet" href="../assets/site.css?v=standings-1">
</head><body>
<header class="site-header"><a class="brand" href="../">THE DETROIT BEAT</a><div class="tagline">MICHIGAN SPORTS. ALL DAY. EVERY DAY.</div></header>
<nav class="mast-nav"><a href="../">Home</a><a href="../#originals">Originals</a><a href="../#headlines">Headlines</a><a href="../#scores">Scoreboard</a><a href="./">Standings</a><a href="../audio/">Audio</a><a href="../letters/">Letters to the Editor</a><a href="../advertise/">Advertise</a><a href="../admin/">Newsroom</a></nav>
<main class="wrap standings-wrap">
<section class="standings-intro"><h1>League Standings</h1><p>Follow the race across the four major leagues. Division and conference standings are updated automatically from ESPN data.</p></section>
<div class="standings-switch" role="tablist" aria-label="Choose league">
<button class="on" type="button" data-league="mlb">MLB</button><button type="button" data-league="nfl">NFL</button><button type="button" data-league="nba">NBA</button><button type="button" data-league="nhl">NHL</button>
</div>
<div class="standings-status" id="standings-status" aria-live="polite">Loading league standings…</div>
<section id="standings-content" class="standings-content"></section>
<p class="standings-source">Standings data provided by ESPN. Records and rankings may change as games are completed.</p>
</main>
<footer class="site-footer">The Detroit Beat · Michigan sports, from every angle. · <a href="../letters/">Letters to the Editor</a> · <a href="../advertise/">Advertise &amp; Sponsor</a> · TheDetroitBeat is powered by Strohs Beer, Koegel Hot Dogs and Better Made potato chips.</footer>
<script src="../assets/standings.js?v=3" defer></script>
</body></html>'''
    folder = OUT / "standings"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(page, encoding="utf-8")
    print("Wrote live league standings page")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    (OUT / "assets").mkdir(exist_ok=True)
    (OUT / "assets" / "site.css").write_text((ROOT / "site.css").read_text(encoding="utf-8"), encoding="utf-8")
    standings_js = ROOT / "assets" / "standings.js"
    if standings_js.exists():
        shutil.copy2(standings_js, OUT / "assets" / "standings.js")
    if (ROOT / "admin").exists():
        shutil.copytree(ROOT / "admin", OUT / "admin", dirs_exist_ok=True)
    authors = load_authors()
    articles = load_articles(authors)
    items = fetch_all()
    (OUT / "index.html").write_text(render(items, articles), encoding="utf-8")
    write_article_pages(articles)
    write_audio_page()
    write_advertise_page()
    write_letters_page()
    write_standings_page()
    print(f"Wrote {len(items)} aggregated stories and {len(articles)} original articles")

# Rebuild trigger: publish latest team-colored labels.