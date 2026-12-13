"""Scholar agent database (SQLite): the one source of truth for scholarships.

scholarships.md (read by ATLAS and Nate) and the Notion database are both
generated from here. Claude never edits this file directly: it goes through
bot/scholar_db_mcp.py. Stdlib only. (Nate, 2026-12-12)
"""

import re
import sqlite3
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
SCHOLAR = ROOT / "scholar"
DB_PATH = SCHOLAR / "db" / "scholarships.db"
LIST_MD = ROOT / "workspace" / "scholarships" / "scholarships.md"
ANSWERS_MD = SCHOLAR / "private" / "answers.md"
UTAH = ZoneInfo("America/Denver")

STATUSES = ["New", "Needs info", "Drafted", "Interested", "Applying", "Submitted", "Won", "Lost", "Skip", "Closed"]
# Statuses only Nate sets (from ATLAS, /scholar or Notion). The agent never
# overwrites them, except Gmail evidence moving one to Submitted/Won/Lost.
NATE_STATUSES = {"Interested", "Applying", "Submitted", "Won", "Lost", "Skip"}
STAGES = ["open", "upcoming", "future", "closed"]
FIELDS = ["name", "amount", "deadline", "deadline_text", "stage", "fit", "effort", "priority", "status",
          "why", "needs", "note", "opens", "link", "found", "source", "ai_policy", "recommend", "draft"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS scholarships (
  id INTEGER PRIMARY KEY,
  slug TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  amount TEXT DEFAULT '',
  deadline TEXT,              -- ISO date of the next real deadline, if known
  deadline_text TEXT DEFAULT '', -- as shown: 'due Feb 1, 2027', 'expected Feb 2027'
  stage TEXT DEFAULT 'open',  -- open | upcoming | future | closed (eligibility timing)
  fit INTEGER, effort INTEGER, priority TEXT DEFAULT '',
  status TEXT DEFAULT 'New',
  why TEXT DEFAULT '', needs TEXT DEFAULT '', note TEXT DEFAULT '', opens TEXT DEFAULT '',
  link TEXT DEFAULT '', found TEXT, source TEXT DEFAULT '',
  ai_policy TEXT DEFAULT '',  -- what the award says about AI-written work
  recommend TEXT DEFAULT '',  -- agent's 'worth doing' note for Nate
  draft TEXT DEFAULT '',      -- drafts/<slug>/ when a packet exists
  draft_requested INTEGER DEFAULT 0,
  notion_id TEXT, notion_edited TEXT,
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts TEXT, scholarship_id INTEGER, kind TEXT, text TEXT, briefed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS filtered (id INTEGER PRIMARY KEY, run TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY, scholarship_id INTEGER, question TEXT, why TEXT,
  asked_at TEXT, briefed INTEGER DEFAULT 0, answer TEXT, answered_at TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def now():
    return datetime.now(UTAH).isoformat(timespec="seconds")


def today():
    return datetime.now(UTAH).date()


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def slugify(name):
    s = re.sub(r"\(.*?\)", "", name.split(" — ")[0]).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:60] or "scholarship"


def norm_link(link):
    return re.sub(r"^https?://(www\.)?", "", (link or "").strip().lower()).rstrip("/")


def find_duplicate(db, name, link):
    nl, nn = norm_link(link), re.sub(r"[^a-z0-9]", "", name.lower())
    for r in db.execute("SELECT * FROM scholarships"):
        if (nl and norm_link(r["link"]) == nl) or re.sub(r"[^a-z0-9]", "", r["name"].lower()) == nn:
            return r
    return None


def log_event(db, sid, kind, text):
    db.execute("INSERT INTO events (ts, scholarship_id, kind, text) VALUES (?,?,?,?)", (now(), sid, kind, text))


def get(db, slug):
    r = db.execute("SELECT * FROM scholarships WHERE slug=?", (slug,)).fetchone()
    if not r:
        raise ValueError(f"no scholarship with slug {slug!r}")
    return r


def add(db, fields, kind="added"):
    name = (fields.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    dup = find_duplicate(db, name, fields.get("link"))
    if dup:
        raise ValueError(f"already tracked as {dup['slug']!r} ({dup['name']}); update it instead")
    slug, n = slugify(name), 2
    while db.execute("SELECT 1 FROM scholarships WHERE slug=?", (slug,)).fetchone():
        slug, n = f"{slugify(name)}-{n}", n + 1
    row = {k: fields.get(k) for k in FIELDS if fields.get(k) is not None}
    row.setdefault("status", "New")
    row.setdefault("stage", "open")
    row.setdefault("found", today().isoformat())
    check(row)
    row.update(slug=slug, created_at=now(), updated_at=now())
    cols = ",".join(row)
    cur = db.execute(f"INSERT INTO scholarships ({cols}) VALUES ({','.join('?' * len(row))})", list(row.values()))
    log_event(db, cur.lastrowid, kind, f"{name} ({row.get('amount', '')}; {row.get('deadline_text', '')})")
    return slug


def check(row):
    if "status" in row and row["status"] not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    if "stage" in row and row["stage"] not in STAGES:
        raise ValueError(f"stage must be one of {STAGES}")
    if row.get("deadline"):
        date.fromisoformat(row["deadline"])
    for k in ("fit", "effort"):
        if row.get(k) is not None and not (1 <= int(row[k]) <= 5):
            raise ValueError(f"{k} must be 1-5")


def update(db, slug, fields, actor="agent"):
    r = get(db, slug)
    row = {k: v for k, v in fields.items() if k in FIELDS and k != "name" or (k == "name" and v)}
    if "status" in row and actor == "agent" and r["status"] in NATE_STATUSES and row["status"] != r["status"]:
        raise ValueError(f"status is {r['status']!r}, set by Nate; the agent can't change it")
    if "status" in row and actor == "agent" and row["status"] in NATE_STATUSES:
        raise ValueError(f"only Nate sets {row['status']!r}")
    check(row)
    if not row:
        return
    row["updated_at"] = now()
    db.execute(f"UPDATE scholarships SET {','.join(k + '=?' for k in row)} WHERE id=?", [*row.values(), r["id"]])
    if "status" in row and row["status"] != r["status"]:
        log_event(db, r["id"], "status", f"{r['name']}: {r['status']} -> {row['status']} ({actor})")


# ---------- scholarships.md ----------

def section(r):
    if r["status"] in ("Applying", "Submitted", "Won", "Lost"):
        return "applied"
    past = r["deadline"] and date.fromisoformat(r["deadline"]) < today()
    if r["status"] in ("Skip", "Closed") or r["stage"] == "closed" or (past and r["stage"] == "open"):
        return "closed"
    return r["stage"]


SECTIONS = [("open", "Apply now (open, eligible, sorted by deadline)"), ("upcoming", "Upcoming (opens later this year)"),
            ("future", "Future (not eligible yet)"), ("applied", "Applied / in progress"),
            ("closed", "Closed / missed / not eligible")]


def fmt_date(iso):
    d = date.fromisoformat(iso)
    return f"{d:%b} {d.day}, {d.year}"


def entry_md(r):
    head = f"### {r['name']}" + (f" — {r['amount']}" if r["amount"] else "") + \
           (f" · {r['deadline_text']}" if r["deadline_text"] else "")
    score = []
    if r["fit"]:
        score.append(f"Fit {r['fit']}/5")
    if r["effort"]:
        score.append(f"Effort {r['effort']}/5")
    if r["priority"]:
        score.append(f"Priority {r['priority']}")
    score.append(f"Status: {r['status']}")
    lines = [head, " · ".join(score)]
    for label, key in (("Why", "why"), ("Needs", "needs"), ("Note", "note"), ("Opens", "opens"),
                       ("Worth doing", "recommend"), ("AI rules", "ai_policy")):
        if r[key]:
            lines.append(f"{label}: {r[key]}")
    if r["draft"]:
        lines.append(f"Draft: ready ({r['draft']}); ask \"/scholar send me the {r['slug']} draft\"")
    if r["link"]:
        lines.append(f"Link: {r['link']}")
    if r["found"]:
        lines.append(f"Found: {fmt_date(r['found'])}" + (f" ({r['source']})" if r["source"] else ""))
    return "\n".join(lines)


def render_md(db=None):
    db = db or connect()
    rows = db.execute("SELECT * FROM scholarships").fetchall()
    by = {k: [] for k, _ in SECTIONS}
    for r in rows:
        by[section(r)].append(r)
    by["open"].sort(key=lambda r: (r["deadline"] or "9999", r["id"]))
    for k in ("upcoming", "future", "applied", "closed"):
        by[k].sort(key=lambda r: (r["deadline"] or "9999", r["id"]))
    d = today()
    out = ["# Nate's Scholarships",
           f"Last updated: {d:%b} {d.day}, {d.year} · {len(rows)} tracked",
           "(Generated by the scholar agent. Don't edit by hand: use /scholar, or change Status in Notion.)", ""]
    for k, title in SECTIONS:
        out.append(f"## {title}")
        for r in by[k]:
            out += [entry_md(r), ""]
        if not by[k]:
            out.append("")
    run = db.execute("SELECT run FROM filtered ORDER BY id DESC LIMIT 1").fetchone()
    out.append("## Filtered out (last run only)")
    if run:
        out += [f"- {f['text']}" for f in db.execute("SELECT text FROM filtered WHERE run=? ORDER BY id", (run["run"],))]
    text = "\n".join(out).rstrip() + "\n"
    LIST_MD.parent.mkdir(parents=True, exist_ok=True)
    tmp = LIST_MD.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(LIST_MD)
    return text


def render_answers(db=None):
    """Nate's answers to the agent's questions -> private/answers.md (draft pass reads it)."""
    db = db or connect()
    rows = db.execute("SELECT q.*, s.name AS sname FROM questions q LEFT JOIN scholarships s ON s.id=q.scholarship_id "
                      "WHERE answer IS NOT NULL ORDER BY q.id").fetchall()
    out = ["# Nate's answers to the scholar agent's questions", "(Facts straight from Nate. Use them; never ask again.)", ""]
    for q in rows:
        out.append(f"- Q: {q['question']}" + (f" (for {q['sname']})" if q["sname"] else ""))
        out.append(f"  A: {q['answer']}  [{q['answered_at'][:10]}]")
    ANSWERS_MD.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ANSWERS_MD.write_text("\n".join(out) + "\n")
    ANSWERS_MD.chmod(0o600)


def answer_question(db, qid, answer):
    """Save Nate's answer; when a scholarship has no open questions left, queue a redraft."""
    answer = (answer or "").strip()
    if not answer:
        raise ValueError("answer is empty")
    q = db.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
    if not q:
        raise ValueError(f"no question {qid}")
    db.execute("UPDATE questions SET answer=?, answered_at=? WHERE id=?", (answer[:4000], now(), qid))
    redraft = None
    if q["scholarship_id"]:
        r = db.execute("SELECT * FROM scholarships WHERE id=?", (q["scholarship_id"],)).fetchone()
        left = db.execute("SELECT COUNT(*) FROM questions WHERE scholarship_id=? AND answer IS NULL", (r["id"],)).fetchone()[0]
        if not left and r["status"] == "Needs info":
            db.execute("UPDATE scholarships SET draft_requested=1 WHERE id=?", (r["id"],))
            redraft = r["slug"]
    db.commit()
    render_answers(db)
    return redraft


def save_fact(db, topic, fact):
    if not (topic or "").strip() or not (fact or "").strip():
        raise ValueError("topic and fact are required")
    db.execute("INSERT INTO questions (question, why, asked_at, briefed, answer, answered_at) VALUES (?,?,?,?,?,?)",
               (topic.strip()[:300], "told by Nate", now(), 1, fact.strip()[:4000], now()))
    db.commit()
    render_answers(db)


# ---------- one-time import of the old hand-written list ----------

MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"


def parse_date(text):
    m = re.search(rf"\b({MONTHS})[a-z]*\.? (\d{{1,2}}), (\d{{4}})", text or "")
    return datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%b %d %Y").date().isoformat() if m else None


def import_md(path):
    db = connect()
    if db.execute("SELECT COUNT(*) FROM scholarships").fetchone()[0]:
        raise SystemExit("database already has scholarships; import refused")
    stage_of = {"Apply now": "open", "Upcoming": "upcoming", "Future": "future", "Applied": "open", "Closed": "closed"}
    stage, cur, n = "open", None, 0

    def flush():
        nonlocal n
        if cur:
            add(db, cur, kind="imported")
            n += 1

    filtered = False
    for line in Path(path).read_text().splitlines():
        if line.startswith("## "):
            flush()
            cur = None
            filtered = line.startswith("## Filtered")
            stage = next((v for k, v in stage_of.items() if line[3:].startswith(k)), stage)
        elif filtered and line.startswith("- "):
            db.execute("INSERT INTO filtered (run, text) VALUES ('import', ?)", (line[2:],))
        elif line.startswith("### "):
            flush()
            head = line[4:]
            name, _, rest = head.rpartition(" — ") if " — " in head else (head, "", "")
            amount, _, dl = rest.rpartition(" · ") if " · " in rest else (rest, "", "")
            real = dl.startswith("due") or dl.startswith("priority deadline")
            cur = {"name": name, "amount": amount, "deadline_text": dl, "stage": stage,
                   "deadline": parse_date(dl) if real else None}
        elif cur is not None and line.strip():
            m = re.match(r"Fit (\d)/5.*?Effort (\d)/5 · Priority (\w+) · Status: (.+)$", line)
            if m:
                cur.update(fit=int(m[1]), effort=int(m[2]), priority=m[3], status=m[4].strip())
                continue
            key, _, val = line.partition(": ")
            k = {"Why": "why", "Needs": "needs", "Note": "note", "Opens": "opens", "Link": "link"}.get(key)
            if k:
                cur[k] = val
            elif key == "Found":
                cur["found"] = parse_date(val) or today().isoformat()
                src = re.search(r"\((.*)\)", val)
                if src:
                    cur["source"] = src[1]
    flush()
    db.execute("INSERT OR REPLACE INTO meta VALUES ('imported_from', ?)", (str(path),))
    db.execute("UPDATE events SET briefed=1")  # don't announce old entries as new
    db.commit()
    return n


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["import"]:
        print("imported", import_md(sys.argv[2]))
        print(render_md()[:300])
    elif sys.argv[1:2] == ["render"]:
        print(render_md())
