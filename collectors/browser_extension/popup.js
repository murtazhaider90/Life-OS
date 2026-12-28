const $ = id => document.getElementById(id), defaults = { moodle: true, base: 'https://moodle.nottingham.ac.uk', activity: false };
async function draw() { const { last } = await chrome.storage.local.get('last'); $('s').textContent = last ? `${last.detail} (${new Date(last.at).toLocaleString('en-GB', { dateStyle: 'short', timeStyle: 'short' })})` : 'Not checked yet.'; }
(async () => {
  const s = await chrome.storage.local.get(defaults);
  $('moodle').checked = s.moodle; $('activity').checked = s.activity; $('base').value = s.base; draw();
  for (const k of ['moodle', 'activity']) $(k).onchange = e => chrome.storage.local.set({ [k]: e.target.checked });
  $('base').onchange = async e => { try { const u = new URL(e.target.value); if (u.protocol !== 'https:') throw 0; if (await chrome.permissions.request({ origins: [u.origin + '/*'] })) await chrome.storage.local.set({ base: u.origin + u.pathname.replace(/\/$/, '') }); } catch (_) { $('s').textContent = 'Enter the full https address of your Moodle.'; } };
  $('go').onclick = async () => { $('go').disabled = true; chrome.runtime.sendMessage('sync').then(() => { $('go').disabled = false; draw(); }); };
  chrome.storage.onChanged.addListener(draw);
})();
