// Read-only Canvas fetch using the saved login. GET requests only.
// Writes a JSON snapshot to state/canvas_snapshot.json.
// Exit codes: 0 ok, 3 login expired, 1 other error.
const { chromium } = require('playwright-core');
const fs = require('fs');
const path = require('path');

const BASE = process.env.CANVAS_BASE || 'https://canvas.instructure.com';  // your school's Canvas
const STATE = path.join(__dirname, '..', 'state');
const AUTH = path.join(STATE, 'canvas_auth.json');
const OUT = path.join(STATE, 'canvas_snapshot.json');

class Expired extends Error {}

async function getAll(ctx, url) {
  let out = [];
  let next = BASE + url;
  for (let pages = 0; next && pages < 20; pages++) {
    const r = await ctx.request.get(next, { headers: { Accept: 'application/json' }, maxRedirects: 0 });
    if (r.status() === 401 || (r.status() >= 300 && r.status() < 400)) throw new Expired();
    if (!r.ok()) throw new Error(`${r.status()} for ${url}`);
    const body = JSON.parse((await r.text()).replace(/^while\(1\);/, ''));
    if (!Array.isArray(body)) return body;
    out = out.concat(body);
    const m = (r.headers()['link'] || '').match(/<([^>]+)>;\s*rel="next"/);
    next = m ? m[1] : null;
  }
  return out;
}

(async () => {
  if (!fs.existsSync(AUTH)) { console.error('no saved login'); process.exit(3); }
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const ctx = await browser.newContext({ storageState: AUTH });
  try {
    const me = await getAll(ctx, '/api/v1/users/self');
    const courses = (await getAll(ctx, '/api/v1/courses?enrollment_state=active&include[]=total_scores&per_page=50'))
      .filter((c) => c.name);
    const snap = { fetched_at: new Date().toISOString(), user: me.name, courses: [], announcements: [], inbox: [] };
    for (const c of courses) {
      const enr = (c.enrollments || []).find((e) => e.type === 'student') || {};
      const assignments = await getAll(ctx,
        `/api/v1/courses/${c.id}/assignments?include[]=submission&per_page=100&order_by=due_at`);
      snap.courses.push({
        id: c.id, name: c.name, code: c.course_code,
        grade: enr.computed_current_grade ?? null, score: enr.computed_current_score ?? null,
        assignments: assignments.map((a) => ({
          id: a.id, name: a.name, due_at: a.due_at, points: a.points_possible, url: a.html_url,
          submitted: !!(a.submission && a.submission.submitted_at),
          state: a.submission?.workflow_state ?? null,
          missing: !!(a.submission && a.submission.missing),
          late: !!(a.submission && a.submission.late),
          excused: !!(a.submission && a.submission.excused),
          score: a.submission?.score ?? null,
          graded_at: a.submission?.graded_at ?? null,
          online: (a.submission_types || []).some((t) => t.startsWith('online') || t === 'external_tool'),
          // extra detail for the dashboard's assignment cards
          description: (a.description || '').slice(0, 30000),
          submission_types: a.submission_types || [],
          submitted_at: a.submission?.submitted_at ?? null,
          attempt: a.submission?.attempt ?? null,
          allowed_attempts: a.allowed_attempts ?? null,
          unlock_at: a.unlock_at ?? null,
          lock_at: a.lock_at ?? null,
          grading_type: a.grading_type ?? null,
          grade: a.submission?.grade ?? null,
        })),
      });
    }
    if (courses.length) {
      const since = new Date(Date.now() - 14 * 864e5).toISOString();
      const ctxs = courses.map((c) => `context_codes[]=course_${c.id}`).join('&');
      snap.announcements = (await getAll(ctx, `/api/v1/announcements?${ctxs}&start_date=${since}&per_page=50`))
        .map((a) => ({ id: a.id, title: a.title, course: a.context_code, posted_at: a.posted_at,
                       author: a.author && a.author.display_name, message: a.message, url: a.html_url }));
    }
    snap.inbox = (await getAll(ctx, '/api/v1/conversations?per_page=20'))
      .map((m) => ({ id: m.id, subject: m.subject, state: m.workflow_state, last_message: m.last_message,
                     last_at: m.last_message_at, from: (m.participants || []).map((p) => p.name).join(', '),
                     course: m.context_name }));
    fs.writeFileSync(OUT, JSON.stringify(snap, null, 1));
    await ctx.storageState({ path: AUTH }); // keep refreshed cookies
    fs.chmodSync(AUTH, 0o600);
    console.log(`ok: ${snap.courses.length} courses, ${snap.announcements.length} announcements, ${snap.inbox.length} conversations`);
    await browser.close();
    process.exit(0);
  } catch (e) {
    await browser.close();
    if (e instanceof Expired) { console.error('login expired'); process.exit(3); }
    console.error(String(e).slice(0, 500));
    process.exit(1);
  }
})();
