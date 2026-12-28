import { h, api, attempt, time, when, mins, fill, form, toast } from '../ui.js';
import { changed } from '../main.js';
import { camera, start, stop } from '../camera.js';
const post = (p, body = {}) => api(p, { method: 'POST', body });
const n = x => Math.round(x), dur = x => (x > 0 && x < 1 ? 'under a minute' : mins(n(x)));
const summary = r => [`${dur(r.focused_minutes)} uninterrupted of ${dur(r.total_minutes)}`, r.phone_pickups ? `${r.phone_pickups} phone pickup${r.phone_pickups > 1 ? 's' : ''}, ${dur(r.phone_minutes)}` : '', r.distraction_minutes >= 1 ? `${dur(r.distraction_minutes)} on distractions` : '', r.away_minutes >= 1 ? `${dur(r.away_minutes)} away` : ''].filter(Boolean).join(' · ');

export async function focus() {
  const [live, hist] = await Promise.all([api('/focus/live'), api('/focus/history')]), root = h('div');
  live.session ? running(root, live) : idle(root);
  return [h('h1', {}, 'Focus'), h('div.section', { style: { marginTop: '1rem' } }, root),
    hist.findings.length ? h('section.section', {}, h('h2', {}, 'What your sessions show'), hist.findings.map(f => h('p', {}, f))) : null,
    Object.keys(hist.phone_week).length ? h('section.section', {}, h('h2', {}, 'Phone, last 7 days'), h('p.small.muted', {}, 'Only the apps you chose to report.'), h('ul.list', {}, Object.entries(hist.phone_week).map(([a, m]) => h('li', {}, h('span.main', {}, a), h('span.num', {}, mins(m)))))) : null,
    hist.sessions.length ? h('section.section', {}, h('h2', {}, 'Recent sessions'), h('ul.list', {}, hist.sessions.slice().reverse().slice(0, 15).map(s => h('li', {}, h('div.main', {}, s.title, h('div.small.muted', {}, `${when(s.at)} · ${summary(s)}`), bar(s)))))) : null];
}
const bar = r => h('div.split', { role: 'img', 'aria-label': summary(r) }, [['focused_minutes', 'ok'], ['phone_minutes', 'ph'], ['distraction_minutes', 'di'], ['away_minutes', 'aw']].map(([k, c]) => r[k] > 0 ? h('i', { class: c, style: { flexGrow: r[k] } }) : null));

function idle(root) {
  fill(root, h('div.now', {}, h('h2', {}, 'Start a session'), form([['topic', 'What are you working on?', 'text', '', { placeholder: 'Boundary layers' }], ['minutes', 'Minutes', 'number', 45, { min: 5, max: 240 }]], 'Start', async v => {
    await post('/study-sessions', { topic: v.topic || null, planned_minutes: +v.minutes }); changed();
  }), h('p.small.muted', {}, 'Or start a planned block from Today. You can switch the camera on once it is running.')));
}
function running(root, first) {
  let data = first;
  const clock = h('div.clock.num'), info = h('p.muted'), ring = h('progress', { max: 1 }), note = h('div.notice.bad-bg', { hidden: true }, h('p')), cam = h('div');
  const drawCam = s => fill(cam, camera.running
    ? h('div.row.between', {}, h('span', {}, h('span.dot', { class: s === 'phone' ? 'on' : '' }), { starting: ' Starting…', phone: ' Phone in view', away: ' Nobody at the desk' }[s] || ' Camera on, watching for your phone'), h('button', { onclick: stop }, 'Camera off'))
    : h('div.row.between', {}, h('span.muted.small', {}, 'The camera can notice when you pick up your phone. Pictures are examined on this computer and never saved or sent.'), h('button', { onclick: attempt(start) }, 'Use camera')));
  const tick = () => {
    if (!root.isConnected && started) { clearInterval(t1); clearInterval(t2); return; }
    started = started || root.isConnected;
    const s = (Date.now() - new Date(data.session.started_at)) / 1000, left = data.session.planned_minutes * 60 - s, a = Math.abs(left);
    clock.textContent = `${left < 0 ? '+' : ''}${String(Math.floor(a / 60)).padStart(2, '0')}:${String(Math.floor(a % 60)).padStart(2, '0')}`;
    ring.value = Math.min(1, s / (data.session.planned_minutes * 60));
    if (!done && left < 0) { done = true; if (document.hidden && Notification?.permission === 'granted') new Notification('Session finished', { body: data.session.title }); toast('That’s the time you planned. Take a break.'); }
  };
  let started = false, done = (Date.now() - new Date(first.session.started_at)) / 60000 > first.session.planned_minutes;
  const refresh = async () => { try { const d = await api('/focus/live'); if (!d.session) return changed(); data = d; info.textContent = summary(d.report); } catch (_) { /* keep counting */ } };
  info.textContent = summary(first.report);
  const t1 = setInterval(tick, 1000), t2 = setInterval(refresh, 15000);
  const onCam = e => { if (!root.isConnected && started) { document.removeEventListener('camera', onCam); return; } drawCam(e.detail); }, onRemind = e => { note.hidden = false; note.firstChild.textContent = e.detail; setTimeout(() => { note.hidden = true; }, 15000); refresh(); };
  document.addEventListener('camera', onCam); document.addEventListener('reminder', onRemind);
  const finish = rating => attempt(async () => { stop(); const r = await post('/focus/finish', { focus_rating: rating }); clearInterval(t1); clearInterval(t2); document.removeEventListener('reminder', onRemind); result(root, r); });
  drawCam(camera.state);
  fill(root, h('div.now.center', {}, h('p.muted', {}, `Since ${time(first.session.started_at)}`), h('h2', {}, first.session.title), clock, ring, info, note, cam, h('div.row', { style: { justifyContent: 'center' } }, h('span.muted', {}, 'Finish. How focused was it?'), [1, 2, 3, 4, 5].map(i => h('button', { 'aria-label': `Focus ${i} of 5`, onclick: finish(i) }, i)), h('button.quiet', { onclick: finish(null) }, 'Skip'))));
  tick();
}
function result(root, r) {
  fill(root, h('div.now', {}, h('h2', {}, `${dur(r.focused_minutes)} of real focus`), h('p', {}, summary(r)), bar(r), h('p', {}, `Longest unbroken stretch ${dur(r.longest_stretch_minutes)}.`, r.first_pickup_after_minutes != null ? ` Your phone first came out after ${dur(r.first_pickup_after_minutes)}.` : ''),
    Object.keys(r.apps).length ? h('p', {}, 'On the phone: ', Object.entries(r.apps).map(([a, m]) => `${a} ${dur(m)}`).join(', '), '.') : null, r.note && h('p.small.muted', {}, r.note), h('div', {}, h('button.primary', { onclick: changed }, 'Done'))));
}
