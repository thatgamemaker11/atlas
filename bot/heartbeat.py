#!/usr/bin/env python3
"""Run a scheduled ATLAS job (heartbeat) and push the result to Telegram.

Usage: heartbeat.py <job>      e.g. heartbeat.py scholarships

Each job's instructions live in workspace/jobs/<job>.md (editable without
touching code). Each job gets its own minimal tool set below. A job whose
final reply is exactly NOTHING stays silent.
"""

import json
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import atlas_bot as core
from notify import notify

W = core.WORKSPACE


# Read-only: explicit allow-list so write tools added to core.GOOGLE_ALLOWED
# never leak into unattended jobs.
_READ_SUFFIXES = ("search_threads", "get_thread", "get_message", "list_labels",
                  "list_drafts", "get_draft", "list_calendars", "list_events",
                  "get_event", "search_events", "suggest_time", "search_files",
                  "list_recent_files", "get_file_metadata", "read_file_content",
                  "read_doc")
GOOGLE_READ = [t for t in core.GOOGLE_ALLOWED if t.split("__")[-1] in _READ_SUFFIXES]
UTAH = ZoneInfo("America/Denver")
CANVAS_CHANGES = W / "canvas" / "changes.md"  # written by canvas_sync.py


def scoped(paths):
    return [f"{t}(//{str(W / p).lstrip('/')})" for p in paths for t in ("Edit", "Write")]


JOBS = {
    # Reads the open web, so it gets NO connectors, no shell, and can only
    # write its own files: a malicious page has nothing to abuse.
    "scholarships": {
        "tools": ["Read", "Glob", "Grep", "Edit", "Write", "WebSearch", "WebFetch"],
        "allowed": ["Read", "Glob", "Grep", "WebSearch", "WebFetch"]
                   + scoped(["scholarships/**", "profile/summary.md", "profile/changelog.md"]),
        "model": "sonnet",
        "timeout": 45 * 60,
        "attach": "scholarships/scholarships.md",
    },
    # Reads email/calendar, so: read-only Google (no drafts), no web, no shell.
    "morning-brief": {
        "tools": ["Read", "Glob", "Grep", "ToolSearch"],
        "allowed": ["Read", "Glob", "Grep", "ToolSearch"] + GOOGLE_READ,
        "google": True,
        "canvas_changes": True,
        "model": "sonnet",
        "timeout": 10 * 60,
    },
    # Local files only: no connectors at all.
    "deadline-check": {
        "tools": ["Read", "Glob", "Grep"],
        "allowed": ["Read", "Glob", "Grep"],
        "canvas_changes": True,
        "model": "sonnet",
        "timeout": 5 * 60,
    },
    "inbox-scan": {
        "tools": ["Read", "Glob", "Grep", "Edit", "Write", "ToolSearch"],
        "allowed": ["Read", "Glob", "Grep", "ToolSearch"] + scoped(["jobs/state/**"])
                   + [t for t in GOOGLE_READ if "Gmail" in t],
        "google": True,
        "model": "sonnet",
        "timeout": 10 * 60,
    },
}


def run_job(name):
    job = JOBS[name]
    prompt = (f"Run the scheduled job described in jobs/{name}.md. "
              f"Current time in Utah: {datetime.now(UTAH).strftime('%A %B %-d %Y %-I:%M %p %Z')}.")
    cmd = [
        core.CLAUDE_BIN, "-p", prompt, "--output-format", "json",
        "--model", job["model"],
        "--tools", ",".join(job["tools"]),
        "--allowedTools", ",".join(job["allowed"]),
        "--disable-slash-commands",
        "--setting-sources", "project",
    ]
    if job.get("google"):
        # claude.ai connectors load (non-Google ones are denied by workspace
        # settings); wait for them to connect. Auto-memory stays off.
        env = {**core.BASE_ENV, "MCP_CONNECTION_NONBLOCKING": "false"}
    else:
        cmd.append("--strict-mcp-config")
        env = core.BASE_ENV
    core.log.info("heartbeat %s: starting", name)
    proc = subprocess.run(cmd, cwd=W, env=env, capture_output=True, text=True,
                          timeout=job["timeout"], stdin=subprocess.DEVNULL)
    out = json.loads(proc.stdout)
    if out.get("is_error"):
        raise RuntimeError(str(out.get("result"))[:1000])
    u = out.get("usage") or {}
    core.log.info("heartbeat %s: done, turns=%s ctx_tokens=%d est=$%.3f denials=%d", name, out.get("num_turns"),
                  sum(u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")),
                  out.get("total_cost_usd") or 0, len(out.get("permission_denials") or []))
    return (out.get("result") or "").strip()


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name not in JOBS:
        sys.exit(f"unknown job {name!r}; known: {', '.join(JOBS)}")
    changes_before = set(CANVAS_CHANGES.read_text().splitlines()) if CANVAS_CHANGES.exists() else set()
    try:
        reply = run_job(name)
    except Exception as e:
        core.log.exception("heartbeat %s failed", name)
        notify(f"ATLAS: the {name} job failed ({str(e)[:300]}). Check: journalctl --user -u atlas-{name}")
        sys.exit(1)
    if reply == "NOTHING":
        return
    attach = W / JOBS[name]["attach"] if JOBS[name].get("attach") else None
    core.log.info("heartbeat %s: delivered via %s", name, notify(reply, attach))
    if JOBS[name].get("canvas_changes") and changes_before:
        # Remove only the change lines that existed when the job started.
        left = [l for l in CANVAS_CHANGES.read_text().splitlines() if l not in changes_before] \
            if CANVAS_CHANGES.exists() else []
        CANVAS_CHANGES.write_text("\n".join(left) + "\n") if left else CANVAS_CHANGES.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
