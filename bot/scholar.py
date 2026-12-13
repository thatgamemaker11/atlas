#!/usr/bin/env python3
"""Scholar agent runner: a separate Claude agent that owns scholarships.

  scholar.py run             scheduled run (Wed + Sun 03:00): Notion pull, Gmail
                             pass, hunt pass, draft pass, render, Notion push, brief
  scholar.py ask <file>      one /scholar message (queued by ATLAS); replies itself
  scholar.py draft [slug..]  drafting pass only
  scholar.py render          regenerate scholarships.md (+ Notion push)

The agent works in ~/Desktop/ATLAS/scholar with its own CLAUDE.md, memory and
session. Each pass gets only the tools it needs; Gmail and the open web are
never in the same Claude run, and only the drafting pass (no web, no email)
can read Nate's private details. (Nate, 2026-12-12; see docs/scholar-agent-plan.md)
"""

import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_bot as core
import scholar_db as sdb

log = core.log
S = sdb.SCHOLAR
P = lambda p: f"//{str(p).lstrip('/')}"  # absolute path -> permission-rule form
LOCK = core.ROOT / "state" / "scholar.lock"
SESSION_FILE = core.ROOT / "state" / "scholar_session.json"
BRIEF = core.WORKSPACE / "scholarships" / "brief.md"
MAX_DRAFTS_RUN = int(core.CFG.get("ATLAS_SCHOLAR_MAX_DRAFTS", "3"))
MAX_DRAFTS_ASK = 2
MODELS = {"gmail": core.CFG.get("ATLAS_SCHOLAR_GMAIL_MODEL", "haiku"),
          "hunt": core.CFG.get("ATLAS_SCHOLAR_HUNT_MODEL", "sonnet"),
          "ask": core.CFG.get("ATLAS_SCHOLAR_ASK_MODEL", "sonnet"),
          "draft": core.CFG.get("ATLAS_SCHOLAR_DRAFT_MODEL", "opus")}
TIMEOUTS = {"gmail": 10 * 60, "hunt": 45 * 60, "ask": 15 * 60, "draft": 45 * 60}

GMAIL_READ = [f"mcp__claude_ai_Gmail__{t}" for t in ("search_threads", "get_thread", "get_message", "list_labels")]
DB_TOOLS = lambda mode: [f"mcp__scholar_db__{t}" for t in __import__("scholar_db_mcp").MODES[mode]]
NO_PRIVATE = [f"{t}({P(S / 'private')}/**)" for t in ("Read", "Grep", "Glob", "Edit", "Write")]
MEMORY_WRITE = [f"{t}({P(S / 'memory')}/**)" for t in ("Edit", "Write")]


def writes(*rel):
    return [f"{t}({P(S / r)})" for r in rel for t in ("Edit", "Write")]


def mcp_config(mode):
    return json.dumps({"mcpServers": {"scholar_db": {
        "type": "stdio", "command": "python3",
        "args": ["-I", str(Path(__file__).resolve().parent / "scholar_db_mcp.py"), mode]}}})


# Each pass: built-in tools, auto-allowed tools, extra denies, memory on/off.
PASSES = {
    # Email only: no web, no files. Connectors load (non-Gmail ones denied in scholar/.claude/settings.json).
    "gmail": {"tools": ["ToolSearch"], "allowed": ["ToolSearch"] + GMAIL_READ, "deny": NO_PRIVATE,
              "connectors": True, "memory": True},
    # Open web: no email, can't read private/.
    "hunt": {"tools": ["Read", "Glob", "Grep", "Edit", "Write", "WebSearch", "WebFetch", "ToolSearch"],
             "allowed": ["Read", "Glob", "Grep", "WebSearch", "WebFetch", "ToolSearch"] + writes("apps/**") + MEMORY_WRITE,
             "deny": NO_PRIVATE, "memory": True},
    # Nate's /scholar messages: web, no email, can't read private/.
    "ask": {"tools": ["Read", "Glob", "Grep", "Edit", "Write", "WebSearch", "WebFetch", "ToolSearch"],
            "allowed": ["Read", "Glob", "Grep", "WebSearch", "WebFetch", "ToolSearch"] + writes("apps/**") + MEMORY_WRITE,
            "deny": NO_PRIVATE, "memory": True},
    # Private details: no web, no email; writes drafts only. Auto-memory off so
    # private facts never land in memory that the web passes load.
    "draft": {"tools": ["Read", "Glob", "Grep", "Edit", "Write", "ToolSearch"],
              "allowed": ["Read", "Glob", "Grep", "ToolSearch"] + writes("drafts/**", "style/voice.md"),
              "deny": [], "memory": False},
}


