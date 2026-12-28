import { syncMoodle } from './moodle.js';
const HOME = 'http://127.0.0.1:8000', DEFAULTS = { moodle: true, base: 'https://moodle.nottingham.ac.uk', activity: false };
const settings = () => chrome.storage.local.get(DEFAULTS);
let busy = false;

function schedule() { chrome.alarms.create('moodle', { delayInMinutes: 2, periodInMinutes: 180 }); chrome.alarms.create('sample', { periodInMinutes: 1 }); }
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener(async a => { if (a.name === 'sample') sample(); if (a.name === 'moodle' && (await settings()).moodle) run(); });
chrome.runtime.onMessage.addListener((m, _s, reply) => { if (m === 'sync') { run().then(reply); return true; } });
// Signing in to Moodle by hand is the cue to catch up straight away.
chrome.tabs.onUpdated.addListener(async (_id, info, tab) => {
  if (info.status !== 'complete' || !tab.url) return;
  const s = await settings(), { last } = await chrome.storage.local.get('last');
  if (s.moodle && tab.url.startsWith(s.base + '/my') && (!last || last.state !== 'ok' || Date.now() - last.at > 36e5)) run();
});

async function run() {
  if (busy) return { state: 'busy', detail: 'Already checking' };
  busy = true;
  // A long check must outlive the usual 30-second limit on idle workers.
  const awake = setInterval(() => chrome.runtime.getPlatformInfo(), 20000);
  try {
    const { base } = await settings();
    try { await fetch(HOME + '/health'); } catch (_) { return { state: 'error', detail: 'Life OS is not running' }; }
    await chrome.storage.local.set({ last: { state: 'running', detail: 'Checking Moodle…', at: Date.now() } });
    const r = await syncMoodle({ base, home: HOME, log: detail => chrome.storage.local.set({ last: { state: 'running', detail, at: Date.now() } }) });
    await chrome.storage.local.set({ last: { ...r, at: Date.now() } });
    chrome.action.setBadgeText({ text: r.state === 'signed_out' ? '!' : '' });
    return r;
  } finally { clearInterval(awake); busy = false; }
}

async function sample() {
  if (!(await settings()).activity) return;
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const win = await chrome.windows.getLastFocused().catch(() => null);
  if (!tab?.url || !win?.focused) return;
  let domain; try { const u = new URL(tab.url); if (!['http:', 'https:'].includes(u.protocol)) return; domain = u.hostname.toLowerCase(); } catch { return; }
  const event = { kind: 'domain_sample', occurred_at: new Date().toISOString(), duration_seconds: 60, application: 'browser', domain, source: 'browser_extension', source_event_id: `browser:${Math.floor(Date.now() / 60000)}:${domain}` };
  try { await fetch(HOME + '/api/activity/events/bulk', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ events: [event] }) }); } catch (_) { /* Life OS is closed */ }
}
