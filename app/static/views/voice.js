import { h, api, attempt, fill, toast, modal, time, form } from '../ui.js';
import { changed, say, show } from '../main.js';
import * as V from '../voice.js';
const CAPTION = { off: 'Off', listening: 'Listening for my name', hearing: 'Listening', thinking: 'Thinking', speaking: 'Speaking' };

export async function handsfree() {
  const [v, home] = await Promise.all([api('/voice'), api('/home')]), wake = `“${v.name}, …”`;
  const orb = h('button.orb', { 'aria-label': 'Start or stop hands-free' }, h('i'), h('i')), cap = h('p.orb-state', { role: 'status' }), last = h('p.muted.center'), on = h('div.row', { style: { justifyContent: 'center' } });
  const toggle = attempt(async () => { if (V.voice.on) return V.shut(); if (!v.ready) return setup(v); await V.open(); });
  orb.onclick = toggle;
  const draw = () => {
    orb.dataset.state = V.voice.state; cap.textContent = V.voice.state === 'listening' && V.awake() ? 'Go ahead' : V.voice.state === 'listening' ? `Say ${wake}` : V.voice.state === 'off' && !v.ready ? 'Not set up yet' : CAPTION[V.voice.state];
    if (V.voice.heard) last.textContent = `“${V.voice.heard}”`;
    fill(on, h('button.primary', { onclick: toggle }, V.voice.on ? 'Stop listening' : v.ready ? 'Start listening' : 'Set up'), h('button', { onclick: () => say('brief me') }, 'Brief me'), h('button', { onclick: attempt(() => show('camera')) }, 'Show the camera'));
  };
  const seen = () => { if (started && !orb.isConnected) { document.removeEventListener('voice', seen); return; } draw(); }; let started = false;
  document.addEventListener('voice', seen);
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  (function beat() { if (orb.isConnected) started = true; else if (started) return; orb.style.setProperty('--level', still ? 0 : Math.min(1, V.voice.level * 9)); setTimeout(beat, 100); })();
  draw();
  const nxt = home.next_action, evs = home.day.filter(b => new Date(b.ends_at) > new Date(home.now)).slice(0, 3);
  const pickVoice = h('select', { onchange: e => { V.prefs.name = e.target.value; V.hush(); V.voice.on || V.prefs.aloud ? V.flush('This is how I sound.') : toast('Saved.'); } }), fillVoices = () => fill(pickVoice, h('option', { value: '' }, 'Automatic, on this device'), V.voices().map(x => h('option', { value: x.name, selected: x.name === V.prefs.name }, `${x.name}${x.localService ? '' : ' (online: sends the words to its maker)'}`)));
  fillVoices(); window.speechSynthesis?.addEventListener('voiceschanged', fillVoices, { once: true });
  const local = home && ['localhost', '127.0.0.1'].includes(location.hostname);
  return [h('h1', {}, 'Hands-free'), h('section.stage', {}, orb, cap, last, on),
    h('div.cols.section', {},
      h('section', {}, h('h2', {}, 'Right now'), nxt ? h('p', {}, nxt.planned_start ? `${time(nxt.planned_start)} ` : 'Next: ', nxt.title) : h('p.muted', {}, 'Nothing is waiting.'), evs.map(b => h('p.small', {}, h('span.num.muted', {}, time(b.starts_at) + ' '), b.title))),
      h('section', {}, h('h2', {}, 'Things to say'), h('p', {}, `“${v.name}, good morning.” “What’s due this week?” “Set a timer for twenty minutes.” “Move revision to tomorrow.” “Open MATLAB.” “Quiz me on beams.”`), h('p', {}, v.model_connected ? '“Look at this” takes one picture with the camera and asks about it. Say its name to interrupt, and “stop” to end.' : ['To chat freely or show it things, ', h('a', { href: '#/connect' }, 'connect a language model'), '.']))),
    h('section.section', {}, h('h2', {}, 'What it may open'), h('p.muted.small', {}, 'Only what you list here can be opened, on the laptop.'), h('ul.list', {}, v.shortcuts.map(s => h('li', {}, h('div.main', {}, s.name, h('div.small.muted', {}, s.target)), local ? h('button.quiet', { onclick: attempt(async () => { await api('/shortcuts', { method: 'PUT', body: v.shortcuts.filter(x => x !== s) }); changed(); }) }, 'Remove') : null))),
      local ? h('button', { onclick: () => modal('Add something to open', form([['name', 'What you call it', 'text', '', { required: true, placeholder: 'MATLAB' }], ['target', 'Web address, or full path', 'text', '', { required: true, placeholder: 'https://… or C:\\Program Files\\…\\matlab.exe' }]], 'Add', async x => { await api('/shortcuts', { method: 'PUT', body: [...v.shortcuts, x] }); document.querySelector('#modal').close(); changed(); }), h('p.small.muted', {}, 'To copy a program’s path in Windows, find it in the Start menu, open its file location, then Shift and right-click it and choose Copy as path.')) }, 'Add') : null),
    h('section.section', {}, h('h2', {}, 'Voice'), h('div.cols', {}, h('label', {}, 'Name it answers to', h('input', { value: v.name, maxlength: 24, onchange: attempt(async e => { await api('/preferences', { method: 'PATCH', body: { assistant_name: e.target.value.trim() } }); toast('Saved.'); changed(); }) })),
      h('label', {}, 'Voice', pickVoice), h('label', {}, 'Speed', h('input', { type: 'range', min: 0.8, max: 1.4, step: 0.05, value: V.prefs.rate, onchange: e => { V.prefs.rate = +e.target.value; } })),
      h('label', {}, 'Town or city, for the weather', h('input', { value: v.home_place || '', onchange: attempt(async e => { await api('/preferences', { method: 'PATCH', body: { home_place: e.target.value.trim() || null } }); toast('Saved.'); }) }))),
    h('p.small.muted', {}, 'While this is on, sound is examined on your laptop a phrase at a time and dropped. Anything said without its name is ignored and never saved. It keeps listening on other pages until you press Mic off, close Life OS or say “stop listening”.'))];
}
function setup(v) {
  const box = h('div.stack');
  const draw = s => fill(box, !s.installed ? h('ol', {}, h('li', {}, 'In the Life-OS folder, double-click ', h('strong', {}, 'windows\\Add-Voice.cmd'), '. It installs the speech software and its model, about 400 MB in all.'), h('li', {}, 'Restart Life OS and come back here.'))
    : s.downloading ? h('p', {}, 'Downloading. This takes a few minutes; you can carry on.') : s.ready ? h('p', {}, 'Ready.') : [s.error && h('p.bad', {}, s.error), h('p', {}, 'It needs a speech model of about 150 MB, downloaded once from Hugging Face. After that it works offline.'), h('div', {}, h('button.primary', { onclick: attempt(async () => { await api('/voice/model', { method: 'POST' }); watch(); }) }, 'Download'))]);
  const watch = async () => { const s = await api('/voice'); draw(s); if (s.downloading && box.isConnected) setTimeout(watch, 2000); else if (s.ready) changed(); };
  draw(v); modal('Set up local speech', h('p', {}, 'Speech is recognised on this laptop, so what you say is not sent anywhere.'), box);
  if (v.downloading) watch();
}
