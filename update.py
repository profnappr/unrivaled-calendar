"""Rebuild unrivaled.ics, teams/*.ics and reminders/*.ics from the official Unrivaled schedule page.

Works for any season: whatever nights the page lists are used, and last season is
dropped once a new schedule is out.

Usage: python update.py [saved_page.html]
Past games are kept from events.json. Exit 1 = nothing changed because the page
looked wrong. Exit 2 = updated, but some nights could not be read (old info kept).
"""
import html, json, re, sys, urllib.parse, urllib.request
from itertools import combinations
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

URL = "https://www.unrivaled.basketball/schedule"
WATCH = "https://www.hbomax.com/sports/unrivaled"
HERE = Path(__file__).parent
STATE, ICS = HERE / "events.json", HERE / "unrivaled.ics"
FIRST_ICS = HERE / "unrivaled-2027.ics"  # the original link: same content, kept for early subscribers
# r/Unrivaled's posts tagged "Game Thread", newest first. Threads are only posted on game day.
REDDIT = "https://www.reddit.com/r/Unrivaled/new/?f=flair_name%3A%22Game%20Thread%22"
TEAM_DIR = HERE / "teams"
PLAYERS_URL, PLAYERS = "https://www.unrivaled.basketball/players", HERE / "players.json"
REMIND_DIR = HERE / "reminders"  # same calendars with a 30-minute alert, for Apple
ET = ZoneInfo("America/New_York")
ZONES = {"E": ET, "C": ZoneInfo("America/Chicago"), "M": ZoneInfo("America/Denver"),
         "P": ZoneInfo("America/Los_Angeles")}
TEAMS = "Phantom|Mist|Vinyl|Breeze|Rose|Lunar Owls|Hive|Laces"
TIME = r"\d{1,2}:\d\d [AP]M"
ZONE = r"[ECMP][SD]?T|AK[SD]?T|HS?T|UTC|GMT"
# The page shows the time in the visitor's own zone (guessed from their location),
# then the arena's time only when that is different. The arena's time is the one to trust.
TIP = re.compile(rf"(?<=\|)({TIME})\|(?:(?:{ZONE})\|)?(?:({TIME}) ([ECMP])[SD]?T\|)?")
ICONS = {"Phantom": "👻", "Mist": "🌫️", "Vinyl": "💿", "Breeze": "🌴",
         "Rose": "🌹", "Lunar Owls": "🦉", "Hive": "🐝", "Laces": "👟"}
ROUNDS = {"2027-02-18": "Round 1", "2027-02-19": "Round 2 & Quarterfinals", "2027-02-20": "Semifinals & Final"}


def text_of(raw):
    raw = re.sub(r"<(script|style)\b.*?</\1>", "", raw, flags=re.S)
    raw = re.sub(r"<[^>]+>", "|", raw)
    raw = html.unescape(raw).replace("\xa0", " ").replace("\u202f", " ")
    return "|" + re.sub(r"[|\s]*\|[|\s]*", "|", raw).strip("| \n") + "|"


def threads(title):
    """Reddit link for a game: threads naming both teams, newest first (index.html builds the same link).
    No date in the search, so before game day it still finds the teams' earlier meetings."""
    teams = re.findall(TEAMS, title)
    if len(teams) != 2:
        return REDDIT
    words = 'flair:"Game Thread" ' + " ".join(f'title:"{t}"' for t in teams)
    return "https://www.reddit.com/r/Unrivaled/search/?q=" + urllib.parse.quote(words, safe="") + "&restrict_sr=1&sort=new"


def networks(raw):
    """Channel logos, as {session number: "TNT · truTV · HBO Max"} (0 = whole night)."""
    parts = re.split(r">Session (\d)<", raw)
    found = {0: parts[0], **{int(n): p for n, p in zip(parts[1::2], parts[2::2])}}
    return {n: " · ".join(dict.fromkeys(re.findall(r'<img[^>]*alt="(TNT|truTV|HBO Max)"', p)))
            for n, p in found.items()}


