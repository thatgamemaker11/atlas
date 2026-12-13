# Scholar agent: build plan (2026-12-12)

A separate Claude agent that owns the whole scholarship pipeline: search, track, draft, follow up.
ATLAS never does scholarship work itself. It only passes messages in (`/scholar ...`) and delivers what comes out.

## Decisions (Nate, 2026-12-12)
- Runs Wed + Sun 03:00 America/Denver, plus on demand through ATLAS with `/scholar <message>`.
- Nate never talks to the agent directly. ATLAS relays everything.
- Replaces the Sunday `atlas-job@scholarships` heartbeat (that job gets removed).
- List lives in two places he reads: `scholarships.md` and a Notion database under his College page. Notion is read+write: his edits there (status, notes) sync back.
- Every scholarship found gets recorded. High-fit ones get a full draft packet automatically. Low-fit or incomplete ones are recorded, and ATLAS tells him which are worth doing.
- Draft packet = everything: essays, short answers, every form field (including address and demographics), cover letters, rec-letter request emails + recommender briefs, a checklist. Delivered as copy-paste **answer sheets** (md, PDF on request).
- **Never fills in a web form and never submits.** Nate enters and submits everything himself.
- Missing info: ATLAS texts "I need X for Y". His answer is saved to the profile so it is never asked again.
- Sources: anything (resume, college apps, portfolio site, GitHub repos, ATLAS case study, open web).
- Reads Gmail (read-only) to catch scholarship replies and update statuses.
- Models: Sonnet for searching (Haiku for cheap passes), Opus for drafting. Pro plan ($20), so limits apply.
- Writing goes through a humanizer pass before it leaves Claude.
- Run results go into the next ATLAS morning brief.

## Architecture

```
ATLAS (Telegram/iMessage) --/scholar msg--> bot/scholar.py --> claude -p (scholar workspace, own session + memory)
timer Wed/Sun 03:00 -------------------> bot/scholar.py run
                                              |
            scholar/db/scholarships.db  (SQLite: the one source of truth)
              |-> workspace/scholarships/scholarships.md   (generated, read by ATLAS + Nate)
              |<->  Notion database                         (two-way sync, plain Python, no Claude)
              |-> scholar/out/brief.md + questions.md       (picked up by morning brief)
```

- **SQLite** is one database file on the Mini. Code updates rows instead of rewriting a markdown file, so the md and Notion are both generated from it and can't drift.
- **Agent workspace** `~/Desktop/ATLAS/scholar/`: its own CLAUDE.md, auto-memory dir, session file, drafts, style guides. Separate from `workspace/`.
- **Database access for Claude** goes through a small MCP server (`scholar_db`: list, get, upsert, set_status, add_question, answer_question, attach_draft), not raw file edits.
- **Profile**: reads `workspace/profile/` (ATLAS's existing intake keeps working). New `scholar/private/personal.md` (chmod 600) for address/demographics: used in answer sheets, never in searches or web requests.

## A run = separate passes (security split)
Gmail and the open web are never in the same Claude run, so a malicious scholarship page can't reach his email.

1. **Notion pull** (Python, no Claude): bring in his status/notes edits.
2. **Gmail pass** (Sonnet, read-only Gmail, no web, no files except DB status updates): find replies, confirmations, deadlines, new leads from scholarship emails.
3. **Hunt pass** (Sonnet, web, no Gmail): search, verify on the official page, filter scams/fees, score fit/effort/priority, check AI-use policy, record everything.
4. **Draft pass** (Opus, web for reading the application page, no Gmail): for each high-fit undrafted item (max ~3 per run), build the packet, then humanizer pass. Missing facts become questions, not guesses.
5. **Render + Notion push** (Python): regenerate `scholarships.md`, push changes to Notion.
6. **Brief** (Python): write `scholar/out/brief.md` (new finds, drafts ready, worth-doing picks, deadlines, questions).

`/scholar <msg>` runs a single on-demand session (Sonnet by default, Opus when drafting) and replies through ATLAS when done.

## Drafts
`scholar/drafts/<slug>/`: `answer-sheet.md` (every field in form order, ready to paste), `essays.md`, `recommendations.md` (request emails + brag sheet per recommender), `cover-letter.md` if asked, `checklist.md` (docs, recs, deadline, AI policy note).
Voice: `scholar/style/voice.md` built from his college essays. Humanizer rules vendored from blader/humanizer into `scholar/style/humanizer.md` (license checked first), applied as the final edit pass. Scholarships that ban AI-written work are flagged in the checklist.

## Notion database (properties)
Name (title) · Status (select: New, Needs info, Drafted, Interested, Applying, Submitted, Won, Lost, Skip, Closed) · Amount · Deadline (date) · Fit (1-5) · Effort (1-5) · Priority (select) · Link (url) · Needs (text) · Draft (text: path/summary) · AI policy (select) · Source · Found (date) · Scholar ID (text, used for sync).
Conflict rule: Nate's fields (Status, Notes) win from Notion; everything else comes from the DB.
Access: a Notion internal integration token in `config/atlas.env`, with the database shared to that integration.

## ATLAS changes
- `atlas_bot.py` / `linq_bot.py`: `/scholar` prefix routes to `bot/scholar.py` (async, like `/admin`).
- `heartbeat.py`: remove the `scholarships` job; morning-brief job also reads `scholar/out/brief.md` and `questions.md` (lines removed after delivery, same as canvas changes).
- `workspace/CLAUDE.md`: scholarship requests go to `/scholar`; ATLAS can still read `scholarships.md`. deadline-check keeps reading the md.

## Build order
1. SQLite schema + import the 13 existing entries + md renderer (output must match today's format).
2. Scholar workspace, CLAUDE.md, `scholar_db` MCP server.
3. `bot/scholar.py` runner with the passes; timers Wed/Sun 03:00; disable old timer.
4. `/scholar` routing in both bots.
5. Notion two-way sync (needs Nate's database + token).
6. Gmail pass.
7. Draft pass + voice guide + humanizer.
8. Morning-brief integration.
9. End-to-end test: dry run, one real draft, check Notion both directions, check brief.

## Budget guardrails
Max 3 new drafts per scheduled run, hunt capped at ~45 min / turn limit, `ctx_tokens=` logged like other jobs so it shows on the dashboard usage chart.

## Needed from Nate
- Notion database under the College page, and an integration token with access to it.
- Fill in `scholar/private/personal.md` (address, demographics, citizenship, GPA) once it exists.

## Build status (2026-12-12)
Built: SQLite DB (13 entries imported), scholar_db_mcp (modes atlas/gmail/hunt/draft/ask), scholar.py runner,
/scholar in both bots, ATLAS ask_scholar tool, morning-brief section, atlas-scholar.timer (Wed/Sun 03:00 Denver),
old atlas-scholarships timer + jobs/scholarships.md removed, dashboard job renamed, notion_sync.py (inactive until NOTION_TOKEN).
Tested: /scholar Q&A (Sonnet, ~49k ctx tokens); "draft Price" end to end (Sonnet ask 134k + Opus draft 1.8M ctx tokens,
4 min, PDF packet + 8 questions). Not yet tested: Gmail pass, hunt pass, Notion sync, live /scholar via Telegram/iMessage.
Backups: state/backup-20261212-scholar/.
