"""Rebuild unrivaled-2027.ics from the official Unrivaled schedule page.

Usage: python update.py [saved_page.html]
Past games are kept from events.json. Exit 1 = nothing changed because the page
looked wrong. Exit 2 = updated, but some nights could not be read (old info kept).
"""
import html, json, re, sys, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

URL = "https://www.unrivaled.basketball/schedule"
YEAR = "2027"
HERE = Path(__file__).parent
STATE, ICS = HERE / "events.json", HERE / "unrivaled-2027.ics"
PT, ET = ZoneInfo("America/Los_Angeles"), ZoneInfo("America/New_York")
TEAMS = "Phantom|Mist|Vinyl|Breeze|Rose|Lunar Owls|Hive|Laces"
TIME = r"\d{1,2}:\d\d [AP]M"
# Every tip time is shown in Pacific first, then sometimes in local time.
PT_TIME = re.compile(rf"\|({TIME})(?=\|PT\||\|{TIME} [ECM]T\|)")
GAME = re.compile(rf"(?=\|({TEAMS})\|({TIME})\|PT\|(?:{TIME} [ECM]T\|)?({TEAMS})\|)")
ICONS = {"Phantom": "👻", "Mist": "🌫️", "Vinyl": "💿", "Breeze": "🍃",
         "Rose": "🌹", "Lunar Owls": "🦉", "Hive": "🐝", "Laces": "👟"}
ROUNDS = {"02-18": "Round 1", "02-19": "Round 2 & Quarterfinals", "02-20": "Semifinals & Final"}


def text_of(raw):
    raw = re.sub(r"<(script|style)\b.*?</\1>", "", raw, flags=re.S)
    raw = re.sub(r"<[^>]+>", "|", raw)
    raw = html.unescape(raw).replace("\xa0", " ").replace("\u202f", " ")
    return "|" + re.sub(r"[|\s]*\|[|\s]*", "|", raw).strip("| \n") + "|"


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

    games = {}
    for a, t, b in GAME.findall(text):
        games.setdefault(t, []).append((a, b))
    versus = re.findall(rf"\|({TEAMS})\|vs\|(?=({TEAMS})\|)", text)
    solo = "1 on 1" in text
    out, times = [], list(dict.fromkeys(PT_TIME.findall(text)))
    if solo:
        times = times[:1]
    for n, t in enumerate(times, 1):
        start = datetime.strptime(f"{day} {t}", "%Y-%m-%d %I:%M %p").replace(tzinfo=PT)
        base = {"day": day, "start": start.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                "minutes": 90, "place": place, "note": label, "link": URL}
        before = text[:text.index(f"|{t}|")]
        session = max([int(x) for x in re.findall(r"\|Session (\d)(?=\|)", before)], default=0)
        base["tv"] = channels.get(session) or channels[0]
        if solo:
            name = ROUNDS.get(day[5:], "")
            out.append({**base, "uid": f"1v1-{day}", "minutes": 180,
                        "title": "🏆 1-on-1 Tournament" + (f": {name}" if name else "")})
        elif t in games:
            for a, b in games[t]:
                uid = f"{a}-{b}-{day}".replace(" ", "").lower()
                out.append({**base, "uid": uid, "title": f"{ICONS[a]} {a} vs {b} {ICONS[b]}",
                            "link": URL.replace("/schedule", pages[a, b]) if (a, b) in pages else URL})
        else:
            note = label
            if versus:
                note += "\nPossible matchups:\n" + "\n".join(
                    f"{ICONS[a]} {a} vs {b} {ICONS[b]}" for a, b in versus)
            out.append({**base, "uid": f"tbd-{day}-{n}", "note": note,
                        "title": f"🏀 Matchup TBD (Game {n})"})
    return out


def merge(old, page, today):
    nights = {}
    for day, raw in re.findall(rf'<article id="night-({YEAR}-\d\d-\d\d)(?:-\d+)?"(.*?)</article>', page, re.S):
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
    ahead = lambda evs: sum(e["day"] > today for e in evs)
    if ahead(old) > 4 and ahead(events) < ahead(old) / 2:
        sys.exit("Most upcoming games vanished from the page; leaving the calendar alone.")
    return sorted(events, key=lambda e: (e["start"], e["uid"])), problems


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


def ics(events):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Unrivaled 2027//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:Unrivaled 2027",
             "X-WR-CALDESC:Every Unrivaled game in your own time zone. Unofficial fan calendar.",
             "COLOR:purple", "X-APPLE-CALENDAR-COLOR:#6D3BD1",
             "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H"]
    for e in events:
        start = datetime.strptime(e["start"], "%Y%m%dT%H%M%SZ")
        end = start + timedelta(minutes=e["minutes"])
        note = "\n".join(filter(None, [e["tv"] and "📺 " + e["tv"], e["note"], "", e["link"],
                                       "Unofficial fan calendar. End time is estimated."]))
        lines += ["BEGIN:VEVENT", f"UID:{e['uid']}@unrivaled-2027-calendar", f"DTSTAMP:{e['stamp']}",
                  f"DTSTART:{e['start']}", f"DTEND:{end:%Y%m%dT%H%M%SZ}", "URL:" + e["link"],
                  "SUMMARY:" + esc(e["title"]),
                  "LOCATION:" + esc(e["place"]), "DESCRIPTION:" + esc(note),
                  "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(f + "\r\n" for line in lines for f in fold(line))


def main():
    if len(sys.argv) > 1:
        page = Path(sys.argv[1]).read_text(encoding="utf-8")
    else:
        req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (compatible; calendar-updater)"})
        page = urllib.request.urlopen(req, timeout=60).read().decode("utf-8")
    old = json.loads(STATE.read_text()) if STATE.exists() else []
    now = datetime.now(timezone.utc)
    events, problems = merge(old, page, now.astimezone(ET).date().isoformat())
    if not events:
        sys.exit("No games found on the page; leaving the calendar alone.")
    known = {e["uid"]: e for e in old}
    for e in events:
        was = known.get(e["uid"], {})
        same = {**was, "stamp": 0} == {**e, "stamp": 0}
        e["stamp"] = was["stamp"] if same else now.strftime("%Y%m%dT%H%M%SZ")
    STATE.write_text(json.dumps(events, indent=1) + "\n")
    ICS.write_text(ics(events), encoding="utf-8", newline="")
    print(f"{len(events)} events")
    if problems:
        print("Could not read these nights, kept old info:", ", ".join(problems))
        sys.exit(2)


if __name__ == "__main__":
    main()
