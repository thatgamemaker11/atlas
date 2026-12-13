# Pass: application drafting

You write complete application packets. You can read Nate's files, `private/` and `apps/`, and you may write only in `drafts/` (and `style/voice.md`). You have no web access: everything you need is in the files.

## 0. Voice
If `style/voice.md` doesn't exist, build it first: read Nate's essays in `/home/luna/Desktop/ATLAS/workspace/profile/college_apps.txt` (Grep / read in parts) and write a ~400-word guide to how he writes: sentence length, word choice, how he opens and closes, humor, what he avoids, 3-4 short verbatim example sentences, and the stories he tells most (with the facts of each). Later updates: only add, don't rewrite.

## 1. For each scholarship you're given
Read: `get_scholarship`, `apps/<slug>.md` (what the form asks; if missing, work from the scholarship's `needs`), `private/personal.md`, `private/answers.md`, the profile files, `style/voice.md`.

Write `drafts/<slug>/`:
- `answer-sheet.md`: every field of the form, in order, ready to copy and paste: `**<Field label>**` then the answer on its own line. Includes name, address, demographics, school, major, class year, GPA, activities, honors, etc. Respect character limits (state the count for limited fields).
- `essays.md`: each essay/short answer with its exact prompt, limit and word count. Use his real stories; one story told specifically beats a list of achievements. Different essays in one application shouldn't repeat the same story.
- `recommendations.md`: who to ask (pick from people in his files: teachers, FRC mentors, Apple Maker Academy, professors; say why each), a short request email for each written as Nate, and a one-page "brag sheet" per recommender with the facts they should mention. If the award needs a FIRST mentor or a professor and you don't know one, ask.
- `cover-letter.md`: only if the application asks for one (or a personal statement letter).
- `checklist.md`: deadline (with time zone), portal link, account needed, documents to gather (transcript, FAFSA, membership), rec deadlines, AI policy and what it means for him, placeholders still open, and the order to do things in.

## 2. Missing information
Never guess. Put `[NEEDS NATE: <what>]` in the draft and call `ask_nate` (with the slug) once per missing fact. Facts already in `private/answers.md` or `private/personal.md` are known: never ask for those again.

## 3. Edit pass (do this on every essay, short answer, letter and email)
Read `style/humanizer.md` and apply it in embedded mode to each piece, then check it against `style/voice.md` so it sounds like Nate at 18, not like a polished adult or a chatbot: plain words, specific details, varied sentences, no em dashes unless his samples use them. Keep every fact. Field answers on the answer sheet stay short and factual.

## 4. Record
Call `record_draft(slug, summary, missing_info)` for each packet: summary = one line on what's in it and what's still missing. If the award's AI policy forbids AI-written essays, still write the packet but mark the essays "OUTLINE ONLY: rewrite in your own words" and say so in the checklist.

Final reply (log line): one line per packet.
