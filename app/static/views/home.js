import { h, api, attempt, time, when, day, mins, words, longDay } from '../ui.js';
import { changed, say } from '../main.js';
const post = (p, body) => api(p, { method: 'POST', body });
export const refresh = fn => attempt(async (...a) => { await fn(...a); changed(); });

export async function today() {
  const d = await api('/home'), n = d.next_action, fresh = !d.setup.tasks && !d.setup.events;
  const start = refresh(() => post('/study-sessions', { task_id: n.task_id, module: n.module, topic: n.topic, planned_start: n.planned_start || null, planned_minutes: Math.max(5, n.suggested_initial_minutes || 45) }).then(() => { location.hash = '#/focus'; }));
  const past = b => new Date(b.ends_at) < new Date(d.now);
  let focus = null;
  const top = d.session ? h('section.now', {}, h('p.muted', {}, `Session running since ${time(d.session.started_at)}`), h('h2', {}, d.session.title),
    h('p.num', {}, `${mins(Math.max(0, Math.round((new Date(d.now) - new Date(d.session.started_at)) / 60000)))} of ${mins(d.session.planned_minutes)}`),
    h('div', {}, h('a', { href: '#/focus' }, 'Open the timer and focus monitor')), h('div.row', {}, h('span.muted', {}, 'How focused was it?'), [1, 2, 3, 4, 5].map(i => h('button', { 'aria-label': `Focus ${i} of 5`, onclick: refresh(() => { focus = i; return post(`/study-sessions/${d.session.id}/finish`, { ended_at: new Date().toISOString(), focus_rating: focus }); }) }, i)),
      h('button.quiet', { onclick: refresh(() => post(`/study-sessions/${d.session.id}/finish`, { ended_at: new Date().toISOString() })) }, 'Finish without rating')))
    : n ? h('section.now', {}, h('p.muted', {}, n.planned_start ? (n.starts_now ? `Now, until ${time(n.planned_end)}` : `Next, ${when(n.planned_start)}`) : 'Next'), h('h2', {}, n.title),
      h('p', {}, n.why ? `Why: ${n.why}.` : '', d.context.reasons.length && d.context.planning_load === 'reduced_capacity' ? ` Start with ${n.suggested_initial_minutes} minutes: ${d.context.reasons.join(', ')}.` : ''),
      h('div.row', {}, h('button.primary', { onclick: start }, `Start ${mins(n.suggested_initial_minutes || 45)}`), h('button', { onclick: refresh(() => post(`/tasks/${n.task_id}/complete`)) }, 'Already done'), h('button.quiet', { onclick: () => say('replan') }, 'Can’t do this now')))
      : h('section.now', {}, h('h2', {}, fresh ? 'Tell me what’s on your plate' : 'Nothing is waiting'), h('p', {}, fresh ? 'In the assistant, type what is due and when you are busy, for example “fluids report due 12 March, wrestling every Monday 7 to 9pm”. Then add a course folder in Library.' : 'No open task is recorded.'));
  const lt = d.learning;
  return [h('div.head', {}, h('h1', {}, longDay(d.now)), !d.has_plan && d.setup.tasks ? h('button.primary', { onclick: refresh(() => post('/schedule/build', {})) }, 'Plan my time') : null),
    h('div.stack', {}, d.nudges.map(n => h('div.notice', { class: n.urgency > 2 ? 'bad-bg' : '' }, h('p', {}, n.message), h('div.row', {}, n.say && h('button', { onclick: () => say(n.say) }, n.say === 'replan' ? 'Replan' : 'Do this'),
      h('button.quiet', { onclick: refresh(() => post(`/nudges/${n.id}/snooze`)) }, 'Tomorrow'), h('button.quiet', { onclick: refresh(() => post(`/nudges/${n.id}/dismiss`)) }, 'Dismiss')))), top),
    h('div.cols.section', {},
      h('section', {}, h('h2', {}, 'Today'), h('div.day', { style: { marginTop: '.6rem' } }, d.day.length ? d.day.map(b => h('div', { class: `${b.kind} ${past(b) ? 'past' : ''}` }, h('span.num', {}, `${time(b.starts_at)}–${time(b.ends_at)}`), h('span', {}, b.title))) : h('p.muted', {}, 'Nothing scheduled today.'))),
      h('section', {}, h('h2', {}, 'Coming up'), d.due.length ? h('ul.list', {}, d.due.map(x => h('li', {}, h('span.main', {}, x.title, x.module && h('span.muted.small', {}, `  ${x.module}`)), h('span.num', { class: x.overdue ? 'bad' : 'muted' }, x.overdue ? `overdue, ${day(x.due)}` : day(x.due))))) : h('p.muted', {}, 'Nothing recorded is due in the next three weeks.')),
      d.trackers.length ? h('section', {}, h('h2', {}, 'Trackers'), h('ul.list', {}, d.trackers.map(t => { const box = h('input', { type: 'number', step: 'any', 'aria-label': t.name }), log = v => refresh(() => post('/adapt/do', { tool: 'log_tracker', args: { name: t.name, value: v() } }));
        return h('li', {}, h('span.main', {}, t.name, h('span.muted.small', {}, t.today != null ? `  ${t.kind === 'yesno' ? 'done today' : `${t.today} ${t.unit || ''} today`}` : '')), t.kind === 'yesno' ? h('button', { disabled: t.today != null, onclick: log(() => 1) }, 'Done') : h('form.track', { onsubmit: e => { e.preventDefault(); if (box.value) log(() => +box.value)(); } }, box, h('button', {}, 'Log'))); }))) : null,
      d.sleep ? h('section', {}, h('h2', {}, 'Last night'), h('p', {}, mins(d.sleep.minutes), d.sleep.effect ? `. ${d.sleep.effect}` : ''), h('a', { href: '#/sleep' }, 'Sleep')) : null,
      lt.topics ? h('section', {}, h('h2', {}, 'What you know'), h('p', {}, `${lt.demonstrated} of ${lt.topics} topics demonstrated.`), ['misunderstood', 'weak', 'retrieval_due'].filter(k => lt[k]).map(k => h('p', {}, h('span.tag', { class: k }, words(k)), ` ${lt[k]} topic${lt[k] > 1 ? 's' : ''}`)), h('a', { href: '#/practice' }, 'Practise')) : null,
      d.projects.length ? h('section', {}, h('h2', {}, 'Projects'), h('ul.list', {}, d.projects.map(p => h('li', {}, h('a.main', { href: `#/projects/${p.id}` }, p.name), h('span.muted.num', {}, p.tasks ? `${p.tasks_done}/${p.tasks} tasks` : 'no tasks yet'))))) : null)];
}
