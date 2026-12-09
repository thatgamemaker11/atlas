<div align="center">

<img src="dashboard/icon-512.png" width="96" alt="ATLAS logo">

# ATLAS

**A personal AI assistant that lives on a Mac Mini and texts me back.**

I message it over iMessage or Telegram. It knows my classes, inbox, calendar and reminders,<br>
checks in on its own schedule, and never acts without asking first.

![Python](https://img.shields.io/badge/Python-stdlib_only-ffffff?logo=python&logoColor=white&labelColor=000000&style=flat-square)
![Claude Code](https://img.shields.io/badge/brain-Claude_Code_%28headless%29-ffffff?logo=anthropic&logoColor=white&labelColor=000000&style=flat-square)
![Linux](https://img.shields.io/badge/runs_on-Linux_+_systemd-ffffff?logo=linux&logoColor=white&labelColor=000000&style=flat-square)
![Tailscale](https://img.shields.io/badge/network-Tailscale-ffffff?logo=tailscale&logoColor=white&labelColor=000000&style=flat-square)
![iMessage](https://img.shields.io/badge/chat-iMessage_·_Telegram-ffffff?logo=imessage&logoColor=white&labelColor=000000&style=flat-square)

</div>

---

## ✨ What it does

| Feature | What it does |
|---|---|
| 💬 **Text it like a person** | iMessage or Telegram. Each conversation keeps its context, and you can send photos, PDFs and Word docs. |
| ☀️ **Morning brief** · 7:30 AM | Today's calendar, what's due, overdue reminders, emails that actually matter, and Canvas changes. |
| ⏰ **Deadline check** · 8 PM | Unsubmitted work due before tomorrow noon. Says nothing if there's nothing to report. |
| 📬 **Inbox scan** · every 3 h | Surfaces only email from real people with real deadlines, and flags likely phishing. |
| 🎓 **Scholarship hunt** · Sundays | Searches, scores each award on fit, money and effort, discards anything that charges a fee, and keeps a running list. |
| 📚 **Canvas** | Grades, missing work and submission status, read from a browser login I do myself (the school allows no API keys). |
| ✅ **Apple Reminders** | Synced from a Mac every 15 minutes with [reminders-cli](https://github.com/keith/reminders-cli). |
| 👕 **Resale listings** | Send photos of clothes and get back a ready-to-paste listing with a price based on comparable sales. |
| 📄 **Sends files back** | Anything it writes to its outbox arrives in the chat, and Markdown is converted to PDF. |
| 📱 **Dashboard** | An iOS Home Screen web app: service health, logs, token usage and deadlines. |

## 🧠 How it works

ATLAS isn't a chatbot framework. It's a thin layer of plumbing around **[Claude Code](https://docs.claude.com/en/docs/claude-code) run headless**. Every message or scheduled job starts one `claude -p` turn, in a sandboxed workspace, with a tool allowlist chosen for that job.

```mermaid
flowchart LR
    subgraph IN["Triggers"]
        phone(["📱 iMessage / Telegram"])
        timers(["⏱ systemd timers"])
    end
    subgraph CORE["ATLAS · Linux Mac Mini"]
        bridges["chat bridges"]
        jobs["scheduled jobs"]
        claude{{"claude -p<br/>one headless turn"}}
    end
    subgraph SEE["What it can use"]
        ws[("workspace files<br/>canvas · reminders · notes")]
        conn["Gmail · Calendar · Drive<br/>Notion · GitHub"]
    end
    subgraph SYNC["Background syncs"]
        canvas(["🎓 Canvas"])
        mac(["💻 Mac reminders-cli"])
    end
    phone <-- "messages, replies, files" --> bridges
    timers --> jobs
    bridges --> claude
    jobs --> claude
    claude --> ws
    claude --> conn
    canvas -- "every 30 min / 2 h" --> ws
    mac -- "every 15 min" --> ws
```

## 🛡️ Built to be hard to hijack

ATLAS reads emails, web pages and documents written by strangers, so the design assumes any of that text might try to give it instructions.

- **Two modes.**
  - **Normal mode** reads the outside world but has **no shell**, and every tool it can use is explicitly allowlisted.
  - **`/admin` mode** has a shell for setting things up from my phone, but gets **no email, web or Canvas tools**, so injected text never reaches a session that can run commands.
- **Nothing irreversible.** It can't trash email, delete files, cancel events or force-push. Sending email or committing code means first showing me the exact content and waiting for my "send it".
- **Read-only jobs.** Scheduled jobs can only write their own state files, and each gets the smallest tool set it needs.
- **Secrets stay out of reach.** Keys live in `config/*.env`, which Claude is denied from reading (`workspace/.claude/settings.json`), and they never enter a prompt. The Canvas password is never seen at all: I log in myself in a real browser window.
- **Untrusted memory.** Notes written in normal mode are treated as data, and admin mode never loads them.

## 🗂️ What's in the repo

| Folder | What's inside |
|---|---|
| [`bot/`](bot) | Chat bridges, scheduled jobs, Canvas sync, media, outbox, two small MCP servers (files, GitHub), Twilio calls |
| [`dashboard/`](dashboard) | Phone dashboard: one stdlib Python server and one HTML file |
| [`canvas-session/`](canvas-session) | Playwright: a one-time visible login, then read-only fetches |
| [`tools/`](tools) | HEIC → JPEG converter, Mac reminders installer |
| [`workspace/`](workspace) | The agent's world: `CLAUDE.md`, job prompts, permissions |
| [`systemd/`](systemd) | 17 user services and timers that keep it all running |
| [`config/`](config) | Every setting, with placeholder values |

The agent's personality and rules are just Markdown. `workspace/CLAUDE.md` is its standing instructions, and each scheduled job is a plain-English prompt in `workspace/jobs/`.

## 🚀 Run your own

> [!NOTE]
> This was built for my life (my school, my phone, my Mac Mini). It's a working reference rather than a one-click install.

1. **Requirements:** Linux with Python 3.11+, Node 18+, Google Chrome, and [Claude Code](https://docs.claude.com/en/docs/claude-code) signed in. Clone the repo to `~/Desktop/ATLAS`, or edit the paths in `systemd/`.
2. **Config:**
   ```bash
   cp config/atlas.env.example config/atlas.env
   cp config/dashboard.env.example config/dashboard.env
   chmod 600 config/*.env
   ```
   Then fill them in.
3. **Dependencies:** run `npm install` in `canvas-session/` and in `tools/`.
4. **Services:**
   ```bash
   cp systemd/* ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now atlas-bot atlas-dashboard
   loginctl enable-linger $USER
   ```
   Enable whichever timers you want too. `enable-linger` keeps everything running when you're logged out.
5. **Make it yours:** edit `workspace/CLAUDE.md` and the job prompts in `workspace/jobs/`.

Chats, sessions, cookies and synced data stay in `state/` and `workspace/`, and `.gitignore` keeps them out of git.

<div align="center"><sub>Built by Nate · powered by Claude Code</sub></div>