def parse_night(day, raw):
    text = text_of(raw)
    channels = networks(raw)
    pages = {(a, b): path for a, b, path in
             re.findall(rf'aria-label="({TEAMS}) vs ({TEAMS})[^"]*" href="(/game/\w+)"', raw)}
    tokens = text.strip("|").replace("|,|", ", ").split("|")[3:]  # drop weekday, day, month
    head = []
    for tok in tokens:
        if re.fullmatch(rf"Tickets|Sold Out|Flex Schedule|{TEAMS}|{TIME}", tok, re.I):
            break
        head.append(tok)
    at = next((i for i, t in enumerate(head) if re.search(r"\b(Arena|Garden|Dome|Center)\b", t)), None)
    place = ", ".join(head[at:at + 2]) if at is not None else ""
    label = " - ".join(t for t in head[:at] if t not in ("Tour stop", "Bracket to be announced"))

    shown_in = re.search(rf"\|({ZONE})\|", text)
    versus = re.findall(rf"\|({TEAMS})\|vs\|(?=({TEAMS})\|)", text)
    solo = "1 on 1" in text
    out, times = [], list(TIP.finditer(text))
    if solo:
        times = times[:1]
    for n, tip in enumerate(times, 1):
        clock, zone = tip[2] or tip[1], tip[3] or (shown_in[1][0] if shown_in else "")
        if zone not in ZONES:
            return []  # reported as unreadable
        start = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %I:%M %p").replace(tzinfo=ZONES[zone])
        left = re.search(rf"\|({TEAMS})\|$", text[:tip.start()])
        right = re.match(rf"({TEAMS})\|", text[tip.end():])
        base = {"day": day, "start": start.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                "minutes": 90, "place": place, "note": label, "link": URL}
        session = max([int(x) for x in re.findall(r"\|Session (\d)(?=\|)", text[:tip.start()])], default=0)
        base["tv"] = channels.get(session) or channels[0]
        if solo:
            name = ROUNDS.get(day, "")
            out.append({**base, "uid": f"1v1-{day}", "minutes": 180,
                        "title": "🏆 1-on-1 Tournament" + (f": {name}" if name else "")})
        elif left and right:
            a, b = left[1], right[1]
            uid = f"{a}-{b}-{day}".replace(" ", "").lower()
            out.append({**base, "uid": uid, "title": f"{ICONS[a]} {a} vs {b} {ICONS[b]}",
                        "link": URL.replace("/schedule", pages[a, b]) if (a, b) in pages else URL})
        else:
            note = label
            if versus:
                note += "\nPossible matchups:\n" + "\n".join(
                    f"{ICONS[a]} {a} vs {b} {ICONS[b]}" for a, b in versus)
            out.append({**base, "uid": f"tbd-{day}-{n}", "note": note, "pairs": [list(v) for v in versus],
                        "title": f"🏀 Matchup TBD (Game {n})"})
    return out


def merge(old, page, today):
    nights = {}
    for day, raw in re.findall(r'<article id="night-(20\d\d-\d\d-\d\d)(?:-\d+)?"(.*?)</article>', page, re.S):
        nights.setdefault(day, []).append(parse_night(day, "<x" + raw))
    events, problems = [], []
    for day, parts in nights.items():
        before = [e for e in old if e["day"] == day]
        if day < today:  # finished: keep what we had
            events += before or sum(parts, [])
        elif all(parts):
            new = sum(parts, [])
            # On game day the page may switch to live scores for some games.
            events += before if day == today and len(new) < len(before) else new
        else:
            events += before
            if day != today:
                problems.append(day)
    # If the page stops showing a channel once a game starts, keep the one we had.
    known = {e["uid"]: e for e in old}
    for e in events:
        for key in ("tv", "place"):
            e[key] = e.get(key) or known.get(e["uid"], {}).get(key, "")
    # Nights no longer on the page: keep past ones, drop future ones (moved/cancelled).
    events += [e for e in old if e["day"] not in nights and e["day"] <= today]
    # Once a new season is up, drop the one from the winter before.
    if any(e["day"] > today for e in events):
        cutoff = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=180)).strftime("%Y-%m-%d")
        events = [e for e in events if e["day"] >= cutoff]
    ahead = lambda evs: sum(e["day"] > today for e in evs)
    if ahead(old) > 4 and ahead(events) < ahead(old) / 2:
        sys.exit("Most upcoming games vanished from the page; leaving the calendar alone.")
    return sorted(events, key=lambda e: (e["start"], e["uid"])), problems


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; calendar-updater)"})
    return urllib.request.urlopen(req, timeout=60).read().decode("utf-8")


