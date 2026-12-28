import { h, api, toast, attempt, maths, modal, TZ } from './ui.js';
import * as home from './views/home.js';
import * as plan from './views/plan.js';
import * as study from './views/study.js';
import * as projects from './views/projects.js';
import * as you from './views/you.js';
import * as live from './views/live.js';
import { focus } from './views/focus.js';

const views = [['', 'Today', home.today, 'today'], ['plan', 'Plan', plan.week], ['tasks', 'Tasks', plan.tasks], ['focus', 'Focus', focus], ['inbox', 'Inbox', live.inbox], ['library', 'Library', study.library], ['ask', 'Ask', study.ask],
  ['practice', 'Practice', study.practice], ['grades', 'Grades', study.gradesView], ['projects', 'Projects', projects.list], ['sleep', 'Sleep', live.sleep], ['patterns', 'Patterns', you.patterns], ['memory', 'Memory', you.memory],
  ['connect', 'Connect', live.connect], ['adapt', 'Adapt', live.adapt], ['settings', 'Settings', you.settings]].map(v => [v[0], v[1], v[2], v[3] || v[0]]);
let shell_ = { order: views.map(v => v[3]), hidden: [], inbox: 0 };
const byId = id => views.find(v => v[3] === id);
export async function loadShell() { try { shell_ = await api('/shell'); } catch (_) { /* keep the last layout */ } drawNav(); }
function drawNav() {
  const now = location.hash.replace(/^#\/?/, '').split('/')[0], here = views.find(v => v[0] === now) || views[0], shown = shell_.order.map(byId).filter(v => v && !shell_.hidden.includes(v[3]));
  const link = v => h('a', { href: '#/' + v[0], 'aria-current': v === here ? 'page' : null }, v[1], v[3] === 'inbox' && shell_.inbox ? h('span.badge', {}, shell_.inbox) : null);
  document.querySelector('#nav').replaceChildren(...shown.map(link));
  const four = shown.slice(0, 4), more = h('button', { 'aria-current': four.includes(here) ? null : 'page', onclick: () => { const m = modal('Go to', h('div.grid-links', {}, shown.map(link))); m.querySelectorAll('a').forEach(x => { x.onclick = () => m.close(); }); } }, 'More');
  document.querySelector('#tabs').replaceChildren(...four.map(link), h('button', { onclick: () => showAssistant(true) }, 'Assistant'), more);
}
const main = document.querySelector('#main');
let turn = 0;

export async function render() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, '').split('/');
  const view = views.find(v => v[0] === name) || views[0];
  drawNav();
  document.title = `${view[1]} · Life OS`;
  const mine = ++turn;
  if (!main.childElementCount) main.replaceChildren(h('p.muted', {}, 'Loading…'));
  try {
    const el = await view[2](...rest.map(decodeURIComponent));
    if (mine === turn) main.replaceChildren(...[el].flat(9).filter(x => x != null && x !== false));
  } catch (e) {
    if (mine === turn) main.replaceChildren(h('div.empty', {}, h('p', {}, e.message), h('button', { onclick: render }, 'Try again')));
  }
}
window.addEventListener('hashchange', () => { const v = views.find(x => x[0] === location.hash.replace(/^#\/?/, '').split('/')[0]); if (v) api('/usage/' + v[3], { method: 'POST' }).catch(() => {}); main.scrollTop = 0; main.replaceChildren(); render().then(() => main.focus({ preventScroll: true })); });
document.addEventListener('changed', render);
export const changed = () => document.dispatchEvent(new Event('changed'));

// --- assistant ---------------------------------------------------------------
const shell = document.querySelector('.shell'), talk = document.querySelector('#talk'), box = document.querySelector('#say-text');
const conversation = 'web-' + Math.random().toString(36).slice(2, 10);
let selected = null;
const small = matchMedia('(max-width:1100px)');
function showAssistant(on, focus = true) {
  shell.classList.toggle('no-assistant', !on);
  document.querySelector('#assistant-show').hidden = on;
  if (on && focus) box.focus();
}
showAssistant(!small.matches, false);
document.querySelector('#assistant-hide').onclick = () => showAssistant(false);
document.querySelector('#assistant-show').onclick = () => showAssistant(true);
const post = el => { talk.append(el); talk.scrollTop = talk.scrollHeight; return el; };

function speak(text) {
  if (!document.querySelector('#voice').checked || !window.speechSynthesis) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text.replace(/\[S\d+\]/g, '').slice(0, 900)); u.lang = 'en-GB'; speechSynthesis.speak(u);
}
function proposalCard(p, reply) {
  const boxes = p.actions.map((a, i) => h('input', { type: 'checkbox', checked: true, 'data-i': i }));
  const after = reply.split('\n\n').slice(1).join('\n').replace(/Say “yes”[^\n]*/g, '').trim();
  talk.querySelectorAll('.plan[data-proposal]').forEach(x => x.remove()); // only the newest version can be approved
  const card = h('div.plan', { 'data-proposal': p.id }, h('strong', {}, "Here's what I'd do"), h('ul', {}, p.actions.map((a, i) => h('li', {}, h('label', {}, boxes[i], a.text)))),
    after && h('p.small.muted', { style: { whiteSpace: 'pre-line' } }, after),
    h('div.row', {}, h('button.primary', {
      onclick: attempt(async e => {
        e.target.disabled = true;
        const only = boxes.filter(b => b.checked).map(b => +b.dataset.i);
        try { const r = await api(`/assistant/proposals/${p.id}/approve`, { method: 'POST', body: { only, conversation } }); card.remove(); post(h('div.msg', {}, r.reply)); undoButton(); changed(); } finally { e.target.disabled = false; }
      }),
    }, 'Go ahead'), h('button', { onclick: attempt(async () => { await api(`/assistant/proposals/${p.id}/reject`, { method: 'POST' }); card.remove(); post(h('div.msg.muted', {}, 'Left everything as it was.')); }) }, 'Not now')));
  return card;
}
const undoButton = () => post(h('button.quiet', { style: { alignSelf: 'flex-start' }, onclick: e => { e.target.remove(); say('undo'); } }, 'Undo'));
export async function say(text) {
  showAssistant(true, false);
  post(h('div.msg.me', {}, text));
  const wait = post(h('div.msg.muted', {}, 'Working…'));
  try {
    const r = await api('/assistant/say', { method: 'POST', body: { text, conversation, selected_text: selected } });
    setSelected(null); wait.remove();
    if (r.proposal && r.proposal.status === 'pending') post(proposalCard(r.proposal, r.reply)); else post(h('div.msg', {}, maths(r.reply)));
    if (r.action === 'quiz' && r.data?.questions?.length) location.hash = '#/practice/' + encodeURIComponent(r.data.topic);
    if (r.can_undo) undoButton();
    speak(r.reply);
    loadShell(); if (!['answer', 'question', 'no_action', 'academic_answer', 'proposal', 'help'].includes(r.action)) changed();
  } catch (e) { wait.remove(); post(h('div.msg.bad', {}, e.message)); }
}
document.querySelector('#say').onsubmit = e => { e.preventDefault(); const t = box.value.trim(); if (t) { box.value = ''; say(t); } };
box.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); document.querySelector('#say').requestSubmit(); } };
function setSelected(t) {
  selected = t; const a = document.querySelector('#attached'); a.hidden = !t;
  if (t) a.replaceChildren(`Attached ${t.length} characters. `, h('button.quiet', { type: 'button', onclick: () => setSelected(null) }, 'Remove'));
}
document.querySelector('#attach').onclick = attempt(async () => {
  let t = String(getSelection()); if (!t) t = await navigator.clipboard.readText().catch(() => '');
  if (!t) throw new Error('Select or copy some text first, then press this.');
  setSelected(t.slice(0, 20000));
});
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition, mic = document.querySelector('#mic');
if (!Speech) mic.hidden = true; else {
  let rec = null;
  mic.title = 'Your browser may send speech to its own online service';
  mic.onclick = () => {
    if (rec) { rec.stop(); return; }
    window.speechSynthesis?.cancel();
    rec = new Speech(); rec.lang = 'en-GB'; rec.interimResults = true; mic.textContent = 'Listening… stop';
    rec.onresult = e => { box.value = [...e.results].map(r => r[0].transcript).join(''); if (e.results[e.results.length - 1].isFinal) document.querySelector('#say').requestSubmit(); };
    rec.onerror = e => toast(e.error === 'not-allowed' ? 'Microphone access is blocked for this page.' : 'I could not hear that.');
    rec.onend = () => { rec = null; mic.textContent = 'Speak'; }; rec.start();
  };
}
const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
if (here !== TZ && new Date().toLocaleString('en', { timeZone: here }) !== new Date().toLocaleString('en', { timeZone: TZ })) {
  const box = post(h('div.plan', {}, h('p', {}, `This device is on ${here} time, but plans are made in ${TZ} time.`), h('div.row', {}, h('button.primary', { onclick: attempt(async () => { await api('/preferences', { method: 'PATCH', body: { timezone: here } }); await api('/schedule/build', { method: 'POST', body: {} }).catch(() => {}); window.location.reload(); }) }, `Use ${here}`), h('button', { onclick: () => box.remove() }, 'Keep it'))));
}
post(h('div.msg.muted', {}, 'Tell me things the way you’d tell a person: “report due 12 March”, “move revision to tomorrow morning”, “what’s due this week?”'));

