"""Pull recent and upcoming Detroit games from ESPN's public (unofficial) JSON API."""
import html
import json
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TEAMS = [
    {"name": "Lions", "sport": "football", "league": "nfl", "abbr": "det"},
    {"name": "Tigers", "sport": "baseball", "league": "mlb", "abbr": "det"},
    {"name": "Pistons", "sport": "basketball", "league": "nba", "abbr": "det"},
    {"name": "Red Wings", "sport": "hockey", "league": "nhl", "abbr": "det"},
    {"name": "Michigan Football", "sport": "football", "league": "college-football", "abbr": "130"},
    {"name": "Michigan Basketball", "sport": "basketball", "league": "mens-college-basketball", "abbr": "130"},
    {"name": "MSU Football", "sport": "football", "league": "college-football", "abbr": "127"},
    {"name": "MSU Basketball", "sport": "basketball", "league": "mens-college-basketball", "abbr": "127"},
]
URL = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/teams/{abbr}/schedule"
ET = ZoneInfo("America/Detroit")


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "TheDetroitBeat/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)


def _score(competitor):
    s = competitor.get("score")
    if isinstance(s, dict):
        return s.get("displayValue") or str(s.get("value", ""))
    return str(s) if s is not None else ""


def _tv(comp):
    names = []
    for b in comp.get("broadcasts", []) or []:
        media = b.get("media") or {}
        n = media.get("shortName") or b.get("shortName") or ""
        if n and n not in names:
            names.append(n)
    return ", ".join(names)


_UPCOMING = []  # (team name, live-or-next game), filled while rendering the scoreboard


def _parse(event, team):
    comp = event["competitions"][0]
    status = comp["status"]["type"]
    sides = comp["competitors"]
    us = next(
        c for c in sides
        if c["team"].get("abbreviation", "").lower() == team["abbr"] or str(c["team"].get("id")) == team["abbr"]
    )
    them = next(c for c in sides if c is not us)
    when = datetime.fromisoformat(event["date"].replace("Z", "+00:00")).astimezone(ET)
    return {
        "team": team["name"],
        "opp": them["team"]["displayName"],
        "home": us.get("homeAway") == "home",
        "when": when,
        "state": status.get("state"),  # pre / in / post
        "detail": status.get("shortDetail", ""),
        "us": _score(us),
        "them": _score(them),
        "won": bool(us.get("winner")),
        "tv": _tv(comp),
    }


def fetch_team(team):
    data = _get(URL.format(**team))
    games = [_parse(e, team) for e in data.get("events", []) if e.get("competitions")]
    now = datetime.now(timezone.utc)
    done = [g for g in games if g["state"] == "post"]
    live = [g for g in games if g["state"] == "in"]
    nxt = [g for g in games if g["state"] == "pre" and g["when"] > now]
    return (
        live[0] if live else None,
        done[-1] if done else None,
        nxt[0] if nxt else None,
    )


# --- PWHL (Detroit Clutch) via the league's HockeyTech feed -----------------
PWHL_URL = (
    "https://lscluster.hockeytech.com/feed/?feed=modulekit&view=schedule"
    "&key=446521baf8c38984&client_code=pwhl&fmt=json&lang=en"
)


def _pick(g, *keys):
    for k in keys:
        if g.get(k):
            return str(g[k])
    return ""


def _side_text(g, side):
    return " ".join(
        _pick(g, f"{side}_team_{part}") for part in ("name", "city", "nickname", "code")
    ).lower()


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _pwhl_when(g):
    iso = _pick(g, "GameDateISO8601", "game_date_iso_8601")
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(_pick(g, "date_played") + "T00:00:00").replace(tzinfo=ET)
    except ValueError:
        return None


def pwhl_games():
    data = _get(PWHL_URL)
    schedule = data.get("SiteKit", {}).get("Schedule", []) if isinstance(data, dict) else []
    out = []
    for g in schedule:
        home_txt, away_txt = _side_text(g, "home"), _side_text(g, "visiting")
        is_home = "detroit" in home_txt or "clutch" in home_txt
        is_away = "detroit" in away_txt or "clutch" in away_txt
        if not (is_home or is_away):
            continue
        opp_side = "visiting" if is_home else "home"
        opp = _pick(g, f"{opp_side}_team_name") or " ".join(
            filter(None, [_pick(g, f"{opp_side}_team_city"), _pick(g, f"{opp_side}_team_nickname")])
        ) or "TBD"
        home_goals, away_goals = _int(g.get("home_goal_count")), _int(g.get("visiting_goal_count"))
        us, them = (home_goals, away_goals) if is_home else (away_goals, home_goals)
        status = _pick(g, "game_status", "status")
        final = str(g.get("final")) == "1" or status.lower().startswith("final")
        started = str(g.get("started")) == "1"
        out.append({
            "opp": opp, "home": is_home, "when": _pwhl_when(g), "final": final,
            "live": started and not final, "us": us, "them": them, "detail": status,
        })
    return out


