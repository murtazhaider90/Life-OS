// Small helpers. Text always goes in as text nodes, so document content can never become markup.
export function h(tag, props = {}, ...kids) {
  const [name, ...classes] = tag.split('.');
  const el = document.createElement(name || 'div');
  if (classes.length) el.className = classes.join(' ');
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className += ' ' + v;
    else if (k === 'style') Object.assign(el.style, v);
    else if (['value', 'checked', 'disabled', 'selected'].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat(9).filter(k => k != null && k !== false).map(k => (k instanceof Node ? k : document.createTextNode(String(k)))));
  return el;
}
export const fill = (el, ...kids) => el.replaceChildren(...kids.flat(9).filter(k => k != null && k !== false));
export async function api(path, { method = 'GET', body, form } = {}) {
  let res;
  try {
    res = await fetch('/api' + path, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: form || (body ? JSON.stringify(body) : undefined) });
  } catch (_) { throw new Error('Life OS is not running. Start it, then try again.'); }
  if (res.headers.get('X-Offline')) document.dispatchEvent(new Event('offline-copy'));
  if (res.status === 401) document.dispatchEvent(new Event('pair'));
  const data = (res.headers.get('content-type') || '').includes('json') ? await res.json() : null;
  if (!res.ok) {
    const d = data?.detail;
    throw new Error(Array.isArray(d) ? d.map(x => `${x.loc.at(-1)}: ${x.msg}`).join('. ') : d || `Something went wrong (${res.status}).`);
  }
  return data;
}
let toastTimer;
export function toast(text) {
  const t = document.querySelector('#toast');
  t.textContent = text; t.classList.add('on');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('on'), 4200);
}
export const attempt = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };
// One planning timezone for everything on screen, whatever the device is set to.
export const TZ = document.documentElement.dataset.tz;
const f = o => new Intl.DateTimeFormat('en-GB', { timeZone: TZ, ...o });
const partsOf = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' });
// The wall clock in TZ, held in the UTC fields of a Date so that arithmetic is never shifted by the device's own zone.
export function wall(d) { const p = Object.fromEntries(partsOf.formatToParts(new Date(d)).map(x => [x.type, +x.value])); return new Date(Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second)); }
export function unwall(w) { let t = w.getTime(); for (let i = 0; i < 3; i++) t += w.getTime() - wall(t).getTime(); return new Date(t); }
export const longDay = d => f({ weekday: 'long', day: 'numeric', month: 'long' }).format(new Date(d));
export const time = d => f({ hour: '2-digit', minute: '2-digit' }).format(new Date(d));
export const day = d => f({ weekday: 'short', day: 'numeric', month: 'short' }).format(new Date(d));
export const when = d => (d ? `${day(d)}, ${time(d)}` : 'no date');
export const mins = m => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`);
export const ymd = w => w.toISOString().slice(0, 10); // takes a wall date
export const words = s => (s || '').replaceAll('_', ' ');
export const localInput = d => (d ? wall(d).toISOString().slice(0, 16) : '');
export const iso = v => (v ? unwall(new Date(v + 'Z')).toISOString() : null);
export function maths(text) {
  const out = h('div.answer');
  for (const part of String(text).split(/(\$\$[^$]+\$\$|\$[^$\n]+\$)/)) {
    if (/^\$.+\$$/s.test(part) && window.katex) {
      const s = h('span');
      try { window.katex.render(part.replace(/^\$+|\$+$/g, ''), s, { displayMode: part.startsWith('$$'), throwOnError: true, trust: false }); out.append(s); continue; } catch (_) { /* show as typed */ }
    }
    out.append(part);
  }
  return out;
}
export function modal(title, ...body) {
  const m = document.querySelector('#modal');
  m.style.width = '';
  m.replaceChildren(h('div.row.between', {}, h('h2', {}, title), h('button.quiet', { onclick: () => m.close() }, 'Close')), h('div.stack', { style: { marginTop: '.8rem' } }, body));
  if (!m.open) m.showModal();
  return m;
}
// fields: [name, label, type, value, extra]
export function form(fields, submit, onsubmit) {
  const el = h('form.stack', {
    onsubmit: attempt(async e => {
      e.preventDefault();
      const b = el.querySelector('button.primary'); b.disabled = true;
      try { await onsubmit(Object.fromEntries(new FormData(el))); } finally { b.disabled = false; }
    }),
  }, h('div.cols', { style: { gap: '.7rem' } }, fields.map(([name, label, type = 'text', value = '', extra = {}]) =>
    h('label', {}, label, type === 'select' ? h('select', { name, ...extra, options: null }, extra.options.map(([v, t]) => h('option', { value: v, selected: v === value }, t)))
      : type === 'textarea' ? h('textarea', { name, rows: 3, ...extra }, value) : h('input', { name, type, value, ...extra })))),
  h('div', {}, h('button.primary', {}, submit)));
  return el;
}
export const sure = q => window.confirm(q);
