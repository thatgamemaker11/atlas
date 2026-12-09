#!/usr/bin/env python3
"""ATLAS dashboard: a small phone-friendly web page for watching and poking ATLAS.

Standard library only. Listens on the Tailscale address (only your tailnet
devices can reach it) and also asks for a password.

Config (config/dashboard.env):
  DASH_PASSWORD=...   login password
  DASH_SECRET=...     random key that signs login cookies
  DASH_HOST=...       address to listen on (default: this machine's Tailscale IP)
  DASH_PORT=8800
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from html.parser import HTMLParser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent          # ~/Desktop/ATLAS
HERE = Path(__file__).resolve().parent
WORKSPACE = ROOT / "workspace"
CONFIG = ROOT / "config" / "dashboard.env"
COOKIE = "atlas_dash"
SESSION_DAYS = 30

# Always-on services: shown with status, restartable.
SERVICES = {
    "atlas-bot": "Telegram bot",
    "atlas-linq": "iMessage bridge",
    "atlas-linq-listen": "iMessage webhook relay",
}
# One-shot jobs: shown with last result, can be started now.
JOBS = {
    "atlas-job@morning-brief": "Morning brief",
    "atlas-job@deadline-check": "Deadline check",
    "atlas-job@inbox-scan": "Inbox scan",
    "atlas-scholarships": "Scholarship hunt",
    "atlas-canvas": "Canvas feed sync",
    "atlas-canvas-session": "Canvas data fetch",
    "atlas-call-check": "Deadline calls",
}
LOG_UNITS = {**SERVICES, **JOBS}
CANVAS_FILES = ["upcoming.md", "changes.md", "announcements.md", "inbox.md", "status.md"]
COST_RE = re.compile(r"est=\$([0-9.]+)")
TOK_RE = re.compile(r"ctx_tokens=(\d+)")


# ---------- config ----------

def tailscale_ip():
    try:
        return subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True,
                              timeout=5).stdout.split()[0]
    except Exception:
        return "127.0.0.1"


def load_config():
    if not CONFIG.exists():
        CONFIG.write_text(f"DASH_PASSWORD={secrets.token_urlsafe(12)}\n"
                          f"DASH_SECRET={secrets.token_hex(32)}\nDASH_PORT=8800\n")
        CONFIG.chmod(0o600)
    cfg = {}
    for line in CONFIG.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg


CFG = load_config()
SECRET = CFG["DASH_SECRET"].encode()


def sign(expiry):
    return hmac.new(SECRET, str(expiry).encode(), hashlib.sha256).hexdigest()


def make_cookie():
    exp = int(time.time()) + SESSION_DAYS * 86400
    return f"{exp}.{sign(exp)}"


def cookie_ok(value):
    try:
        exp, sig = value.split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(sig, sign(int(exp)))
    except Exception:
        return False


# ---------- data ----------

def sh(*cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        return f"error: {e}"


def unit_props(unit, props):
    out = sh("systemctl", "--user", "show", "--timestamp=unix", f"{unit}.service", "-p", ",".join(props))
    d = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    for k, v in d.items():  # "@1796684637" -> ISO time
        if k.endswith("Timestamp"):
            d[k] = datetime.fromtimestamp(int(v[1:])).astimezone().isoformat() if v.startswith("@") else None
    return d


def ts(us):
    """systemd microsecond timestamp -> ISO string (or None)."""
    try:
        us = int(us)
        return datetime.fromtimestamp(us / 1e6).astimezone().isoformat() if us else None
    except (TypeError, ValueError):
        return None


def system_stats():
    load1, load5, _ = os.getloadavg()
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        mem[k] = int(v.split()[0]) * 1024
    disk = shutil.disk_usage("/")
    up = float(Path("/proc/uptime").read_text().split()[0])
    temp = None
    for z in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            temp = max(temp or 0, int(z.read_text()) / 1000)
        except Exception:
            pass
    return {
        "load": [round(load1, 2), round(load5, 2)], "cpus": os.cpu_count(),
        "mem_used": mem["MemTotal"] - mem["MemAvailable"], "mem_total": mem["MemTotal"],
        "disk_used": disk.used, "disk_total": disk.total,
        "uptime_s": int(up), "temp_c": temp,
    }


def services():
    res = []
    for unit, label in SERVICES.items():
        p = unit_props(unit, ["ActiveState", "SubState", "ActiveEnterTimestamp", "NRestarts"])
        res.append({"unit": unit, "label": label, "state": p.get("ActiveState"),
                    "sub": p.get("SubState"), "since": p.get("ActiveEnterTimestamp") or None,
                    "restarts": int(p.get("NRestarts") or 0)})
    return res


def jobs():
    timers = {}
    try:
        for t in json.loads(sh("systemctl", "--user", "list-timers", "--all", "--output=json")):
            timers[t["activates"].removesuffix(".service")] = t
    except Exception:
        pass
    res = []
    for unit, label in JOBS.items():
        p = unit_props(unit, ["ActiveState", "Result", "ExecMainStatus",
                              "ExecMainExitTimestamp", "ExecMainStartTimestamp"])
        t = timers.get(unit, {})
        res.append({"unit": unit, "label": label, "running": p.get("ActiveState") == "activating",
                    "result": p.get("Result"), "exit": p.get("ExecMainStatus"),
                    "last": ts(t.get("last")) or p.get("ExecMainExitTimestamp") or None,
                    "next": ts(t.get("next"))})
    return res


def costs():
    """Sum the est=$ figures the bot and jobs log: today, last 7 days, and per day for 14 days."""
    args = ["journalctl", "--user", "--no-pager", "-o", "short-iso", "--since", "14 days ago", "-g", r"est=\$"]
    for u in LOG_UNITS:
        args += ["-u", f"{u}.service"]
    now = datetime.now().date()
    dates = [(now - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    per = {d: [0.0, 0, 0] for d in dates}  # cost, runs, tokens
    for line in sh(*args, timeout=90).splitlines():
        m = COST_RE.search(line)
        if m and line[:10] in per:
            per[line[:10]][0] += float(m.group(1))
            per[line[:10]][1] += 1
            t = TOK_RE.search(line)
            per[line[:10]][2] += int(t.group(1)) if t else 0
    week = dates[-7:]
    return {"today": round(per[dates[-1]][0], 3),
            "week": round(sum(per[d][0] for d in week), 3),
            "runs_week": sum(per[d][1] for d in week),
            "tokens_today": per[dates[-1]][2],
            "tokens_week": sum(per[d][2] for d in week),
            "days": [{"date": d, "cost": round(per[d][0], 3), "runs": per[d][1], "tokens": per[d][2]} for d in dates]}


_COSTS = {"at": 0, "data": None, "busy": False}
_COSTS_LOCK = threading.Lock()


def _refresh_costs():
    try:
        data = costs()
        with _COSTS_LOCK:
            _COSTS.update(at=time.time(), data=data)
    finally:
        _COSTS["busy"] = False


def costs_cached():
    """Reading the journal is slow, so serve the last result and refresh it in the background."""
    with _COSTS_LOCK:
        stale = time.time() - _COSTS["at"] > 300
        if stale and not _COSTS["busy"]:
            _COSTS["busy"] = True
            threading.Thread(target=_refresh_costs, daemon=True).start()
        return _COSTS["data"]


def logs(unit, n):
    return sh("journalctl", "--user", "-u", f"{unit}.service", "-n", str(n),
              "--no-pager", "-o", "short-iso", timeout=15)


def canvas():
    out = {}
    for f in CANVAS_FILES:
        p = WORKSPACE / "canvas" / f
        if p.exists():
            out[f] = {"text": p.read_text(errors="replace")[:20000],
                      "mtime": datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat()}
    return out


class _Text(HTMLParser):
    """Canvas HTML -> plain text plus a list of links. Nothing from Canvas is sent to the page as HTML."""
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.links, self._href, self._skip = [], [], None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag == "li":
            self.out.append("• ")
        if tag == "a" and str(a.get("href", "")).startswith(("https://", "http://")):
            self._href, self._label = a["href"], []
        if tag == "img" and a.get("alt"):
            self.out.append(f"[image: {a['alt']}]")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        if tag == "a" and self._href:
            label = "".join(self._label).strip() or self._href
            if not any(l["url"] == self._href for l in self.links):
                self.links.append({"url": self._href, "label": label[:120]})
            self._href = None
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        self.out.append(data)
        if self._href:
            self._label.append(data)


def html_text(h):
    p = _Text()
    try:
        p.feed(h or "")
    except Exception:
        return re.sub(r"<[^>]+>", " ", h or ""), []
    t = re.sub(r"[ \t\xa0]+", " ", "".join(p.out))
    t = re.sub(r" *\n *", "\n", t)
    t = re.sub(r"\n+• ", "\n• ", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t, p.links


def assignments():
    """Assignments, grades and announcements from ATLAS's latest Canvas snapshot."""
    snaps = [p for p in (ROOT / "state" / "canvas_snapshot.json", ROOT / "state" / "canvas_snapshot_prev.json") if p.exists()]
    if not snaps:
        return {"error": "no Canvas snapshot yet"}
    path = max(snaps, key=lambda p: p.stat().st_mtime)
    snap = json.loads(path.read_text())
    # older snapshots have no descriptions: fall back to the calendar feed's short ones
    feed = {}
    try:
        for it in json.loads((WORKSPACE / "canvas" / "all_items.json").read_text()):
            m = re.search(r"assignment_(\d+)", it.get("url", ""))
            if m:
                feed[int(m.group(1))] = it.get("description", "")
    except Exception:
        pass
    def short(n):
        m = re.match(r"^(.*?\d{4})", n or "")
        return m.group(1) if m else " ".join((n or "").split()[:3])
    courses, items = [], []
    for c in snap.get("courses", []):
        code = short(c.get("name", ""))
        courses.append({"id": c["id"], "code": code, "name": c.get("name"), "grade": c.get("grade"), "score": c.get("score")})
        for a in c.get("assignments", []):
            if "description" in a:
                text, links = html_text(a["description"])
            else:
                text, links = feed.get(a["id"], ""), []
            items.append({**{k: a.get(k) for k in ("id", "name", "due_at", "points", "url", "submitted", "state",
                         "missing", "late", "excused", "score", "graded_at", "online", "submission_types",
                         "submitted_at", "attempt", "allowed_attempts", "unlock_at", "lock_at", "grading_type", "grade")},
                          "course": code, "course_name": c.get("name"), "text": text[:12000], "links": links[:30]})
    names = {f"course_{c['id']}": short(c.get("name", "")) for c in snap.get("courses", [])}
    anns = []
    for a in snap.get("announcements", []):
        text, links = html_text(a.get("message", ""))
        anns.append({"id": a.get("id"), "title": a.get("title"), "course": names.get(a.get("course"), ""),
                     "posted_at": a.get("posted_at"), "author": a.get("author"), "url": a.get("url"),
                     "text": text[:12000], "links": links[:30]})
    return {"fetched_at": snap.get("fetched_at"), "courses": courses, "assignments": items, "announcements": anns}