// --- command palette ---------------------------------------------------------
const pal = document.querySelector('#palette'), pin = document.querySelector('#palette-input'), pul = document.querySelector('#palette-list');
let items = [], at = 0, seq = 0;
const go = p => () => { location.hash = p; };
const target = r => ({ task: '#/tasks', project: `#/projects/${r.id}`, assessment: '#/grades', event: '#/plan', document: `#/library/${r.id}${r.page ? '/' + r.page : ''}` })[r.kind];
function draw() { pul.replaceChildren(...items.map((it, i) => h('li', { role: 'option', 'aria-selected': String(i === at), onclick: () => run(i) }, it.title, it.detail && h('span.muted.small', {}, '  ' + it.detail)))); pul.children[at]?.scrollIntoView({ block: 'nearest' }); }
function run(i) { const it = items[i]; pal.close(); it?.run(); }
async function lookup() {
  const q = pin.value.trim(), mine = ++seq;
  const pages = views.filter(v => v[1].toLowerCase().includes(q.toLowerCase())).map(v => ({ title: v[1], detail: 'workspace', run: go('#/' + v[0]) }));
  items = [...pages, ...(q.length > 2 ? [{ title: `Tell the assistant: “${q}”`, run: () => say(q) }] : [])]; at = 0; draw();
  if (q.length < 2) return;
  const found = await api('/search?q=' + encodeURIComponent(q)).catch(() => []);
  if (mine === seq) { items = [...pages, ...found.map(r => ({ title: r.title, detail: `${r.kind} · ${r.detail || ''}`, run: go(target(r)) })), ...items.slice(pages.length)]; draw(); }
}
function openPalette() { pin.value = ''; pal.showModal(); lookup(); }
pin.oninput = lookup;
pin.onkeydown = e => { if (e.key === 'ArrowDown') { at = Math.min(at + 1, items.length - 1); draw(); e.preventDefault(); } if (e.key === 'ArrowUp') { at = Math.max(at - 1, 0); draw(); e.preventDefault(); } if (e.key === 'Enter') { e.preventDefault(); run(at); } };
document.querySelector('#open-palette').onclick = openPalette;
addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); pal.open ? pal.close() : openPalette(); } if ((e.ctrlKey || e.metaKey) && e.key === '/') { e.preventDefault(); showAssistant(true); } });