def render_pwhl_row():
    try:
        games = pwhl_games()
    except Exception as exc:
        print(f"scores skip Detroit Clutch: {exc}")
        return ""
    now = datetime.now(timezone.utc)
    live = next((g for g in games if g["live"]), None)
    done = [g for g in games if g["final"] and g["when"]]
    last = done[-1] if done else None
    nxt = next((g for g in games if not g["final"] and not g["live"] and g["when"] and g["when"] > now), None)
    vs = lambda g: ("vs" if g["home"] else "at") + " " + html.escape(g["opp"])
    if (live or nxt) and (live or nxt).get("when"):
        _UPCOMING.append(("Detroit Clutch", live or nxt))
    parts = []
    if live:
        parts.append(
            f'<span class="live">LIVE</span> {vs(live)} {live["us"]}-{live["them"]}'
            f' <small>{html.escape(live["detail"])}</small>'
        )
    elif last and (now - last["when"]).days <= 14:
        res = "W" if last["us"] > last["them"] else "L"
        parts.append(f'<span class="{res.lower()}">{res}</span> {vs(last)} {last["us"]}-{last["them"]}')
    if nxt:
        parts.append(
            f'<small>Next: {vs(nxt)}, {nxt["when"].astimezone(ET).strftime("%a %b %-d, %-I:%M %p")} ET</small>'
        )
    if not parts:
        return ""
    return '<div class="score" data-keep="1"><b>Detroit Clutch</b><div>' + "<br>".join(parts) + "</div></div>"


def render_scores():
    rows = []
    for team in TEAMS:
        try:
            live, last, nxt = fetch_team(team)
        except Exception as exc:
            print(f"scores skip {team['name']}: {exc}")
            continue
        if live or nxt:
            _UPCOMING.append((team["name"], live or nxt))
        vs = lambda g: ("vs" if g["home"] else "at") + " " + html.escape(g["opp"])
        parts = []
        if live:
            parts.append(
                f'<span class="live">LIVE</span> {vs(live)} {live["us"]}-{live["them"]}'
                f' <small>{html.escape(live["detail"])}</small>'
            )
        elif last and (datetime.now(timezone.utc) - last["when"]).days <= 14:
            res = "W" if last["won"] else "L"
            parts.append(
                f'<span class="{res.lower()}">{res}</span> {vs(last)} {last["us"]}-{last["them"]}'
            )
        if nxt:
            parts.append(
                f'<small>Next: {vs(nxt)}, {nxt["when"].strftime("%a %b %-d, %-I:%M %p")} ET</small>'
            )
        if parts:
            rows.append(
                f'<div class="score"><b>{team["name"]}</b><div>' + "<br>".join(parts) + "</div></div>"
            )
    clutch = render_pwhl_row()
    if clutch:
        rows.append(clutch)
    if not rows:
        return ""
    return '<section class="scores" id="scores"><h3>Scoreboard</h3>' + "".join(rows) + "</section>"


def _day_label(when):
    today = datetime.now(ET).date()
    d = when.astimezone(ET).date()
    if d == today:
        return "Today"
    if (d - today).days == 1:
        return "Tomorrow"
    return when.astimezone(ET).strftime("%a %b %-d")


def render_gameday(radio):
    """Game Day tab: upcoming games in the next 7 days with where to watch/listen."""
    horizon = datetime.now(timezone.utc).timestamp() + 7 * 86400
    games = [
        (name, g) for name, g in _UPCOMING
        if g.get("when") and (g.get("live") or g.get("state") == "in" or g["when"].timestamp() < horizon)
    ]
    games.sort(key=lambda x: x[1]["when"])
    if not games:
        return '<p class="empty">No games on the schedule in the next 7 days.</p>'
    rows = []
    for name, g in games:
        live = g.get("live") or g.get("state") == "in"
        when = "LIVE" if live else _day_label(g["when"]) + ", " + g["when"].astimezone(ET).strftime("%-I:%M %p") + " ET"
        vs = ("vs" if g["home"] else "at") + " " + html.escape(g["opp"])
        tv = f'<span class="tv">TV: {html.escape(g["tv"])}</span>' if g.get("tv") else ""
        link = next((r for r in radio if name in r.get("teams", [])), None)
        btn = (
            f'<a class="radio-btn small" href="{html.escape(link["url"])}" target="_blank" rel="noopener">'
            f'{html.escape(link.get("gameday_label") or (link.get("verb", "Listen") + ": " + link["label"]))}</a>'
            if link else ""
        )
        tag = '<span class="live">LIVE</span> ' if live else ""
        rows.append(
            f'<div class="game"><div class="game-top"><b>{html.escape(name)}</b> {vs}</div>'
            f'<div class="game-meta">{tag}{html.escape(when) if not live else html.escape(g.get("detail", ""))} {tv}</div>{btn}</div>'
        )
    return "".join(rows)
