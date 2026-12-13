#!/usr/bin/env python3
"""Download the Canvas calendar feed and write a readable assignment list
into ATLAS's workspace (workspace/canvas/). Runs on a systemd timer.
The feed URL stays in config/atlas.env and is never shown to Claude."""

import html
import json
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "workspace" / "canvas"
TZ = ZoneInfo("America/Denver")  # University of Utah time
PAST_DAYS, FUTURE_DAYS = 7, 45


def feed_url():
    for line in (ROOT / "config" / "atlas.env").read_text().splitlines():
        if line.startswith("ATLAS_CANVAS_ICS="):
            return line.split("=", 1)[1].strip()
    sys.exit("ATLAS_CANVAS_ICS not set in config/atlas.env")


def unescape(v):
    return v.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def parse_ics(text):
    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):  # unfold continuation lines
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    events, cur = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            name, *params = key.split(";")
            cur[name] = (params, val)
    return events


def parse_when(params, val):
    """Returns (datetime in Utah time, all_day)."""
    if "VALUE=DATE" in params or re.fullmatch(r"\d{8}", val):
        d = datetime.strptime(val[:8], "%Y%m%d")
        # Canvas uses date-only for items due at the end of that day.
        return d.replace(hour=23, minute=59, tzinfo=TZ), True
    if val.endswith("Z"):
        return datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(TZ), False
    tzid = next((p.split("=", 1)[1] for p in params if p.startswith("TZID=")), None)
    return datetime.strptime(val, "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo(tzid) if tzid else TZ).astimezone(TZ), False


CHANGES = OUT_DIR / "changes.md"


def watch_changes(items, now):
    """Record new assignments / changed due dates in canvas/changes.md (no Claude
    needed). The morning brief and evening deadline check report them and the
    heartbeat runner clears what was delivered."""
    prev_file = OUT_DIR / "all_items.json"
    if not prev_file.exists():
        return  # first sync: nothing to compare against
    prev = {i["url"]: i for i in json.loads(prev_file.read_text()) if i.get("url")}
    lines = []
    for i in items:
        if i["kind"] != "assignment" or not i.get("url") or datetime.fromisoformat(i["due"]) < now:
            continue
        d = datetime.fromisoformat(i["due"])
        when = d.strftime("%a %b %-d") + ("" if i["all_day"] else d.strftime(" %-I:%M %p"))
        old = prev.get(i["url"])
        if old is None:
            lines.append(f"🆕 {i['course']}: {i['title']} – due {when}")
        elif old["due"] != i["due"]:
            o = datetime.fromisoformat(old["due"])
            lines.append(f"🔁 {i['course']}: {i['title']} – due date moved from {o.strftime('%a %b %-d')} to {when}")
    existing = CHANGES.read_text().splitlines() if CHANGES.exists() else []
    fresh = [l for l in lines if l not in existing]
    if fresh:
        CHANGES.write_text("\n".join(existing + fresh) + "\n")


def main():
    req = urllib.request.Request(feed_url(), headers={"User-Agent": "ATLAS-feed/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        text = r.read().decode("utf-8", "replace")

    items = []
    for ev in parse_ics(text):
        if "DTSTART" not in ev:
            continue
        when, all_day = parse_when(*ev["DTSTART"])
        summary = unescape(ev.get("SUMMARY", ([], ""))[1])
        m = re.match(r"(.*?)\s*\[([^\]]+)\]\s*$", summary)
        title, course = (m.group(1), m.group(2)) if m else (summary, "")
        course = re.sub(r"\s+(Fall|Spring|Summer)\s+\d{4}$", "", course)
        desc = unescape(ev.get("DESCRIPTION", ([], ""))[1])
        desc = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", desc)))
        desc = desc.replace("Icon Progress Bar/Navigation (built in browser, hidden in app)", "")
        desc = re.sub(r"-{4,}", "", desc).strip()
        uid = ev.get("UID", ([], ""))[1]
        items.append({
            "title": title.strip(), "course": course.strip(),
            "kind": "assignment" if "assignment" in uid else "event",
            "due": when.isoformat(), "all_day": all_day,
            "url": ev.get("URL", ([], ""))[1], "description": desc[:400],
        })
    items.sort(key=lambda i: i["due"])

    now = datetime.now(TZ)
    lo, hi = now - timedelta(days=PAST_DAYS), now + timedelta(days=FUTURE_DAYS)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        watch_changes(items, now)
    except Exception as e:
        print(f"canvas watch failed: {e}")
    (OUT_DIR / "all_items.json").write_text(json.dumps(items, indent=1))

    def fmt(i):
        d = datetime.fromisoformat(i["due"])
        when = d.strftime("%a %b %-d") + ("" if i["all_day"] else d.strftime(" %-I:%M %p"))
        line = f"- {when} | {i['course']} | {i['title']} ({i['kind']})"
        return line + (f"\n  {i['description'][:200]}" if i["description"] else "")

    upcoming = [i for i in items if now <= datetime.fromisoformat(i["due"]) <= hi]
    recent = [i for i in items if lo <= datetime.fromisoformat(i["due"]) < now]
    md = [
        "# Canvas: upcoming and recent",
        f"Updated {now.strftime('%a %b %-d %Y %-I:%M %p')} Utah time. Source: Canvas calendar feed.",
        "Note: the feed has due dates only, not whether Nate has submitted anything.",
        "Date-only items are due by 11:59 PM that day.",
        "",
        f"## Due in the next {FUTURE_DAYS} days ({len(upcoming)})",
        *(fmt(i) for i in upcoming),
        "",
        f"## Past {PAST_DAYS} days ({len(recent)})",
        *(fmt(i) for i in recent),
        "",
        "Older/later items: canvas/all_items.json",
    ]
    (OUT_DIR / "upcoming.md").write_text("\n".join(md) + "\n")
    print(f"canvas sync: {len(items)} items, {len(upcoming)} upcoming, {len(recent)} recent")


if __name__ == "__main__":
    main()
