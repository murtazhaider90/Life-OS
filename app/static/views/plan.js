import { h, api, attempt, time, when, day, mins, ymd, form, modal, toast, localInput, iso, sure, wall, unwall } from '../ui.js';
import { changed } from '../main.js';
import { refresh } from './home.js';
const post = (p, body) => api(p, { method: 'POST', body });
const HOUR = 3; // rem

const DAY = 864e5, monday = w => { const x = new Date(Math.floor(w / DAY) * DAY); return new Date(x - ((x.getUTCDay() + 6) % 7) * DAY); };
export async function week(start) {
  const first = monday(start ? new Date(start + 'T00:00Z') : wall(new Date())), s = await api(`/schedule?start=${ymd(first)}&days=7`);
  const blocks = s.plan?.blocks || [], all = [...blocks, ...s.events];
  const from = Math.min(8, ...all.map(b => wall(b.starts_at).getUTCHours())), to = Math.max(20, ...all.map(b => { const e = wall(b.ends_at); return wall(b.starts_at).getUTCDate() === e.getUTCDate() ? e.getUTCHours() + 1 : 24; }));
  const days = [...Array(7)].map((_, i) => new Date(+first + i * DAY));
  const place = (a, b, d) => { const lo = Math.max(from, (wall(a) - d) / 36e5), hi = Math.min(to, (wall(b) - d) / 36e5); return hi > lo ? { top: `${(lo - from) * HOUR}rem`, height: `${(hi - lo) * HOUR - .1}rem` } : null; };
  const hm = t => { const [a, b] = t.split(':').map(Number); return a + b / 60; };
  const now = wall(new Date()), dayName = w => day(unwall(w));
  const grid = h('div.week', {}, h('div'), days.map(d => h('div.dh', { class: ymd(d) === ymd(now) ? 'today' : '' }, dayName(d))),
    h('div.hours', {}, [...Array(to - from)].map((_, i) => h('div', {}, i ? `${from + i}:00` : ''))),
    days.map((d, i) => h('div.col', { style: { height: `${(to - from) * HOUR}rem` } },
      s.protected.filter(p => p.days.includes(i)).map(p => h('div.blk.prot', { style: { top: `${(hm(p.start) - from) * HOUR}rem`, height: `${(hm(p.end) - hm(p.start)) * HOUR}rem` } }, p.name)),
      s.events.map(e => { const st = place(e.starts_at, e.ends_at, d); return st && h('button.blk.event', { style: st, onclick: () => eventBox(e) }, h('strong', {}, e.title), h('br'), time(e.starts_at)); }),
      blocks.map(b => { const st = place(b.starts_at, b.ends_at, d); return st && h('button.blk.work', { class: `${b.status} ${b.pinned ? 'pinned' : ''}`, style: st, onclick: () => blockBox(b) }, h('strong', {}, b.title), h('br'), time(b.starts_at)); }),
      ymd(d) === ymd(now) && now.getUTCHours() >= from && now.getUTCHours() < to ? h('div.nowline', { style: { top: `${(now.getUTCHours() + now.getUTCMinutes() / 60 - from) * HOUR}rem` } }) : null)));
  const move = n => { location.hash = `#/plan/${ymd(new Date(+first + n * 7 * DAY))}`; };
  const r = s.plan?.report;
  return [h('div.head', {}, h('h1', {}, `Week of ${dayName(first)}`), h('div.row', {}, h('button', { onclick: () => move(-1), 'aria-label': 'Previous week' }, '←'), h('button', { onclick: () => { location.hash = '#/plan'; } }, 'This week'), h('button', { onclick: () => move(1), 'aria-label': 'Next week' }, '→'),
    h('button', { onclick: addEvent }, 'Add commitment'), h('button', { onclick: compare }, 'Compare intensities'), h('button.primary', { onclick: refresh(() => post('/schedule/build', {})) }, s.plan ? 'Replan' : 'Plan my time'))),
  r?.at_risk?.length ? h('div.notice.bad-bg', { style: { marginBottom: '1rem' } }, h('div', {}, h('strong', {}, r.shortfall_minutes ? `${mins(r.shortfall_minutes)} will not fit before deadlines` : 'Tight deadlines'), r.at_risk.map(x => h('p', {}, `${x.title}: ${x.why}${x.missing_minutes > 0 ? `, ${mins(x.missing_minutes)} short` : ''}.`)), h('p.small', {}, 'Reduce the work, move the deadline, or allow more focus time in Settings. Protected time was left alone.'))) : null,
  h('div.scroll', {}, grid),
  r ? h('p.small.muted', {}, `Two-week plan: ${mins(r.scheduled_minutes)} of work, at most ${mins(r.daily_limit_minutes)} a day. `, r.beyond_horizon.length ? `${r.beyond_horizon.length} task(s) without a near deadline are waiting. ` : '', r.estimate_bias.applied ? `Your finished tasks took ×${r.estimate_bias.factor} their estimate (${r.estimate_bias.examples} tasks), so estimates are adjusted.` : '')
    : h('p.muted', {}, 'No plan yet. Add tasks and commitments, then press Plan my time.'),
  h('div.row.section', {}, h('label', {}, 'Import a calendar file (.ics)', h('input', { type: 'file', accept: '.ics', onchange: attempt(async e => { const f = new FormData(); f.append('file', e.target.files[0]); const x = await api('/calendar/import', { method: 'POST', form: f }); toast(`${x.created} added, ${x.updated} updated.`); if (x.skipped.length) modal('Not everything was imported', x.skipped.map(t => h('p', {}, t))); changed(); }) })), h('a', { href: '/api/calendar/export.ics' }, 'Export planned work (.ics)'))];
}
function blockBox(b) {
  const act = w => refresh(async () => { await post(`/schedule/blocks/${b.id}/${w}`); document.querySelector('#modal').close(); });
  modal(b.title, h('p', {}, `${when(b.starts_at)} to ${time(b.ends_at)}`), h('p', {}, `Why here: ${b.rationale || 'it fits'}.`),
    h('div.row', {}, h('button.primary', { onclick: act('done') }, 'I did this'), h('button', { onclick: act('missed') }, 'Missed it'), h('button', { onclick: act(b.pinned ? 'unpin' : 'pin') }, b.pinned ? 'Let it move' : 'Keep it here')),
    form([['starts_at', 'Move to', 'datetime-local', localInput(b.starts_at)]], 'Move', async v => { await post('/schedule/pin', { task_id: b.task_id, starts_at: iso(v.starts_at), minutes: Math.round((new Date(b.ends_at) - new Date(b.starts_at)) / 6e4) }); document.querySelector('#modal').close(); changed(); }));
}
function eventBox(e) {
  modal(e.title, h('p', {}, `${when(e.starts_at)} to ${time(e.ends_at)}${e.recurring ? ', repeating' : ''}`),
    h('button.danger', { onclick: refresh(async () => { if (e.recurring && !sure('Delete every repeat of this?')) return; await api(`/events/${e.id}`, { method: 'DELETE' }); document.querySelector('#modal').close(); }) }, e.recurring ? 'Delete all repeats' : 'Delete'));
}
function addEvent() {
  modal('Add a commitment', form([['title', 'What', 'text', '', { required: true }], ['starts_at', 'Starts', 'datetime-local', '', { required: true }], ['ends_at', 'Ends', 'datetime-local', '', { required: true }],
    ['recurrence', 'Repeats', 'select', '', { options: [['', 'Once'], ['FREQ=WEEKLY', 'Every week'], ['FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR', 'Every weekday'], ['FREQ=DAILY', 'Every day']] }], ['travel_minutes', 'Travel each way (minutes)', 'number', '0', { min: 0, max: 240 }]], 'Add',
  async v => { await post('/events', { ...v, starts_at: iso(v.starts_at), ends_at: iso(v.ends_at), recurrence: v.recurrence || null, travel_minutes: +v.travel_minutes }); document.querySelector('#modal').close(); changed(); }));
}
const compare = attempt(async () => {
  const box = modal('Compare intensities', h('p.muted', {}, 'Working out three versions…')), a = await api('/schedule/alternatives');
  modal('Compare intensities', h('table', {}, h('tr', {}, ['', 'Planned', 'Won’t fit', ''].map(x => h('th', {}, x))), a.map(o => h('tr', {}, h('td', {}, o.name), h('td.num', {}, mins(o.scheduled_minutes)), h('td.num', { class: o.shortfall_minutes ? 'bad' : '' }, mins(o.shortfall_minutes)),
    h('td', {}, h('button', { onclick: refresh(async () => { await post('/schedule/build', { overrides: o.overrides }); box.close(); }) }, 'Use'))))), h('p.small.muted', {}, 'None of these touch sleep hours or protected time.'));
});

