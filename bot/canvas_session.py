#!/usr/bin/env python3
"""Canvas phase 2: read-only data from Nate's logged-in Canvas session.

Runs canvas-session/fetch.js (headless Chrome with the saved login, GET-only
Canvas API calls), then writes files ATLAS reads:
  workspace/canvas/status.md         grades, missing work, upcoming with submitted/not
  workspace/canvas/announcements.md  last 14 days
  workspace/canvas/inbox.md          Canvas conversations
and appends noteworthy changes (grades posted, new announcements/messages,
newly missing work) to workspace/canvas/changes.md for the morning/evening
check-ins. Claude never touches the Canvas login.
"""

import html
import os
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
SNAP, PREV = STATE / "canvas_snapshot.json", STATE / "canvas_snapshot_prev.json"
EXPIRED_FLAG = STATE / "canvas_login_expired"
OUT = ROOT / "workspace" / "canvas"
CHANGES = OUT / "changes.md"
TZ = ZoneInfo("America/Denver")
NODE_DIR = ROOT / "canvas-session"


def notify(text):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from notify import notify as n
    n(text)


def local(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ) if ts else None


def fmt(dt):
    return dt.strftime("%a %b %-d %-I:%M %p") if dt else "no due date"


def text(h, n=500):
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()
    return t if len(t) <= n else t[:n] + "…"


OWNER_NAME = os.environ.get("ATLAS_OWNER_NAME", "")  # your name as Canvas shows it, hidden from "who" lists


def who(names):
    parts = [n.strip() for n in (names or "").split(",") if n.strip() and n.strip() != OWNER_NAME]
    return ", ".join(parts[:2]) + (f" +{len(parts) - 2} others" if len(parts) > 2 else "")


def short(course_name):
    m = re.match(r"([A-Z]{2,5}(?: [A-Z]{2})? \d{4})", course_name or "")
    return m.group(1) if m else (course_name or "")[:30]


def build(snap):
    now = datetime.now(TZ)
    names = {f"course_{c['id']}": short(c["name"]) for c in snap["courses"]}
    s = [f"# Canvas status (live from Nate's account)",
         f"Updated {now.strftime('%a %b %-d %-I:%M %p')} Utah time. ✅ = submitted, ⬜ = not submitted yet.", ""]
    s.append("## Current grades")
    for c in snap["courses"]:
        g = c["grade"] or (f"{c['score']}%" if c["score"] is not None else "no grade yet")
        sc = f" ({c['score']}%)" if c["grade"] and c["score"] is not None else ""
        s.append(f"- {short(c['name'])}: {g}{sc}")
    s += ["", "## Missing (Canvas marks these missing)"]
    missing = [(c, a) for c in snap["courses"] for a in c["assignments"] if a["missing"] and not a["excused"]]
    s += [f"- {short(c['name'])}: {a['name']} (was due {fmt(local(a['due_at']))})" for c, a in missing] or ["- none"]
    s += ["", "## Due in the next 14 days"]
    up = sorted(((local(a["due_at"]), c, a) for c in snap["courses"] for a in c["assignments"]
                 if a["due_at"] and now <= local(a["due_at"]) <= now + timedelta(days=14)), key=lambda x: x[0])
    for d, c, a in up:
        mark = "✅" if a["submitted"] else ("⬜" if a["online"] else "▫️ (not submitted online)")
        s.append(f"- {mark} {fmt(d)} | {short(c['name'])} | {a['name']}")
    if not up:
        s.append("- nothing")
    s += ["", "## Graded in the last 7 days"]
    recent = sorted(((local(a["graded_at"]), c, a) for c in snap["courses"] for a in c["assignments"]
                     if a["graded_at"] and a["score"] is not None and local(a["graded_at"]) >= now - timedelta(days=7)),
                    key=lambda x: x[0], reverse=True)
    s += [f"- {short(c['name'])}: {a['name']} – {a['score']}/{a['points']}" for _, c, a in recent] or ["- none"]
    (OUT / "status.md").write_text("\n".join(s) + "\n")

    a = ["# Canvas announcements (last 14 days)", ""]
    for x in sorted(snap["announcements"], key=lambda x: x["posted_at"] or "", reverse=True):
        a.append(f"## {names.get(x['course'], x['course'])}: {x['title']}")
        a.append(f"{fmt(local(x['posted_at']))} · {x['author'] or ''}")
        a.append(text(x["message"], 800))
        a.append("")
    (OUT / "announcements.md").write_text("\n".join(a) + "\n")

    i = ["# Canvas inbox (latest conversations)", ""]
    for m in snap["inbox"]:
        flag = "🔵 UNREAD " if m["state"] == "unread" else ""
        i.append(f"- {flag}{fmt(local(m['last_at']))} | {m['course'] or ''} | {m['subject'] or '(no subject)'} "
                 f"| {who(m['from'])}: {text(m['last_message'], 200)}")
    (OUT / "inbox.md").write_text("\n".join(i) + "\n")


def diff(prev, snap):
    names = {f"course_{c['id']}": short(c["name"]) for c in snap["courses"]}
    old_a = {a["id"]: a for c in prev["courses"] for a in c["assignments"]}
    lines = []
    for c in snap["courses"]:
        for a in c["assignments"]:
            o = old_a.get(a["id"])
            if o is None:
                continue  # brand-new assignments are reported by the calendar-feed watch
            if a.get("score") is not None and (o.get("score") != a["score"] or o.get("graded_at") != a.get("graded_at")):
                lines.append(f"📝 {short(c['name'])}: graded {a['name']} – {a['score']}/{a['points']}")
            if a.get("missing") and not o.get("missing") and not a.get("excused"):
                lines.append(f"⚠️ {short(c['name'])}: {a['name']} is now marked MISSING")
    old_ann = {x["id"] for x in prev["announcements"]}
    for x in snap["announcements"]:
        if x["id"] not in old_ann:
            lines.append(f"📢 {names.get(x['course'], '')} announcement: {x['title']}")
    old_msg = {m["id"]: m["last_at"] for m in prev["inbox"]}
    for m in snap["inbox"]:
        if m["state"] == "unread" and old_msg.get(m["id"]) != m["last_at"]:
            lines.append(f"✉️ Canvas message from {who(m['from'])}: {m['subject'] or '(no subject)'}")
    return lines


def main():
    proc = subprocess.run(["node", "fetch.js"], cwd=NODE_DIR, capture_output=True, text=True, timeout=300)
    print((proc.stdout + proc.stderr).strip())
    if proc.returncode == 3:
        if not EXPIRED_FLAG.exists():
            EXPIRED_FLAG.touch()
            notify("ATLAS: my Canvas login expired, so I can't see grades or submissions right now "
                   "(due dates still work). When you're at the Mac Mini (or on remote desktop), text "
                   "\"/admin canvas login\" and I'll open the login window; just sign in and approve the 2FA prompt.")
        sys.exit(0)
    if proc.returncode != 0:
        sys.exit(1)
    EXPIRED_FLAG.unlink(missing_ok=True)
    snap = json.loads(SNAP.read_text())
    OUT.mkdir(parents=True, exist_ok=True)
    build(snap)
    if PREV.exists():
        lines = diff(json.loads(PREV.read_text()), snap)
        existing = CHANGES.read_text().splitlines() if CHANGES.exists() else []
        fresh = [l for l in lines if l not in existing]
        if fresh:
            CHANGES.write_text("\n".join(existing + fresh) + "\n")
    SNAP.replace(PREV)


if __name__ == "__main__":
    main()
