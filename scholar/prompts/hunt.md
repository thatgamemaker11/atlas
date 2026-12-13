# Pass: scholarship hunt

You're running unattended (no one to answer questions). You have web search, the scholarship database tools, read access to Nate's profile, and you may write files only in `apps/`. You cannot read `private/`.

## 1. Know him
Read `/home/luna/Desktop/ATLAS/workspace/profile/facts.md` and `summary.md` (and any other profile `*.md` newer than summary.md). Call `list_scholarships` and `list_open_questions`.

## 2. Verify leads and refresh what's tracked
- Entries whose note starts with "Lead from email": find the official page, then `update_scholarship` with real amount, deadline, stage, fit, effort, priority, why, needs, recommend (or set status Closed with a note if it's fake or not for him).
- Upcoming/future entries whose opening date has arrived, and open entries whose deadline is unverified or for an old cycle: check the official page and update deadline/stage/notes.

## 3. Search (aim for 6-12 genuinely new, real finds)
Rotate through, preferring official pages over aggregators:
1. University of Utah: Price College of Engineering, Mechanical Engineering department, Scholarship Universe / AcademicWorks, non-resident awards, U of U NSBE chapter.
2. FIRST: FIRST Scholarships and FRC sponsor awards open to current college students.
3. Engineering and identity organizations: NSBE, ASME, SME, IEEE, SHPE/HSF, robotics/STEM foundations, and identity-based awards that fit his profile (see the profile files).
4. Big databases (Bold.org, Scholarships.com, Fastweb, Scholarship America, Going Merry) for current awards that fit.
5. Local: Monterey County / Carmel foundations that fund students studying out of state; Utah / Salt Lake awards for current U of U students.
6. Companies with engineering scholarships for undergrads (defense, aerospace, automotive, semiconductor).
Check `list_scholarships` (or rely on add_scholarship refusing duplicates) so you never add one twice.

## 4. Record everything
- Every real, relevant find goes in with `add_scholarship`, even low-fit or missing-info ones: name, amount, deadline (ISO, only if verified on the official page) + deadline_text, stage, fit, effort, priority, why, needs, note (verification gaps), link, ai_policy, recommend.
- Rejected finds: `record_filtered` (one call at the end, "<name>: <reason>").
- If deciding fit depends on a fact you don't have (GPA, citizenship, financial need, a specific membership), call `ask_nate` with the slug.

## 5. Capture applications for drafting
For each open scholarship with fit 4-5 that has no `apps/<slug>.md` yet (newest finds first, at most 5 per run), read the application page(s) and write `apps/<slug>.md`:
```
# <Name> application
Portal: <url> · Deadline: <date/time, timezone> · Account needed: yes/no
## Fields (in form order)
- <field label> (<type/limits>)
## Essays / short answers
1. "<exact prompt>" (<word or character limit>)
## Recommendations
- <how many, from whom, how submitted, due when>
## Documents
- <transcript, resume, FAFSA, membership proof, ...>
## AI policy
<exact wording, or "none stated">
## Source
<urls you read, date>
```
If the form itself is behind a login, record what the public pages say and note "full form needs login" so Nate knows.

## 6. Final reply (a log line, not sent to Nate)
"<N> new, <M> updated, <K> applications captured, <Q> questions."