export async function tasks() {
  const [ts, deps, ps] = await Promise.all([api('/tasks'), api('/task-dependencies'), api('/projects')]);
  const open = ts.filter(t => !t.completed), done = ts.filter(t => t.completed), name = Object.fromEntries(ts.map(t => [t.id, t.title]));
  const edit = t => modal(t.title, form([['title', 'Title', 'text', t.title, { required: true }], ['module', 'Module', 'text', t.module || ''], ['topic', 'Topic', 'text', t.topic || ''], ['duration_minutes', 'Likely minutes', 'number', t.duration_minutes, { min: 5, max: 2400 }],
    ['effort_high_minutes', 'If it goes badly (minutes)', 'number', t.effort_high_minutes || ''], ['priority', 'Priority 1–5', 'number', t.priority, { min: 1, max: 5 }], ['deadline', 'Deadline', 'datetime-local', localInput(t.deadline)],
    ['project_id', 'Project', 'select', String(t.project_id || ''), { options: [['', 'None'], ...ps.map(p => [String(p.id), p.name])] }], ['dep', 'Wait for', 'select', '', { options: [['', 'Nothing new'], ...open.filter(x => x.id !== t.id).map(x => [String(x.id), x.title])] }]], 'Save',
  async v => { const { dep, ...b } = v; await api(`/tasks/${t.id}`, { method: 'PATCH', body: { ...b, module: b.module || null, topic: b.topic || null, duration_minutes: +b.duration_minutes, effort_high_minutes: +b.effort_high_minutes || null, priority: +b.priority, deadline: iso(b.deadline), project_id: +b.project_id || null } }); if (dep) await post(`/tasks/${t.id}/depends-on/${dep}`); document.querySelector('#modal').close(); changed(); }),
  h('button.danger', { onclick: refresh(async () => { await api(`/tasks/${t.id}`, { method: 'DELETE' }); document.querySelector('#modal').close(); toast('Deleted. You can undo it from Settings, Recent changes.'); }) }, 'Delete task'));
  return [h('div.head', {}, h('h1', {}, 'Tasks'), h('button.primary', { onclick: () => modal('Add a task', form([['title', 'What', 'text', '', { required: true }], ['duration_minutes', 'Minutes', 'number', 45, { min: 5, max: 2400 }], ['priority', 'Priority 1–5', 'number', 3, { min: 1, max: 5 }], ['deadline', 'Deadline', 'datetime-local'], ['module', 'Module']], 'Add',
    async v => { await post('/tasks', { ...v, module: v.module || null, duration_minutes: +v.duration_minutes, priority: +v.priority, deadline: iso(v.deadline) }); document.querySelector('#modal').close(); changed(); })) }, 'Add task')),
  open.length ? h('ul.list', {}, open.map(t => h('li', {}, h('input', { type: 'checkbox', 'aria-label': `Done: ${t.title}`, onchange: refresh(() => post(`/tasks/${t.id}/complete`)) }),
    h('span.main', {}, h('button.quiet', { style: { padding: 0, color: 'var(--ink)', whiteSpace: 'normal', textAlign: 'left' }, onclick: () => edit(t) }, t.title), h('span.small.muted', {}, `  ${[t.module, mins(t.duration_minutes), t.priority > 3 ? `priority ${t.priority}` : ''].filter(Boolean).join(' · ')}`),
      deps.filter(d => d.task_id === t.id && open.some(o => o.id === d.depends_on_id)).map(d => h('div.small.muted', {}, `Waits for “${name[d.depends_on_id]}” `, h('button.quiet', { onclick: refresh(() => api(`/task-dependencies/${d.id}`, { method: 'DELETE' })) }, 'Remove')))),
    h('span.num.small', { class: t.deadline && new Date(t.deadline) < new Date() ? 'bad' : 'muted' }, t.deadline ? when(t.deadline) : '')))) : h('div.empty', {}, 'No open tasks. Tell the assistant what you need to do.'),
  done.length ? h('details.section', {}, h('summary', {}, `${done.length} finished`), h('ul.list', {}, done.slice(0, 50).map(t => h('li', {}, h('span.main.muted', {}, t.title), h('button.quiet', { onclick: refresh(() => api(`/tasks/${t.id}`, { method: 'PATCH', body: { completed: false } })) }, 'Reopen'))))) : null];
}