def add_watch_links(events, old):
    """Point each game at its own HBO Max page. HBO lists games a week or two ahead; others get the general page."""
    try:
        page = fetch(WATCH)
    except OSError as err:
        page = ""
        print("Could not load HBO Max; keeping the links we have:", err)
    listed = {}
    for path, title, start in re.findall(
            r'"url":"(/sport/[\w/-]+)","title":\{[^{}]*"full":"([^"]*)"\}'
            r'(?:(?!"__typename").)*?"scheduleDates":\{"startDate":"([^"]+)"[^{}]*\}'
            r'(?:(?!"__typename").)*?"league":"Unrivaled"', page, re.S):
        listed[path] = (set(re.findall(TEAMS, title)), datetime.fromisoformat(start.replace("Z", "+00:00")))
    known = {e["uid"]: e["watch"] for e in old if e.get("watch")}
    for e in events:
        teams = set(re.findall(TEAMS, e["title"]))
        tip = datetime.strptime(e["start"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        # HBO's start includes the pregame show, so allow for a gap. No teams = the 1-on-1 tournament.
        near = [(abs(at - tip), path) for path, (who, at) in listed.items()
                if who == teams and abs(at - tip) <= timedelta(hours=3)]
        if near and not e["uid"].startswith("tbd-"):
            e["watch"] = "https://www.hbomax.com" + min(near)[1]
        elif e["uid"] in known:
            e["watch"] = known[e["uid"]]
    print(f"{len(listed)} games listed by HBO Max, {sum('watch' in e for e in events)} games with their own link")


def update_players():
    """Save {player: team}, "" for the player pool. False = page looked wrong, old list kept."""
    try:
        page = fetch(PLAYERS_URL)
    except OSError as err:
        print("Could not load the players page:", err)
        return False
    found = {}
    for row in re.findall(r"<tr>(.*?)</tr>", page, re.S):
        cell = re.match(rf"\|(.+?)\|({TEAMS}|Player Pool)\|", text_of(row))
        if cell and "/player/" in row:
            found[cell[1].replace("|", " ")] = "" if cell[2] == "Player Pool" else cell[2]
    if len(found) < 40 or set(ICONS) - set(found.values()):
        print(f"The players page looked wrong ({len(found)} players found); keeping the old list.")
        return False
    PLAYERS.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(found)} players")
    return True


def esc(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line):
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > 74:
            out.append(cur)
            cur = " "
        cur += ch
    return out + [cur]


def for_teams(events, teams):
    """Games with any of these teams, each listed once. A set matchup with no time yet becomes a single all-day event."""
    out = [e for e in events if any(t in e["title"] for t in teams)]
    open_slots = {}
    for e in events:
        for a, b in e.get("pairs", []):
            if a in teams or b in teams:
                open_slots.setdefault((e["day"], a, b), []).append(e)
    for (day, a, b), slots in open_slots.items():
        times = [datetime.strptime(e["start"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
                 .astimezone(ET).strftime("%I:%M %p").lstrip("0") for e in slots]
        out.append({**slots[0], "all_day": True, "uid": f"{a}-{b}-{day}".replace(" ", "").lower(),
                    "title": f"{ICONS[a]} {a} vs {b} {ICONS[b]} (time TBD)", "tv": "Channel depends on the time",
                    "note": "Possible times: " + ", ".join(times) + " ET",
                    "stamp": max(e["stamp"] for e in slots)})
    return sorted(out, key=lambda e: e["start"])


def ics(events, name="Unrivaled", about="Every Unrivaled game", remind=False):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Unrivaled fan calendar//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:" + esc(name),
             f"X-WR-CALDESC:{about} in your own time zone. Unofficial fan calendar.",
             "COLOR:purple", "X-APPLE-CALENDAR-COLOR:#6D3BD1",
             "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H"]
    for e in events:
        start = datetime.strptime(e["start"], "%Y%m%dT%H%M%SZ")
        end = start + timedelta(minutes=e["minutes"])
        when = [f"DTSTART:{e['start']}", f"DTEND:{end:%Y%m%dT%H%M%SZ}"]
        ending = " End time is estimated."
        if e.get("all_day"):
            day = datetime.strptime(e["day"], "%Y-%m-%d")
            when = [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
            ending = ""
        note = "\n".join(filter(None, [
            e["tv"] and "📺 " + e["tv"], e["note"], "▶️ Watch: " + e.get("watch", WATCH), "ℹ️ Game info: " + e["link"],
            "💬 Reddit game threads: " + threads(e["title"]), "Unofficial fan calendar." + ending]))
        lines += ["BEGIN:VEVENT", f"UID:{e['uid']}@unrivaled-2027-calendar", f"DTSTAMP:{e['stamp']}",
                  *when, "URL:" + e["link"],
                  "SUMMARY:" + esc(e["title"]),
                  "LOCATION:" + esc(e["place"]), "DESCRIPTION:" + esc(note),
                  "TRANSP:TRANSPARENT"]
        if remind and not e.get("all_day"):
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-PT30M",
                      "DESCRIPTION:" + esc(e["title"]), "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(f + "\r\n" for line in lines for f in fold(line))


def main():
    if len(sys.argv) > 1:
        page = Path(sys.argv[1]).read_text(encoding="utf-8")
    else:
        page = fetch(URL)
    old = json.loads(STATE.read_text()) if STATE.exists() else []
    now = datetime.now(timezone.utc)
    events, problems = merge(old, page, now.astimezone(ET).date().isoformat())
    if not events:
        sys.exit("No games found on the page; leaving the calendar alone.")
    add_watch_links(events, old)
    known = {e["uid"]: e for e in old}
    for e in events:
        was = known.get(e["uid"], {})
        same = {**was, "stamp": 0} == {**e, "stamp": 0}
        e["stamp"] = was["stamp"] if same else now.strftime("%Y%m%dT%H%M%SZ")
    STATE.write_text(json.dumps(events, indent=1) + "\n")
    for path in (ICS, FIRST_ICS):
        path.write_text(ics(events), encoding="utf-8", newline="")
    TEAM_DIR.mkdir(exist_ok=True)
    REMIND_DIR.mkdir(exist_ok=True)
    (REMIND_DIR / "all.ics").write_text(ics(events, remind=True), encoding="utf-8", newline="")
    # One file per possible pick, e.g. teams/mist.ics or teams/mist_rose.ics. All 8 = the main file.
    for teams in (c for n in range(1, len(ICONS)) for c in combinations(ICONS, n)):
        file = "_".join(teams).lower().replace(" ", "-") + ".ics"
        names = " + ".join(teams)
        for folder, remind in ((TEAM_DIR, False), (REMIND_DIR, True)):
            text = ics(for_teams(events, teams), f"Unrivaled: {names}", f"Every {names} game", remind)
            (folder / file).write_text(text, encoding="utf-8", newline="")
    print(f"{len(events)} events")
    players_ok = update_players()
    strangers = set(re.findall(r'teamName">([^<]+)<', page)) - set(ICONS) - {"TBD", "TBA"}
    if strangers:  # e.g. a new club: add it to TEAMS and ICONS here, and to index.html
        print("Teams this script does not know:", ", ".join(sorted(strangers)))
    if problems:
        print("Could not read these nights, kept old info:", ", ".join(problems))
        first = re.search(rf'<article id="night-{problems[0]}.*?</article>', page, re.S)
        print("The page shows:", text_of(first[0])[:800] if first else "nothing")
    if problems or strangers or not players_ok:
        sys.exit(2)


if __name__ == "__main__":
    main()
