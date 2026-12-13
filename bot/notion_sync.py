#!/usr/bin/env python3
"""Two-way sync between the scholar database (SQLite) and Nate's Notion
scholarships database. Plain Python, no Claude. (Nate, 2026-12-12)

Uses a Notion internal integration token (NOTION_TOKEN in config/atlas.env)
that can only see the databases Nate shared with it, not his whole Notion.
NOTION_SCHOLAR_DB = the database id (or leave it out: the first database
named "Scholarships" the integration can see is used and remembered).

  pull   Nate's edits in Notion win for Status and "My notes". Rows he adds
         in Notion become new scholarships (the next hunt verifies them).
  push   everything else flows from SQLite to Notion.
  notion_sync.py setup|pull|push|sync
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_bot as core
import scholar_db as sdb

API = "https://api.notion.com/v1"
VERSION = core.CFG.get("NOTION_VERSION", "2022-06-28")
log = core.log

SELECTS = {"Status": sdb.STATUSES, "Stage": sdb.STAGES, "Priority": ["high", "medium", "low"]}
TEXT = {"Amount": "amount", "Deadline note": "deadline_text", "Worth doing": "recommend", "Why": "why",
        "Needs": "needs", "Note": "note", "Opens": "opens", "AI rules": "ai_policy", "Source": "source"}
PROPS = {"Status": {"select": {"options": [{"name": s} for s in sdb.STATUSES]}},
         "Deadline": {"date": {}}, "Stage": {"select": {"options": [{"name": s} for s in sdb.STAGES]}},
         "Fit": {"number": {}}, "Effort": {"number": {}},
         "Priority": {"select": {"options": [{"name": s} for s in SELECTS["Priority"]]}},
         "Link": {"url": {}}, "Found": {"date": {}}, "Draft": {"rich_text": {}}, "My notes": {"rich_text": {}},
         "Scholar ID": {"rich_text": {}}, **{k: {"rich_text": {}} for k in TEXT}}


def token():
    import os
    return core.CFG.get("NOTION_TOKEN") or os.environ.get("NOTION_TOKEN")


def api(method, path, body=None):
    for attempt in range(4):
        req = urllib.request.Request(API + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {token()}", "Notion-Version": VERSION,
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                time.sleep(0.35)  # Notion allows ~3 requests/second
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503) and attempt < 3:
                time.sleep(2 ** attempt * 2)
                continue
            raise RuntimeError(f"Notion {method} {path}: {e.code} {e.read()[:300]!r}")


def db_id():
    db = sdb.connect()
    known = core.CFG.get("NOTION_SCHOLAR_DB") or (db.execute("SELECT value FROM meta WHERE key='notion_db'").fetchone() or [None])[0]
    if known:
        return known.replace("-", "")
    res = api("POST", "/search", {"query": "Scholarships", "filter": {"property": "object", "value": "database"}})
    for r in res.get("results", []):
        title = "".join(t.get("plain_text", "") for t in r.get("title", []))
        if "scholarship" in title.lower():
            db.execute("INSERT OR REPLACE INTO meta VALUES ('notion_db', ?)", (r["id"],))
            db.commit()
            return r["id"].replace("-", "")
    raise RuntimeError("no Notion database named 'Scholarships' is shared with the integration")


def setup():
    """Add any missing properties (keeps Nate's own columns)."""
    d = api("GET", f"/databases/{db_id()}")
    have = d["properties"]
    title_name = next(k for k, v in have.items() if v["type"] == "title")
    if title_name != "Name":
        api("PATCH", f"/databases/{db_id()}", {"properties": {title_name: {"name": "Name"}}})
    missing = {k: v for k, v in PROPS.items() if k not in have}
    if missing:
        api("PATCH", f"/databases/{db_id()}", {"properties": missing})
    return list(missing)


def rt(text):
    text = text or ""
    return [{"type": "text", "text": {"content": text[i:i + 2000]}} for i in range(0, min(len(text), 6000), 2000)]


def plain(prop):
    if not prop:
        return ""
    t = prop.get("type")
    if t in ("rich_text", "title"):
        return "".join(x.get("plain_text") or (x.get("text") or {}).get("content", "") for x in prop[t])
    if t == "select":
        return (prop["select"] or {}).get("name", "")
    if t == "url":
        return prop["url"] or ""
    if t == "number":
        return prop["number"]
    if t == "date":
        return ((prop["date"] or {}).get("start") or "")[:10]
    return ""


def props_for(r):
    p = {"Name": {"title": rt(r["name"])}, "Status": {"select": {"name": r["status"]}},
         "Stage": {"select": {"name": r["stage"]}},
         "Deadline": {"date": {"start": r["deadline"]} if r["deadline"] else None},
         "Found": {"date": {"start": r["found"]} if r["found"] else None},
         "Fit": {"number": r["fit"]}, "Effort": {"number": r["effort"]},
         "Priority": {"select": {"name": r["priority"]} if r["priority"] in SELECTS["Priority"] else None},
         "Link": {"url": r["link"] or None}, "Scholar ID": {"rich_text": rt(r["slug"])},
         "Draft": {"rich_text": rt(f'Ready. Text "/scholar send me the {r["slug"]} draft"' if r["draft"] else "")}}
    for k, col in TEXT.items():
        p[k] = {"rich_text": rt(r[col])}
    return p


def all_pages():
    pages, cursor = [], None
    while True:
        res = api("POST", f"/databases/{db_id()}/query", {"page_size": 100, **({"start_cursor": cursor} if cursor else {})})
        pages += res["results"]
        if not res.get("has_more"):
            return [p for p in pages if not p.get("archived") and not p.get("in_trash")]
        cursor = res["next_cursor"]


def ensure_columns(db):
    cols = {r[1] for r in db.execute("PRAGMA table_info(scholarships)")}
    if "nate_notes" not in cols:
        db.execute("ALTER TABLE scholarships ADD COLUMN nate_notes TEXT DEFAULT ''")


def pull():
    db = sdb.connect()
    ensure_columns(db)
    by_id = {r["notion_id"]: r for r in db.execute("SELECT * FROM scholarships WHERE notion_id IS NOT NULL")}
    changed = 0
    for page in all_pages():
        pr = page["properties"]
        r = by_id.get(page["id"])
        if r is None:
            sid = plain(pr.get("Scholar ID"))
            if sid:
                continue  # linked row we don't have (e.g. after a DB reset); push will relink
            name = plain(pr.get("Name")).strip()
            if not name:
                continue
            try:
                slug = sdb.add(db, {"name": name, "link": plain(pr.get("Link")), "source": "added by Nate in Notion",
                                    "note": "Lead Nate added in Notion; not verified yet."}, kind="lead")
                db.execute("UPDATE scholarships SET notion_id=? WHERE slug=?", (page["id"], slug))
                changed += 1
            except ValueError as e:
                log.info("notion pull: skipped %r (%s)", name, e)
            continue
        if page["last_edited_time"] == r["notion_edited"]:
            continue  # nobody touched it since our last push
        status, notes = plain(pr.get("Status")), plain(pr.get("My notes"))
        if status and status != r["status"] and status in sdb.STATUSES:
            sdb.update(db, r["slug"], {"status": status}, actor="nate (Notion)")
            changed += 1
        if notes != (r["nate_notes"] or ""):
            db.execute("UPDATE scholarships SET nate_notes=? WHERE id=?", (notes, r["id"]))
            sdb.log_event(db, r["id"], "nate_note", f"{r['name']}: Nate's note in Notion: {notes[:300]}")
            changed += 1
        db.execute("UPDATE scholarships SET notion_edited=? WHERE id=?", (page["last_edited_time"], r["id"]))
    db.commit()
    if changed:
        sdb.render_md(db)
    log.info("notion pull: %d changes", changed)
    return changed


def push():
    db = sdb.connect()
    ensure_columns(db)
    if not db.execute("SELECT 1 FROM meta WHERE key='notion_setup'").fetchone():
        log.info("notion setup: added %s", setup())
        db.execute("INSERT OR REPLACE INTO meta VALUES ('notion_setup', ?)", (sdb.now(),))
        db.commit()
    pages = {p["id"]: p for p in all_pages()}
    by_slug = {plain(p["properties"].get("Scholar ID")): p for p in pages.values()}
    n = 0
    for r in db.execute("SELECT * FROM scholarships").fetchall():
        page = pages.get(r["notion_id"]) or by_slug.get(r["slug"])
        props = props_for(r)
        if page is None:
            res = api("POST", "/pages", {"parent": {"database_id": db_id()}, "properties": props})
        else:
            cur = page["properties"]
            same = all(str(plain(cur.get(k)) or "") == str(plain({"type": next(iter(v)), **v}) or "")
                       for k, v in props.items() if cur.get(k))
            if same and page["id"] == r["notion_id"]:
                continue
            res = api("PATCH", f"/pages/{page['id']}", {"properties": props})
        db.execute("UPDATE scholarships SET notion_id=?, notion_edited=? WHERE id=?",
                   (res["id"], res["last_edited_time"], r["id"]))
        db.commit()
        n += 1
    log.info("notion push: %d pages written", n)
    return n


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "sync"
    if cmd == "setup":
        print("added properties:", setup())
    elif cmd == "pull":
        print(pull())
    elif cmd == "push":
        print(push())
    else:
        print("pull", pull(), "push", push())