REMINDERS_DIR = WORKSPACE / "reminders"
REMINDERS_JSON = ROOT / "state" / "reminders.json"
TZ_UTAH = None
try:
    from zoneinfo import ZoneInfo
    TZ_UTAH = ZoneInfo("America/Denver")
except Exception:
    pass


def parse_when(s):
    """Shortcuts dates: ISO 8601 if the Shortcut asks for it, else its default long/short styles."""
    s = (s or "").strip().replace("\u202f", " ").replace(" at ", " ")
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=TZ_UTAH)).isoformat()
    except ValueError:
        pass
    for f in ("%b %d, %Y %I:%M %p", "%B %d, %Y %I:%M %p", "%m/%d/%y, %I:%M %p", "%m/%d/%Y, %I:%M %p",
              "%m/%d/%y %I:%M %p", "%b %d, %Y", "%B %d, %Y", "%m/%d/%y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, f).replace(tzinfo=TZ_UTAH).isoformat()
        except ValueError:
            continue
    return None


def cli_to_lines(items):
    """reminders-cli `show-all --format json` (a list of objects) -> the Shortcut's line format.
    Field names are read loosely since the CLI's JSON isn't documented."""
    def pri(v):
        if isinstance(v, (int, float)):  # EventKit: 1-4 high, 5 medium, 6-9 low, 0 none
            return "high" if 1 <= v <= 4 else "medium" if v == 5 else "low" if v >= 6 else ""
        return str(v or "").lower()
    out = []
    for r in items:
        if not isinstance(r, dict) or r.get("isCompleted") or r.get("completed"):
            continue
        title = str(r.get("title") or "").replace("|", "/").replace("\n", " ").strip()
        if not title:
            continue
        due = r.get("dueDate") or r.get("due_date") or r.get("due") or ""
        due = str(due)
        if due.endswith("T00:00:00Z"):  # reminders-cli sends all-day reminders as midnight UTC: keep the date only
            due = due[:10]
        lst = r.get("list") or r.get("listName") or r.get("calendar") or ""
        if isinstance(lst, dict):
            lst = lst.get("title") or lst.get("name") or ""
        out.append(" | ".join([title, str(due), str(lst).replace("|", "/"), pri(r.get("priority"))]))
    return "\n".join(out)


def save_reminders(text, source="Nate's iPhone"):
    """One reminder per line: Title | Due | List | Priority  (fields after Title optional)."""
    items = []
    for line in text.replace("\r", "").split("\n"):
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        title = parts[0][:300]
        if not title:
            continue
        raw_due = parts[1] if len(parts) > 1 else ""
        items.append({"title": title, "due": parse_when(raw_due), "due_raw": raw_due[:60],
                      "list": (parts[2] if len(parts) > 2 else "")[:80],
                      "priority": (parts[3] if len(parts) > 3 else "").lower()[:10]})
        if len(items) >= 1000:
            break
    now = datetime.now().astimezone()
    data = {"synced_at": now.isoformat(), "count": len(items), "items": items}
    REMINDERS_JSON.write_text(json.dumps(data, indent=1))
    # plain-text copy for ATLAS's brief and chat
    def line(i):
        due = ""
        if i["due"]:
            d = datetime.fromisoformat(i["due"]).astimezone(TZ_UTAH)
            due = d.strftime("%a %b %-d") + ("" if (d.hour, d.minute) in ((0, 0),) else d.strftime(" %-I:%M %p"))
        elif i["due_raw"]:
            due = i["due_raw"]
        bits = [b for b in (due, i["list"], "!" + i["priority"] if i["priority"] not in ("", "none") else "") if b]
        return f"- {i['title']}" + (f" | {' | '.join(bits)}" if bits else "")
    dated = sorted((i for i in items if i["due"]), key=lambda i: i["due"])
    undated = [i for i in items if not i["due"]]
    md = [f"# Apple Reminders (open, not completed)",
          f"Synced from {source} {now.astimezone(TZ_UTAH).strftime('%a %b %-d %-I:%M %p')} Utah time. {len(items)} open.", "",
          "## With a due date (soonest first)"] + [line(i) for i in dated] + ["", "## No due date"] + [line(i) for i in undated]
    REMINDERS_DIR.mkdir(parents=True, exist_ok=True)
    (REMINDERS_DIR / "reminders.md").write_text("\n".join(md) + "\n")
    return len(items)


def reminders():
    try:
        return json.loads(REMINDERS_JSON.read_text())
    except Exception:
        return {"synced_at": None, "count": 0, "items": []}


# ---------- http ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "AtlasDash"

    def log_message(self, fmt, *args):
        pass  # keep the journal quiet; failures still show

    def send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else (
            json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "text" in ctype or "json" in ctype else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def authed(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return COOKIE in c and cookie_ok(c[COOKIE].value)

    def static(self, name, ctype):
        self.send(200, (HERE / name).read_bytes(), ctype)

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path in ("/", "/index.html"):
            return self.static("index.html" if self.authed() else "login.html", "text/html")
        if url.path == "/mac/install.sh":  # no secrets in it; the key is typed in during install
            return self.send(200, (ROOT / "tools" / "mac-reminders" / "install.sh").read_bytes(), "text/plain")
        if url.path == "/manifest.json":
            return self.static("manifest.json", "application/manifest+json")
        if url.path == "/icon.svg":
            return self.static("icon.svg", "image/svg+xml")
        if url.path in ("/icon-180.png", "/icon-192.png", "/icon-512.png", "/apple-touch-icon.png",
                        "/apple-touch-icon-precomposed.png"):
            return self.static("icon-180.png" if "apple" in url.path else url.path[1:], "image/png")
        if not self.authed():
            return self.send(401, {"error": "login required"})
        if url.path == "/api/status":
            return self.send(200, {"time": datetime.now().astimezone().isoformat(),
                                   "host": os.uname().nodename, "system": system_stats(),
                                   "services": services(), "jobs": jobs()})
        if url.path == "/api/costs":
            data = costs_cached()
            return self.send(200, data) if data else self.send(503, {"error": "still counting"})
        if url.path == "/api/logs":
            unit = q.get("unit", [""])[0]
            if unit not in LOG_UNITS:
                return self.send(400, {"error": "unknown unit"})
            n = max(10, min(int(q.get("n", ["150"])[0] or 150), 1000))
            return self.send(200, {"unit": unit, "text": logs(unit, n)})
        if url.path == "/api/canvas":
            return self.send(200, canvas())
        if url.path == "/api/reminders":
            return self.send(200, reminders())
        if url.path == "/api/assignments":
            return self.send(200, assignments())
        self.send(404, {"error": "not found"})

    def reminders_sync(self):
        """Called by the iPhone Shortcut. Auth is the shared key, not the login cookie."""
        key = CFG.get("REMINDERS_KEY", "")
        if not key or not hmac.compare_digest(self.headers.get("X-Atlas-Key", "").encode(), key.encode()):
            time.sleep(0.5)
            return self.send(403, {"error": "bad key"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 500000:
            return self.send(413, {"error": "too big"})
        raw = self.rfile.read(n).decode("utf-8", "replace")
        # TEMP debug: what the Shortcut actually sends (remove once the format is confirmed)
        (ROOT / "state" / "reminders_last_raw.txt").write_text(
            f"content-type: {self.headers.get('Content-Type')}\nlength: {n}\n\n{raw[:4000]}")
        text = raw
        source = "Nate's iPhone"
        try:
            body = json.loads(raw)
            if isinstance(body, list):  # reminders-cli on the Mac
                text, source = cli_to_lines(body), "Nate's Mac"
            elif isinstance(body, dict):
                text = body.get("text") or body.get("reminders") or ""
                if isinstance(text, list):
                    text = "\n".join(map(str, text))
        except json.JSONDecodeError:
            if "text=" in raw[:10]:
                text = parse_qs(raw).get("text", [""])[0]
        count = save_reminders(str(text), source)
        return self.send(200, {"ok": True, "count": count})

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/api/reminders/sync":
            return self.reminders_sync()
        length = min(int(self.headers.get("Content-Length") or 0), 10000)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            body = {}
        if url.path == "/login":
            pw = str(body.get("password", ""))
            time.sleep(0.5)  # slow down guessing
            if hmac.compare_digest(pw.encode(), CFG["DASH_PASSWORD"].encode()):
                return self.send(200, {"ok": True}, headers={"Set-Cookie":
                    f"{COOKIE}={make_cookie()}; Max-Age={SESSION_DAYS * 86400}; Path=/; HttpOnly; SameSite=Lax"})
            return self.send(403, {"error": "wrong password"})
        if url.path == "/logout":
            return self.send(200, {"ok": True}, headers={"Set-Cookie": f"{COOKIE}=; Max-Age=0; Path=/"})
        # JSON-only + custom header: a page on another site can't forge these.
        if not self.authed() or self.headers.get("X-Atlas") != "1":
            return self.send(401, {"error": "login required"})
        unit = str(body.get("unit", ""))
        if url.path == "/api/run" and unit in JOBS:
            out = sh("systemctl", "--user", "start", "--no-block", f"{unit}.service")
            return self.send(200, {"ok": True, "out": out})
        if url.path == "/api/restart" and unit in SERVICES:
            out = sh("systemctl", "--user", "restart", f"{unit}.service", timeout=30)
            return self.send(200, {"ok": True, "out": out})
        self.send(400, {"error": "unknown action or unit"})


def main():
    host = CFG.get("DASH_HOST") or tailscale_ip()
    port = int(CFG.get("DASH_PORT", 8800))
    srv = ThreadingHTTPServer((host, port), Handler)
    costs_cached()  # start the first count now
    print(f"ATLAS dashboard on http://{host}:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
