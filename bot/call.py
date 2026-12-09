#!/usr/bin/env python3
"""Phone calls from ATLAS (stage 1: one-way). Twilio rings Nate's phone and reads a message aloud.

  python3 call.py "message"        call now (falls back to iMessage if he doesn't pick up)
  python3 call.py --check          deadline check: call about online work due within CALL_HOURS that isn't submitted
  python3 call.py --check --dry-run   show what --check would say, without calling

Config (config/atlas.env):
  ATLAS_TWILIO_SID, ATLAS_TWILIO_TOKEN   Twilio account SID and auth token
  ATLAS_TWILIO_FROM                      the Twilio phone number, +1XXXXXXXXXX
  ATLAS_CALL_TO                          optional; defaults to Nate's iMessage number
Without the Twilio settings it does nothing (and says so).
"""

import base64
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import atlas_bot as core

TZ = ZoneInfo("America/Denver")
CALL_HOURS = 3                 # call when something is due within this many hours
QUIET = (22, 8)                # no calls from 10 PM to 8 AM
STATE = core.ROOT / "state"
CALLED = STATE / "calls_made.json"
SNAPS = [STATE / "canvas_snapshot.json", STATE / "canvas_snapshot_prev.json"]
log = core.log


def cfg(k):
    return core.CFG.get(k, "").strip()


def configured():
    return all(cfg(k) for k in ("ATLAS_TWILIO_SID", "ATLAS_TWILIO_TOKEN", "ATLAS_TWILIO_FROM"))


def to_number():
    if cfg("ATLAS_CALL_TO"):
        return cfg("ATLAS_CALL_TO")
    import linq_bot
    return sorted(linq_bot.ALLOWED)[0]


def twilio(method, path, data=None):
    sid = cfg("ATLAS_TWILIO_SID")
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}{path}"
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method)
    auth = base64.b64encode(f"{sid}:{cfg('ATLAS_TWILIO_TOKEN')}".encode()).decode()
    req.add_header("Authorization", f"Basic {auth}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def twiml(message):
    m = escape(message)
    voice = 'voice="Polly.Matthew-Neural"'
    return (f'<Response><Pause length="1"/><Say {voice}>Hey Nate, it\'s ATLAS.</Say><Pause length="1"/>'
            f'<Say {voice}>{m}</Say><Pause length="2"/><Say {voice}>Again: {m}</Say>'
            f'<Pause length="1"/><Say {voice}>I\'ll text you this too. Bye.</Say></Response>')


def call(message, wait=True):
    """Ring Nate and read the message. Returns the final call status ('completed', 'no-answer', ...)."""
    if not configured():
        print("Twilio isn't set up yet (ATLAS_TWILIO_SID / _TOKEN / _FROM in config/atlas.env). Not calling.")
        return "not-configured"
    c = twilio("POST", "/Calls.json", {"To": to_number(), "From": cfg("ATLAS_TWILIO_FROM"),
                                       "Twiml": twiml(message), "Timeout": "25"})
    log.info("call %s started", c.get("sid"))
    status = c.get("status", "queued")
    if not wait:
        return status
    for _ in range(36):  # up to ~3 minutes
        time.sleep(5)
        status = twilio("GET", f"/Calls/{c['sid']}.json").get("status", status)
        if status in ("completed", "busy", "no-answer", "failed", "canceled"):
            break
    log.info("call %s ended: %s", c.get("sid"), status)
    import notify
    if status == "completed":
        notify.notify(f"📞 (from my call) {message}")
    else:
        notify.notify(f"📞 I tried to call you ({status.replace('-', ' ')}). {message}")
    return status


# ---------- deadline check ----------

def snapshot():
    snaps = [p for p in SNAPS if p.exists()]
    return json.loads(max(snaps, key=lambda p: p.stat().st_mtime).read_text()) if snaps else None


def short(name):
    import re
    m = re.match(r"^(.*?\d{4})", name or "")
    return m.group(1) if m else name


def due_soon(snap, now):
    out = []
    for c in snap.get("courses", []):
        for a in c.get("assignments", []):
            if not a.get("due_at") or not a.get("online") or a.get("submitted") or a.get("excused"):
                continue
            due = datetime.fromisoformat(a["due_at"].replace("Z", "+00:00")).astimezone(TZ)
            if now < due <= now + timedelta(hours=CALL_HOURS):
                out.append((due, short(c.get("name")), a))
    return sorted(out, key=lambda x: x[0])


def spoken(due, now):
    mins = int((due - now).total_seconds() // 60)
    left = f"{mins} minutes" if mins < 90 else f"about {round(mins / 60)} hours"
    return f"{due.strftime('%-I:%M %p')}, that's {left} from now"


def check(dry=False):
    now = datetime.now(TZ)
    if not dry and (now.hour >= QUIET[0] or now.hour < QUIET[1]):
        return print("quiet hours, no calls")
    if not dry and not configured():
        return print("Twilio isn't set up yet; skipping")
    snap = snapshot()
    if not snap:
        return print("no Canvas snapshot")
    # submissions change fast near a deadline: refresh Canvas first if the data is older than 20 minutes
    age = (datetime.now().astimezone() - datetime.fromisoformat(snap["fetched_at"].replace("Z", "+00:00"))).total_seconds()
    if not dry and age > 1200 and due_soon(snap, now):
        subprocess.run(["systemctl", "--user", "start", "atlas-canvas-session.service"], timeout=400)
        snap = snapshot()
    called = json.loads(CALLED.read_text()) if CALLED.exists() else {}
    fresh = [(d, c, a) for d, c, a in due_soon(snap, now) if str(a["id"]) not in called]
    if not fresh:
        return print("nothing due soon that I haven't already called about")
    if len(fresh) == 1:
        d, c, a = fresh[0]
        msg = f"{c}, {a['name']}, is due at {spoken(d, now)}, and Canvas says it isn't submitted yet."
    else:
        items = "; ".join(f"{c}, {a['name']}, due at {d.strftime('%-I:%M %p')}" for d, c, a in fresh)
        msg = f"You have {len(fresh)} things due in the next {CALL_HOURS} hours that aren't submitted: {items}."
    print(msg)
    if dry:
        return
    status = call(msg)
    if status != "not-configured":
        for _, _, a in fresh:
            called[str(a["id"])] = now.isoformat()
        CALLED.write_text(json.dumps(called, indent=1))


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--check" in args:
        check(dry="--dry-run" in args)
    elif args and not args[0].startswith("-"):
        print(call(" ".join(args)))
    else:
        print(__doc__)