// --- phone app, pairing, alerts -----------------------------------------------
document.addEventListener('offline-copy', () => { document.body.classList.add('offline'); });
let pairing = false;
document.addEventListener('pair', () => {
  if (pairing) return; pairing = true; showAssistant(false); document.body.classList.add('unpaired');
  const box = h('input', { inputmode: 'numeric', autocomplete: 'one-time-code', 'aria-label': 'Code', maxlength: 9, required: true }), err = h('p.bad');
  setTimeout(() => main.replaceChildren(h('form.now', { onsubmit: async e => { e.preventDefault(); try { await api('/pair', { method: 'POST', body: { code: box.value, name: /iPhone/.test(navigator.userAgent) ? 'iPhone' : 'Device' } }); location.reload(); } catch (x) { err.textContent = x.message; } } },
    h('h1', {}, 'Pair this device'), h('p', {}, 'On your laptop open Life OS, then Connect, then Pair a phone, and type the code here.'), box, err, h('div', {}, h('button.primary', {}, 'Pair')))), 60);
});
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
let lastAlert = 0;
async function alerts() {
  if (pairing) return;
  const found = await api('/alerts?after=' + lastAlert).catch(() => []);
  for (const a of found) { if (lastAlert) { toast(`${a.title}: ${a.body}`); post(h('div.msg', {}, h('strong', {}, a.title), '\n', a.body)); speak(`${a.title}. ${a.body}`); } }
  if (found.length) lastAlert = found.at(-1).id; else lastAlert ||= 1;
}
setInterval(() => { if (!document.hidden) alerts(); }, 5000);
document.addEventListener('visibilitychange', () => { if (!document.hidden && matchMedia('(display-mode: standalone)').matches) render(); });
await loadShell(); alerts(); render();