def claude(pass_name, prompt, session=None, extra_system=""):
    cfg = PASSES[pass_name]
    settings = {"autoMemoryEnabled": cfg["memory"], "autoMemoryDirectory": str(S / "memory")}
    cmd = [core.CLAUDE_BIN, "-p", prompt, "--output-format", "json",
           "--model", MODELS[pass_name],
           "--tools", ",".join(cfg["tools"]),
           "--allowedTools", ",".join(cfg["allowed"] + DB_TOOLS(pass_name)),
           "--disable-slash-commands",
           "--setting-sources", "project",
           "--settings", json.dumps(settings),
           "--mcp-config", mcp_config(pass_name)]
    if cfg["deny"]:
        cmd += ["--disallowedTools", ",".join(cfg["deny"])]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_DISABLE_AUTO_MEMORY"}
    if not cfg["memory"]:
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    if cfg.get("connectors"):
        env["MCP_CONNECTION_NONBLOCKING"] = "false"
    else:
        cmd.append("--strict-mcp-config")
    if extra_system:
        cmd += ["--append-system-prompt", extra_system]
    if session:
        cmd += ["--resume", session]
    log.info("scholar %s: starting (%s)", pass_name, MODELS[pass_name])
    proc = subprocess.run(cmd, cwd=S, env=env, capture_output=True, text=True,
                          timeout=TIMEOUTS[pass_name], stdin=subprocess.DEVNULL)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError((proc.stderr or proc.stdout or "no output").strip()[-1500:])
    if out.get("is_error"):
        raise RuntimeError(str(out.get("result") or out)[:1500])
    u = out.get("usage") or {}
    denials = out.get("permission_denials") or []
    log.info("scholar %s: done, turns=%s ctx_tokens=%d est=$%.3f denials=%d%s", pass_name, out.get("num_turns"),
             sum(u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")),
             out.get("total_cost_usd") or 0, len(denials),
             f" ({', '.join(sorted({d.get('tool_name', '?') for d in denials}))})" if denials else "")
    return (out.get("result") or "").strip(), out.get("session_id")


def utah_now():
    return datetime.now(sdb.UTAH).strftime("%A %B %-d %Y %-I:%M %p %Z")


def prompt_file(name):
    return (S / "prompts" / f"{name}.md").read_text()


# ---------- delivery ----------

def reply(channel, text, attach=None):
    """channel: {"kind": telegram|imessage|atlas, "chat": id}."""
    kind, chat = channel.get("kind"), channel.get("chat")
    if kind == "stdout":  # testing
        print(f"--- reply ---\n{text}" + (f"\n[attachment: {attach}]" if attach else ""))
        return
    try:
        if kind == "telegram":
            core.send(chat, text)
            if attach:
                core.send_document(chat, attach, content_type="application/pdf")
            return
        if kind == "imessage":
            import linq_bot
            linq_bot.send(chat, text, raise_errors=True)
            if attach:
                linq_bot.send_file(chat, attach, "application/pdf")
            return
    except Exception as e:
        log.warning("scholar reply on %s failed (%s); using notify", kind, e)
    from notify import notify
    notify(text, attach)


PACKET_ORDER = ["checklist.md", "answer-sheet.md", "essays.md", "recommendations.md", "cover-letter.md"]


def packet_pdf(slug, name):
    folder = S / "drafts" / slug
    files = [folder / f for f in PACKET_ORDER if (folder / f).exists()]
    files += sorted(f for f in folder.glob("*.md") if f.name not in PACKET_ORDER)
    md = f"# {name}: application draft\n\nDraft only. Nothing has been submitted. Check every answer before you paste it.\n\n"
    md += "\n\n".join(f.read_text() for f in files)
    tmp = S / "out" / "pdf"  # overwritten each time, so nothing piles up in /tmp
    tmp.mkdir(parents=True, exist_ok=True)
    src = tmp / f"{slug}-draft.md"
    src.write_text(md)
    import outbox
    return outbox.to_pdf(src, tmp)


def deliver_queued_packets(channel):
    send = S / "out" / "send"
    for f in sorted(send.glob("*.json")) if send.exists() else []:
        info = json.loads(f.read_text())
        try:
            reply(channel, f"Draft packet: {info['name']}", packet_pdf(info["slug"], info["name"]))
        except Exception as e:
            log.exception("packet send failed")
            reply(channel, f"Couldn't send the {info['name']} draft ({str(e)[:200]}).")
        f.unlink()


# ---------- passes ----------

def draft_candidates(limit, requested_only=False):
    db = sdb.connect()
    rows = db.execute("SELECT * FROM scholarships WHERE draft_requested=1 ORDER BY COALESCE(deadline,'9999')").fetchall()
    if not requested_only:
        today = sdb.today().isoformat()
        rows += db.execute(
            "SELECT * FROM scholarships WHERE draft_requested=0 AND draft='' AND fit>=4 AND stage='open' "
            "AND status IN ('New','Needs info','Interested','Applying') AND (deadline IS NULL OR deadline>=?) "
            "ORDER BY COALESCE(deadline,'9999')", (today,)).fetchall()
    return [r["slug"] for r in rows][:limit]


def run_drafts(slugs):
    if not slugs:
        return ""
    prompt = (prompt_file("draft") + f"\n\nCurrent time in Utah: {utah_now()}.\nDraft these scholarships, in this order: "
              + ", ".join(slugs) + ". If you run short on time, finish fewer packets well rather than all of them badly.")
    out, _ = claude("draft", prompt)
    return out


def ensure_private():
    p = S / "private" / "personal.md"
    if not p.exists():
        p.write_text(PERSONAL_TEMPLATE)
        p.chmod(0o600)
    sdb.render_answers()


PERSONAL_TEMPLATE = """# Nate's personal details for applications (private)

Only the drafting pass reads this file (it has no web or email access).
It's used to fill in answer sheets. It is never put into a search or a web request.
Fill in what you're comfortable with; leave a line blank to be asked when it's needed.

- Legal name:
- Preferred name:
- Date of birth:
- Permanent address (Carmel):
- School address (Salt Lake City):
- Phone:
- Email for applications:
- Citizenship / residency status:
- Gender:
- Race / ethnicity (as you'd answer on forms):
- High school GPA (weighted / unweighted):
- College GPA (after fall 2026):
- Expected graduation: Spring 2030
- U of U student ID (uNID) if forms ask:
- Parents' education (for first-gen questions):
- Household / financial need notes:
- Military / veteran family:
- Disability (optional):
- Recommenders (name, role, how you know them, email):
"""


def notion(direction):
    if not core.CFG.get("NOTION_TOKEN") and not os.environ.get("NOTION_TOKEN"):
        return
    try:
        import notion_sync
        getattr(notion_sync, direction)()
    except Exception:
        log.exception("notion %s failed", direction)


# ---------- brief for ATLAS's morning brief ----------

def write_brief(header):
    db = sdb.connect()
    ev = db.execute("SELECT e.*, s.slug, s.amount, s.deadline_text, s.recommend, s.fit FROM events e "
                    "LEFT JOIN scholarships s ON s.id=e.scholarship_id WHERE e.briefed=0 ORDER BY e.id").fetchall()
    qs = db.execute("SELECT q.*, s.name AS sname FROM questions q LEFT JOIN scholarships s ON s.id=q.scholarship_id "
                    "WHERE q.briefed=0 AND q.answer IS NULL ORDER BY q.id").fetchall()
    lines = []
    new = [e for e in ev if e["kind"] in ("added", "lead")]
    if new:
        new.sort(key=lambda e: -(e["fit"] or 0))
        lines.append(f"New finds ({len(new)}):")
        for e in new[:6]:
            name = e["text"].split(" (")[0]
            lines.append(f"- {name}: {e['amount'] or '?'}, {e['deadline_text'] or 'no deadline yet'}"
                         + (f". {e['recommend']}" if e["recommend"] else ""))
        if len(new) > 6:
            lines.append(f"- +{len(new) - 6} more in scholarships.md")
    drafted = [e for e in ev if e["kind"] == "drafted"]
    if drafted:
        lines.append("Drafts ready: " + "; ".join(e["text"].split(":")[0] for e in drafted)
                     + ' (say "/scholar send me the <name> draft")')
    for e in ev:
        if e["kind"] in ("email", "status") and "(nate" not in e["text"]:
            lines.append(f"- {e['text']}")
    if qs:
        lines.append("I need from you (reply \"/scholar <answers>\"):")
        lines += [f"{i}. {q['question']}" + (f" (for {q['sname']})" if q["sname"] else "") for i, q in enumerate(qs, 1)]
    db.execute("UPDATE events SET briefed=1 WHERE briefed=0")
    db.execute("UPDATE questions SET briefed=1 WHERE briefed=0 AND answer IS NULL")
    db.commit()
    if lines:
        with BRIEF.open("a") as f:
            f.write(f"{header}\n" + "\n".join(lines) + "\n")
    return lines


# ---------- commands ----------

def lock():
    LOCK.parent.mkdir(exist_ok=True)
    fh = LOCK.open("w")
    fcntl.flock(fh, fcntl.LOCK_EX)  # asks wait for a scheduled run to finish
    return fh


def cmd_run():
    _l = lock()
    ensure_private()
    notion("pull")
    errors = []
    for name in ("gmail", "hunt"):
        try:
            out, _ = claude(name, prompt_file(name) + f"\n\nCurrent time in Utah: {utah_now()}.")
            log.info("scholar %s result: %s", name, out[:1000])
        except Exception as e:
            log.exception("scholar %s failed", name)
            errors.append(f"{name}: {str(e)[:150]}")
    try:
        log.info("scholar draft result: %s", run_drafts(draft_candidates(MAX_DRAFTS_RUN))[:1000])
    except Exception as e:
        log.exception("scholar draft failed")
        errors.append(f"draft: {str(e)[:150]}")
    sdb.render_md()
    notion("push")
    write_brief(f"Scholar agent ({datetime.now(sdb.UTAH):%a %b %-d} run):")
    if errors:
        from notify import notify
        notify("Scholar agent: part of tonight's run failed (" + "; ".join(errors)
               + "). Check: journalctl --user -u atlas-scholar")


def cmd_ask(qfile):
    q = json.loads(Path(qfile).read_text())
    channel = q.get("channel") or {"kind": "atlas"}
    _l = lock()
    ensure_private()
    notion("pull")
    msg = q["message"]
    if msg.strip().lower() in ("new", "/new"):
        SESSION_FILE.unlink(missing_ok=True)
        reply(channel, "Scholar agent: fresh conversation started.")
        Path(qfile).unlink(missing_ok=True)
        return
    try:
        state = json.loads(SESSION_FILE.read_text())
    except Exception:
        state = {}
    if state.get("ts", 0) < datetime.now().timestamp() - 3 * 86400:
        state = {}  # sessions older than 3 days start fresh (memory carries what matters)
    open_qs = sdb.connect().execute("SELECT id, question FROM questions WHERE answer IS NULL").fetchall()
    context = (f"Current time in Utah: {utah_now()}. Message relayed by "
               + ("ATLAS (Nate's assistant, on his behalf)" if q.get("from") == "atlas" else "Nate via /scholar")
               + (". Open questions for Nate: " + "; ".join(f"#{r['id']} {r['question']}" for r in open_qs) if open_qs else "")
               + f"\n\nNate's message:\n{msg}")
    try:
        try:
            out, sid = claude("ask", context, state.get("session"), extra_system=prompt_file("ask"))
        except RuntimeError:
            if not state.get("session"):
                raise
            out, sid = claude("ask", context, None, extra_system=prompt_file("ask"))
        SESSION_FILE.write_text(json.dumps({"session": sid, "ts": datetime.now().timestamp()}))
        reply(channel, out or "(no reply)")
        deliver_queued_packets(channel)
        slugs = draft_candidates(MAX_DRAFTS_ASK, requested_only=True)
        if slugs:
            result = run_drafts(slugs)
            log.info("scholar ask-draft result: %s", result[:1000])
            db = sdb.connect()
            for slug in slugs:
                r = sdb.get(db, slug)
                if r["draft"]:
                    reply(channel, f"Draft packet: {r['name']}", packet_pdf(slug, r["name"]))
            qs = db.execute("SELECT q.question, s.name FROM questions q JOIN scholarships s ON s.id=q.scholarship_id "
                            f"WHERE q.answer IS NULL AND q.briefed=0 AND s.slug IN ({','.join('?' * len(slugs))})",
                            slugs).fetchall()
            if qs:
                reply(channel, "To finish the draft I need:\n" + "\n".join(f"- {r['question']}" for r in qs)
                      + '\nReply "/scholar <answers>".')
                db.execute("UPDATE questions SET briefed=1 WHERE answer IS NULL AND briefed=0 AND scholarship_id IN "
                           f"(SELECT id FROM scholarships WHERE slug IN ({','.join('?' * len(slugs))}))", slugs)
                db.commit()
        db = sdb.connect()  # what the reply already covered isn't repeated in the morning brief
        db.execute("UPDATE events SET briefed=1 WHERE briefed=0 AND kind IN ('status','drafted')")
        db.commit()
    except subprocess.TimeoutExpired:
        reply(channel, "Scholar agent: that took too long, so I stopped it. Try a smaller request.")
    except Exception as e:
        log.exception("scholar ask failed")
        reply(channel, f"Scholar agent error: {str(e)[:300]}")
    finally:
        sdb.render_md()
        notion("push")
        Path(qfile).unlink(missing_ok=True)


def enqueue(message, channel, files=()):
    """Called by the Telegram/iMessage bots for '/scholar ...': runs in the background."""
    qdir = S / "queue"
    qdir.mkdir(exist_ok=True)
    if files:
        message += "\n\n[Nate attached: " + ", ".join(str(f) for f in files) + "]"
    f = qdir / f"{datetime.now().strftime('%Y%m%d%H%M%S%f')}.json"
    f.write_text(json.dumps({"message": message, "channel": channel, "from": "nate"}))
    subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--unit", f"atlas-scholar-ask-{f.stem}",
                    "--setenv=PATH=/home/luna/.local/bin:/usr/local/bin:/usr/bin:/bin",
                    "/usr/bin/python3", "-I", str(Path(__file__).resolve()), "ask", str(f)],
                   check=True, timeout=30)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "run":
        cmd_run()
    elif cmd == "ask":
        cmd_ask(sys.argv[2])
    elif cmd == "draft":
        _l = lock()
        ensure_private()
        print(run_drafts(sys.argv[2:] or draft_candidates(MAX_DRAFTS_RUN)))
        sdb.render_md()
        notion("push")
    elif cmd == "render":
        print(sdb.render_md()[:500])
        notion("push")
    elif cmd == "brief":
        print("\n".join(write_brief("Scholar agent:")))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
