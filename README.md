# ATLAS

A personal AI assistant that runs on an always-on Linux Mac Mini. I text it from my phone over iMessage or Telegram. It reads my school's Canvas, Gmail, Google Calendar and Apple Reminders, sends me a morning brief and deadline warnings, hunts for scholarships every week, and drafts resale listings from photos.

The "brain" is [Claude Code](https://docs.claude.com/en/docs/claude-code) run headless. ATLAS is the plumbing around it: chat bridges, scheduled jobs, data syncs, a dashboard and a set of safety rules. Almost everything is Python standard library.

## How it works

```
 iPhone ──iMessage (Linq)──┐                       ┌── Gmail / Calendar / Drive / Notion (connectors)
        ──Telegram────────┤                       ├── GitHub (atlas_github MCP)
                           ▼                       │
                   bot/ bridges ──► claude -p ──────┼── workspace/ files (notes, Canvas, reminders…)
                           ▲      (one headless     └── atlas_files MCP (move/copy only)
 systemd timers ── heartbeat.py   turn per message)
 Canvas feed + session ───────► workspace/canvas/*.md
 Mac (reminders-cli) ── dashboard /api/reminders/sync ──► workspace/reminders/reminders.md
```

- **Chat bridges** (`bot/atlas_bot.py` for Telegram, `bot/linq_bot.py` for iMessage). Each incoming message starts one headless `claude -p` turn in `workspace/`. The turn resumes that chat's session, so the conversation keeps its context. Only allowlisted user IDs or phone numbers get a response.
- **Photos and files** (`bot/media.py`): saved under `workspace/inbox/`. iPhone HEIC photos are converted to JPEG and Word docs to text, so Claude can read them.
- **Outbox** (`bot/outbox.py`): when ATLAS writes a file to `workspace/outbox/`, it's delivered after the reply. Markdown is converted to PDF with headless Chrome first.
- **Scheduled jobs** (`bot/heartbeat.py` plus `workspace/jobs/*.md`): a morning brief, an evening deadline check, an inbox scan every 3 hours and a weekly scholarship hunt. Each job's instructions are a Markdown file. A job that has nothing to report replies `NOTHING` and stays silent.
- **Canvas.** My school doesn't allow Canvas API keys, so there are two sources:
  - `bot/canvas_sync.py` reads the calendar feed every 30 minutes.
  - `bot/canvas_session.py` and `canvas-session/` reuse a login I do myself in a real browser window. Every 2 hours they make read-only calls for grades, submissions, announcements and messages. ATLAS never sees my password.
- **Apple Reminders** (`tools/mac-reminders/`): a Mac runs [reminders-cli](https://github.com/keith/reminders-cli) every 15 minutes and posts the result to the dashboard. The sync runs inside a tiny app bundle because macOS silently denies Reminders access to background scripts.
- **Dashboard** (`dashboard/`): a phone-first web app that can be added to the iOS Home Screen. It shows service health, logs, usage in tokens per day, Canvas grades and a weekly deadline chart, and it can restart services or run jobs now. It's reachable over Tailscale only and behind a password.
- **Deadline phone calls** (`bot/call.py`): optional Twilio calls for unsubmitted work that's due soon.
- **Custom MCP servers**: `files_mcp.py` (move and copy only, never overwrite or delete) and `github_mcp.py` (scoped GitHub access with no deletes and no force pushes).

## Safety model

ATLAS reads untrusted text (emails, web pages, documents), so the design assumes that text may try to give it instructions.

- **Normal mode** gets an explicit tool allowlist. It has no shell. It can't trash or delete email, files or events. Sending email, committing code or editing docs requires a message from me showing the exact content first.
- **Admin mode** (`/admin …`) has a shell for setting things up from my phone. It deliberately gets no email, web or Canvas tools, so injected text can never reach a session that can run commands.
- **Scheduled jobs** are read-only (apart from their own state files) and each gets a minimal tool set.
- **Secrets** live in `config/*.env` and `~/.linq/`. They're denied to Claude in `workspace/.claude/settings.json` and are never part of a prompt.
- **Memory** written in normal mode is treated as untrusted data. Admin mode never loads it automatically.

## Layout

| Path | What |
|---|---|
| `bot/` | chat bridges, jobs, Canvas, media, outbox, MCP servers, calls |
| `dashboard/` | web dashboard (`server.py`, standard library) and iOS web-app files |
| `canvas-session/` | Playwright scripts: one-time visible login, then a headless read-only fetch |
| `tools/` | HEIC converter, Mac reminders installer |
| `workspace/` | Claude's working folder: `CLAUDE.md` (the agent's instructions), job prompts, permissions |
| `systemd/` | user services and timers that keep everything running |
| `config/*.example` | every setting, with placeholder values |

## Running your own

This was built for my setup, so expect to adapt it. Roughly:

1. Use Linux with Python 3.11+, Node 18+ and Google Chrome, signed in to [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude`). Clone the repo to `~/Desktop/ATLAS`, or change the paths in `systemd/`.
2. Copy `config/atlas.env.example` to `config/atlas.env` and `config/dashboard.env.example` to `config/dashboard.env`, then fill them in. Run `chmod 600 config/*.env`.
3. Run `npm install` in `canvas-session/` and in `tools/`.
4. Copy `systemd/*` to `~/.config/systemd/user/`, then run `systemctl --user daemon-reload`. Enable the services and timers you want, and run `loginctl enable-linger $USER` so they keep running when you're logged out.
5. Edit `workspace/CLAUDE.md` and `workspace/jobs/*.md` for your own life. They're plain-English instructions.

Runtime data (chats, sessions, Canvas cookies, synced files) goes in `state/` and `workspace/`, which `.gitignore` keeps out of the repo.
