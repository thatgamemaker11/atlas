#!/usr/bin/env python3
"""stdio MCP server: the scholar agent's only way to change its database.

Started with one mode argument; each mode exposes only the tools that pass
needs (Nate, 2026-12-12):
  atlas  normal ATLAS: ask_scholar only (hands a message to the scholar agent)
  gmail  Gmail pass: read the list, record email evidence, add leads
  hunt   web search pass: add/update/filter, ask Nate questions
  draft  drafting pass: read, record drafts, ask questions
  ask    a /scholar conversation: everything except drafting itself
Answers Nate gives are never returned by any tool (only the draft pass,
which has no web access, reads them from private/answers.md).
"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scholar_db as sdb

MODE = sys.argv[1] if len(sys.argv) > 1 else "ask"
QUEUE = sdb.SCHOLAR / "queue"
SEND = sdb.SCHOLAR / "out" / "send"

SUMMARY_COLS = ("slug", "name", "amount", "deadline_text", "stage", "status", "fit", "effort", "priority", "draft")


def j(x):
    return json.dumps(x, indent=1, ensure_ascii=False)


def t_list(a):
    db = sdb.connect()
    q, params = "SELECT * FROM scholarships", []
    conds = []
    if a.get("status"):
        conds.append("status=?"); params.append(a["status"])
    if a.get("stage"):
        conds.append("stage=?"); params.append(a["stage"])
    if a.get("text"):
        conds.append("(name LIKE ? OR why LIKE ? OR note LIKE ?)"); params += [f"%{a['text']}%"] * 3
    if conds:
        q += " WHERE " + " AND ".join(conds)
    rows = db.execute(q + " ORDER BY COALESCE(deadline,'9999'), id", params).fetchall()
    out = [{k: r[k] for k in SUMMARY_COLS} | {"section": sdb.section(r)} for r in rows]
    return j(out) if out else "No scholarships match."


def t_get(a):
    r = sdb.get(sdb.connect(), a["slug"])
    d = {k: r[k] for k in r.keys() if k not in ("notion_id", "notion_edited")}
    app = sdb.SCHOLAR / "apps" / f"{r['slug']}.md"
    d["application_notes_file"] = f"apps/{r['slug']}.md" if app.exists() else None
    return j(d)


FIELD_DESC = {
    "name": "Official award name", "amount": "e.g. '$2,500' or '$500–$5,000, renewable'",
    "deadline": "ISO date (YYYY-MM-DD) of the next real deadline, only if verified",
    "deadline_text": "how to show it, e.g. 'due Feb 1, 2027' or 'expected Feb 2027'",
    "stage": "open (can apply now) | upcoming (opens later this year) | future (not eligible yet) | closed",
    "fit": "1-5", "effort": "1-5", "priority": "high | medium | low",
    "status": "New | Needs info | Drafted | Closed (agent); Nate's statuses can't be set here",
    "why": "one line: why he qualifies", "needs": "one line: essays/recs/transcript/membership",
    "note": "caveats, verification gaps", "opens": "when it opens (upcoming/future)",
    "link": "official page URL", "source": "where found, e.g. 'from email by X'",
    "ai_policy": "what the award says about AI-written work; '' if nothing stated",
    "recommend": "short 'worth doing?' verdict for Nate, e.g. 'Yes: strong fit, 1 essay' or 'Skip: need-based'",
}


def fields_schema(required=()):
    return {"type": "object", "properties": {k: {"type": "integer" if k in ("fit", "effort") else "string",
                                                 "description": v} for k, v in FIELD_DESC.items()},
            "required": list(required)}


def t_add(a):
    db = sdb.connect()
    slug = sdb.add(db, a)
    db.commit()
    return f"Added as {slug}."


def t_update(a):
    db = sdb.connect()
    slug = a.pop("slug")
    sdb.update(db, slug, a, actor="agent")
    db.commit()
    return f"Updated {slug}."


def t_nate_status(a):
    db = sdb.connect()
    sdb.update(db, a["slug"], {"status": a["status"]}, actor="nate")
    db.commit()
    return f"{a['slug']} is now {a['status']}."


def t_email_update(a):
    """Gmail evidence: may move a scholarship to Submitted/Won/Lost/Closed, plus a note."""
    db = sdb.connect()
    r = sdb.get(db, a["slug"])
    st = a.get("status")
    if st and st not in ("Submitted", "Won", "Lost", "Closed"):
        raise ValueError("email evidence can only set Submitted, Won, Lost or Closed")
    note = (a.get("evidence") or "")[:300]
    if st and st != r["status"]:
        sdb.update(db, a["slug"], {"status": st}, actor="email")
    sdb.log_event(db, r["id"], "email", f"{r['name']}: {note}")
    db.commit()
    return "Recorded."


def t_lead(a):
    db = sdb.connect()
    fields = {"name": a["name"][:150], "link": (a.get("link") or "")[:300],
              "note": "Lead from email, not verified yet: " + (a.get("note") or "")[:300],
              "source": "from email", "stage": "open"}
    slug = sdb.add(db, fields, kind="lead")
    db.commit()
    return f"Lead added as {slug}; the hunt pass will verify it."


def t_filtered(a):
    db = sdb.connect()
    run = a.get("run") or sdb.today().isoformat()
    for item in a["items"]:
        db.execute("INSERT INTO filtered (run, text) VALUES (?, ?)", (run, item))
    db.commit()
    return f"Recorded {len(a['items'])} filtered items."


def t_question(a):
    db = sdb.connect()
    sid = sdb.get(db, a["slug"])["id"] if a.get("slug") else None
    qn = a["question"].strip()
    for q in db.execute("SELECT id, question FROM questions WHERE answer IS NULL"):
        if q["question"].strip().lower() == qn.lower():
            return f"Already asked (question {q['id']}); still waiting for Nate."
    cur = db.execute("INSERT INTO questions (scholarship_id, question, why, asked_at) VALUES (?,?,?,?)",
                     (sid, qn, a.get("why", ""), sdb.now()))
    if sid:
        r = db.execute("SELECT * FROM scholarships WHERE id=?", (sid,)).fetchone()
        if r["status"] == "New":
            sdb.update(db, r["slug"], {"status": "Needs info"})
    db.commit()
    return f"Question {cur.lastrowid} queued; ATLAS will ask Nate."


def t_questions(a):
    db = sdb.connect()
    rows = db.execute("SELECT q.id, q.question, q.why, q.asked_at, s.slug FROM questions q "
                      "LEFT JOIN scholarships s ON s.id=q.scholarship_id WHERE q.answer IS NULL ORDER BY q.id").fetchall()
    return j([dict(r) for r in rows]) if rows else "No open questions."


def t_answer(a):
    sdb.answer_question(sdb.connect(), a["id"], a["answer"])
    return "Saved to Nate's answers (private). Any scholarship waiting only on this will be drafted next."


def t_fact(a):
    """Nate volunteers a fact with no open question."""
    sdb.save_fact(sdb.connect(), a["topic"], a["fact"])
    return "Saved to Nate's answers (private)."


def t_request_draft(a):
    db = sdb.connect()
    r = sdb.get(db, a["slug"])
    db.execute("UPDATE scholarships SET draft_requested=1 WHERE id=?", (r["id"],))
    db.commit()
    return f"Draft queued for {r['slug']}; it runs (with Opus) right after this conversation and Nate gets it."


def t_record_draft(a):
    db = sdb.connect()
    r = sdb.get(db, a["slug"])
    folder = sdb.SCHOLAR / "drafts" / r["slug"]
    if not (folder / "answer-sheet.md").exists():
        raise ValueError(f"write drafts/{r['slug']}/answer-sheet.md first")
    db.execute("UPDATE scholarships SET draft=?, draft_requested=0, updated_at=? WHERE id=?",
               (f"drafts/{r['slug']}/", sdb.now(), r["id"]))
    if r["status"] in ("New", "Needs info") and not a.get("missing_info"):
        sdb.update(db, r["slug"], {"status": "Drafted"})
    sdb.log_event(db, r["id"], "drafted", f"{r['name']}: {a.get('summary', '')[:300]}")
    db.commit()
    return "Draft recorded."


def t_send(a):
    r = sdb.get(sdb.connect(), a["slug"])
    folder = sdb.SCHOLAR / "drafts" / r["slug"]
    if not folder.exists():
        raise ValueError("no draft for that scholarship yet")
    SEND.mkdir(parents=True, exist_ok=True)
    (SEND / f"{r['slug']}.json").write_text(json.dumps({"slug": r["slug"], "name": r["name"]}))
    return "The draft packet will be sent to Nate after your reply."


def t_ask_scholar(a):
    QUEUE.mkdir(parents=True, exist_ok=True)
    f = QUEUE / f"{time.time_ns()}.json"
    f.write_text(json.dumps({"message": a["message"][:4000], "from": "atlas"}))
    subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--unit", f"atlas-scholar-ask-{f.stem}",
                    "--setenv=PATH=/home/luna/.local/bin:/usr/local/bin:/usr/bin:/bin",
                    "/usr/bin/python3", "-I", str(Path(__file__).resolve().parent / "scholar.py"), "ask", str(f)],
                   check=True, timeout=30)
    return "Handed to the scholar agent. It texts Nate the result itself (usually a few minutes)."


SLUG = {"slug": {"type": "string"}}
T = {
    "list_scholarships": ("List tracked scholarships (summary). Filters optional.",
                          {"type": "object", "properties": {"status": {"type": "string"}, "stage": {"type": "string"},
                                                            "text": {"type": "string"}}}, t_list),
    "get_scholarship": ("Full record for one scholarship.", {"type": "object", "properties": SLUG, "required": ["slug"]}, t_get),
    "add_scholarship": ("Add a NEW scholarship (refused if the name or link is already tracked).",
                        fields_schema(["name"]), t_add),
    "update_scholarship": ("Change fields of a tracked scholarship. Can't override a status Nate set.",
                           {**fields_schema(["slug"]), "properties": {**SLUG, **fields_schema()["properties"]}}, t_update),
    "set_status_for_nate": ("Set a status because NATE just asked for it in this conversation "
                            "(Interested, Applying, Submitted, Won, Lost, Skip, or back to New).",
                            {"type": "object", "properties": {**SLUG, "status": {"type": "string", "enum": sdb.STATUSES}},
                             "required": ["slug", "status"]}, t_nate_status),
    "record_email_update": ("Record what a scholarship email says. Optional status: Submitted, Won, Lost or Closed.",
                            {"type": "object", "properties": {**SLUG, "status": {"type": "string"},
                                                              "evidence": {"type": "string", "description": "sender, date, one-line summary"}},
                             "required": ["slug", "evidence"]}, t_email_update),
    "add_lead_from_email": ("Add a scholarship lead mentioned in an email (verified later by the web pass).",
                            {"type": "object", "properties": {"name": {"type": "string"}, "link": {"type": "string"},
                                                              "note": {"type": "string"}}, "required": ["name"]}, t_lead),
    "record_filtered": ("Record finds you rejected this run (shown under 'Filtered out'). One line each: '<name>: <reason>'.",
                        {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "string"}}},
                         "required": ["items"]}, t_filtered),
    "ask_nate": ("Queue a question for Nate (ATLAS asks him). Use for any fact you'd otherwise have to guess.",
                 {"type": "object", "properties": {"question": {"type": "string"}, "why": {"type": "string"}, **SLUG},
                  "required": ["question"]}, t_question),
    "list_open_questions": ("Questions still waiting for Nate's answer.", {"type": "object", "properties": {}}, t_questions),
    "save_answer": ("Save Nate's answer to an open question (by id).",
                    {"type": "object", "properties": {"id": {"type": "integer"}, "answer": {"type": "string"}},
                     "required": ["id", "answer"]}, t_answer),
    "save_fact": ("Save a fact Nate told you that no open question covers (e.g. GPA, a new award he won).",
                  {"type": "object", "properties": {"topic": {"type": "string"}, "fact": {"type": "string"}},
                   "required": ["topic", "fact"]}, t_fact),
    "request_draft": ("Queue a full application draft for a scholarship (written by the drafting pass).",
                      {"type": "object", "properties": SLUG, "required": ["slug"]}, t_request_draft),
    "record_draft": ("Mark a draft packet as written (after writing drafts/<slug>/answer-sheet.md etc.).",
                     {"type": "object", "properties": {**SLUG, "summary": {"type": "string"},
                                                       "missing_info": {"type": "boolean", "description": "true if placeholders still need Nate's answers"}},
                      "required": ["slug", "summary"]}, t_record_draft),
    "send_draft_to_nate": ("Send an existing draft packet to Nate after your reply.",
                           {"type": "object", "properties": SLUG, "required": ["slug"]}, t_send),
    "ask_scholar": ("Hand a scholarship request to the separate scholar agent (finding, tracking, status changes, "
                    "drafting applications, answering its questions). It replies to Nate directly.",
                    {"type": "object", "properties": {"message": {"type": "string", "description": "Nate's request, in his words"}},
                     "required": ["message"]}, t_ask_scholar),
}
READ = ["list_scholarships", "get_scholarship"]
MODES = {
    "atlas": ["ask_scholar"],
    "gmail": READ + ["record_email_update", "add_lead_from_email"],
    "hunt": READ + ["add_scholarship", "update_scholarship", "record_filtered", "ask_nate", "list_open_questions"],
    "draft": READ + ["update_scholarship", "ask_nate", "list_open_questions", "record_draft"],
    "ask": READ + ["add_scholarship", "update_scholarship", "set_status_for_nate", "record_filtered", "ask_nate",
                   "list_open_questions", "save_answer", "save_fact", "request_draft", "send_draft_to_nate"],
}
ENABLED = MODES[MODE]


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "scholar_db", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": T[n][0], "inputSchema": T[n][1]} for n in ENABLED]}
    elif method == "tools/call":
        p = msg.get("params", {})
        try:
            if p.get("name") not in ENABLED:
                raise ValueError(f"tool {p.get('name')} not available in {MODE} mode")
            text, err = T[p["name"]][2](dict(p.get("arguments") or {})), False
        except Exception as e:
            text, err = f"Error: {e}", True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            resp = handle(json.loads(line))
        except Exception as e:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
