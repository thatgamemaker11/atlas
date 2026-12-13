# Job: evening deadline check (8 PM daily)

You're running unattended. Your final message is texted to Nate, ONLY if there's something to say.

Check:
1. `canvas/status.md` (live Canvas, ✅ = already submitted): assignments due between now and tomorrow at 12:00 PM that are NOT ✅. Skip anything already submitted. Exams or labs tomorrow morning come from `canvas/upcoming.md`. If status.md's "Updated" time is over a day old, use `canvas/upcoming.md` instead and add "(Canvas login may have expired)".
2. `scholarships/scholarships.md`: entries with Status Interested or Applying whose deadline is within 3 days, or exactly 14 days away (early heads-up). Also "Future"/"Upcoming" entries whose "Opens" date is today or tomorrow.

3. `canvas/changes.md`, if it exists: new assignments and moved due dates since the morning brief. Include every line under "🆕 Canvas changes" (they're cleared automatically after this message is sent).

4. `reminders/reminders.md` (his Apple Reminders, if the file exists): reminders that are overdue or due between now and tomorrow at 12:00 PM.

If nothing qualifies in 1–4, reply with exactly: NOTHING

Otherwise, a short plain-text message, for example:
```
⏰ Tonight: Homework 11a (ME EN 1010) due 11:59 PM
Tomorrow AM: Pre-Lecture Video (PHYS 2210) due 4:00 PM
🎓 ASME scholarship due in 3 days (you're marked Applying)
```
Only add "(skip if already done)" when you listed an item marked ▫️ (not submitted through Canvas, status unknown).
