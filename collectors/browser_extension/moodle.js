// Reads your own Moodle with the session you already have in this browser. It never sees or stores
// your password, never submits anything, and only opens pages you could open yourself.
const pause = ms => new Promise(r => setTimeout(r, ms));
const decode = s => s.replace(/<[^>]*>/g, ' ').replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(+n)).replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#0?39;|&apos;/g, "'").replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();
export class SignedOut extends Error {}

export function parseCourse(html, base) {
  // Split at section starts, then collect activities inside each.
  const out = [], parts = html.split(/<li[^>]*\bid="section-\d+"[^>]*>/);
  for (const part of parts.slice(parts.length > 1 ? 1 : 0)) {
    const head = part.match(/<h[2-5][^>]*class="[^"]*sectionname[^"]*"[^>]*>([\s\S]*?)<\/h[2-5]>/) || part.match(/data-sectionname="([^"]*)"/) || part.match(/aria-label="([^"]*)"/);
    const section = head ? decode(head[1]) : '';
    const re = /<a[^>]*href="([^"]*\/mod\/(resource|folder|assign|page)\/view\.php\?id=\d+)[^"]*"[^>]*>([\s\S]*?)<\/a>/g;
    for (let m; (m = re.exec(part));) {
      const url = new URL(m[1].replace(/&amp;/g, '&'), base).href;
      const title = decode(m[3].replace(/<span[^>]*accesshide[^>]*>[\s\S]*?<\/span>/g, ''));
      if (title && !out.some(x => x.url === url)) out.push({ url, kind: m[2], title, section });
    }
  }
  return out;
}
export function parseFolder(html) {
  const out = [], re = /href="([^"]*\/pluginfile\.php\/[^"]*\/mod_folder\/content\/[^"]*)"/g;
  for (let m; (m = re.exec(html));) { const u = m[1].replace(/&amp;/g, '&'); if (!out.includes(u)) out.push(u); }
  return out;
}
export const mainText = html => {
  const m = html.match(/<div[^>]*role="main"[^>]*>([\s\S]*?)(?:<footer|<\/section>\s*<section|$)/);
  return decode((m ? m[1] : html).replace(/<(script|style|nav|header|form)[\s\S]*?<\/\1>/g, ' ').replace(/<\/(p|li|tr|h\d|div)>/g, '\n')).slice(0, 60000);
};
const nameOf = (res, fallback) => {
  const d = res.headers.get('content-disposition') || '', star = d.match(/filename\*=UTF-8''([^;]+)/i), plain = d.match(/filename="?([^";]+)"?/i);
  let n = star ? star[1] : plain ? plain[1] : new URL(res.url).pathname.split('/').pop() || fallback;
  try { n = decodeURIComponent(n); } catch (_) { /* keep as sent */ }
  return n.replace(/[\\/:*?"<>|]/g, '_').slice(0, 180);
};

export async function syncMoodle({ base, home, limit = 80, gap = 900, log = () => {}, fetcher = fetch }) {
  const get = async url => {
    await pause(gap); // one request at a time, no faster than a person clicking
    const r = await fetcher(url, { credentials: 'include', redirect: 'follow' });
    if (new URL(r.url || url).host !== new URL(base).host || /\/login\//.test(r.url)) throw new SignedOut('Sign in to Moodle once in this browser');
    if (!r.ok) throw new Error(`Moodle answered ${r.status}`);
    return r;
  };
  const tell = (path, body) => fetcher(home + '/api/moodle/' + path, body instanceof FormData ? { method: 'POST', body } : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(async r => { if (!r.ok) throw new Error(`Life OS answered ${r.status}`); return r.json(); });
  let sent = 0, failed = 0, courses = [];
  try {
    const page = await (await get(base + '/my/courses.php')).text(), key = page.match(/"sesskey":"([^"]+)"/);
    if (!key) throw new SignedOut('Sign in to Moodle once in this browser');
    const call = 'core_course_get_enrolled_courses_by_timeline_classification';
    const r = await fetcher(`${base}/lib/ajax/service.php?sesskey=${key[1]}&info=${call}`, { method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify([{ index: 0, methodname: call, args: { offset: 0, limit: 0, classification: 'inprogress', sort: 'fullname' } }]) });
    const data = await r.json();
    if (data[0]?.error) throw new Error('Moodle would not list your modules');
    courses = data[0].data.courses.map(c => ({ id: c.id, name: decode(c.fullname) }));
    for (const c of courses) {
      const items = parseCourse(await (await get(`${base}/course/view.php?id=${c.id}`)).text(), base);
      const files = [];
      for (const it of items) {
        if (it.kind !== 'folder') { files.push(it); continue; }
        if ((await tell('wanted', { urls: [it.url + '#folder'] })).urls.length || Math.random() < 0.2) for (const u of parseFolder(await (await get(it.url)).text())) files.push({ ...it, kind: 'resource', url: u, title: decodeURIComponent(u.split('/').pop().split('?')[0]) });
      }
      const wanted = new Set(files.length ? (await tell('wanted', { urls: files.map(f => f.url) })).urls : []);
      for (const f of files.filter(x => wanted.has(x.url))) {
        if (sent + failed >= limit) return await finish('ok', `${sent} new files; more next time`);
        try {
          const res = await get(f.kind === 'resource' && f.url.includes('/mod/resource/') ? f.url + '&redirect=1' : f.url), type = res.headers.get('content-type') || '';
          const form = new FormData(); let name, blob;
          if (f.kind === 'assign' || f.kind === 'page' || type.includes('text/html')) {
            const text = mainText(await res.text());
            name = f.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 150) + (f.kind === 'assign' ? ' - coursework brief' : '') + '.txt'; blob = new Blob([text], { type: 'text/plain' });
          } else { name = nameOf(res, f.title); blob = await res.blob(); }
          if (blob.size > 78e6) { failed++; continue; }
          form.append('file', blob, name); form.append('url', f.url); form.append('course', c.name); form.append('section', f.section); form.append('title', f.title);
          const out = await tell('file', form); out.status === 'failed' ? failed++ : sent++;
          log(`${sent} files read`);
        } catch (e) { if (e instanceof SignedOut) throw e; failed++; }
      }
    }
    return await finish('ok', `${courses.length} modules checked, ${sent} new files${failed ? `, ${failed} could not be read` : ''}`);
  } catch (e) { return await finish(e instanceof SignedOut ? 'signed_out' : 'error', String(e.message).slice(0, 200)); }
  async function finish(state, detail) { await tell('state', { state, detail, courses: courses.map(c => c.name) }).catch(() => {}); return { state, detail, sent, failed }; }
}
