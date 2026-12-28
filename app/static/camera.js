// Runs on this computer only, using YOLOX-tiny through ONNX Runtime. Each frame is examined in memory and dropped; nothing but "phone" or
// "away", with times, is ever sent anywhere.
import { api } from './ui.js';
let net, ort, stream, video, ticker, busy = false;
const SIZE = 416, PERSON = 0, PHONES = [67, 65]; // the model often calls a phone held side-on a “remote”
const seen = { phone: [], away: [] }, open = {};
export const camera = { get running() { return Boolean(stream); }, state: 'off', last: null };
const say = s => { camera.state = s; document.dispatchEvent(new CustomEvent('camera', { detail: s })); };

export function judge(samples, need = 3, of = 5) { return samples.slice(-of).filter(x => x.hit).length >= need; }

export async function start() {
  if (stream) return;
  say('starting');
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480, frameRate: 10 }, audio: false });
  } catch (e) { stream = null; say('off'); throw new Error(e.name === 'NotAllowedError' ? 'Camera access was refused for this page.' : 'No camera is available.'); }
  try {
    if (!net) {
      ort = await import('./vendor/vision/ort.wasm.min.mjs');
      ort.env.wasm.numThreads = 1; ort.env.wasm.proxy = true; // recognise in a worker, so the page stays smooth
      ort.env.wasm.wasmPaths = '/static/vendor/vision/';
      net = await ort.InferenceSession.create('/static/vendor/vision/yolox_tiny.onnx', { executionProviders: ['wasm'] });
    }
    video = document.createElement('video'); video.muted = true; video.playsInline = true; video.srcObject = stream; await video.play();
  } catch (e) { stop(); throw new Error('The on-device recognition could not start: ' + e.message); }
  stream.getVideoTracks()[0].onended = stop;
  ticker = new Worker('/static/ticker.js'); ticker.onmessage = look; ticker.postMessage(1500);
  say('watching');
}
export function stop() {
  for (const k of Object.keys(open)) close(k);
  ticker?.terminate(); stream?.getTracks().forEach(t => t.stop());
  stream = ticker = video = null; seen.phone = []; seen.away = []; say('off');
}
// Best score for each thing in one picture. Input is letterboxed, blue-green-red, 0 to 255, as the model expects.
export async function detect(source, w, h) {
  const c = detect.canvas ||= new OffscreenCanvas(SIZE, SIZE), g = detect.ctx ||= c.getContext('2d', { willReadFrequently: true }), r = Math.min(SIZE / w, SIZE / h);
  g.fillStyle = 'rgb(114,114,114)'; g.fillRect(0, 0, SIZE, SIZE); g.drawImage(source, 0, 0, Math.round(w * r), Math.round(h * r));
  const px = g.getImageData(0, 0, SIZE, SIZE).data, n = SIZE * SIZE, x = new Float32Array(3 * n);
  for (let i = 0; i < n; i++) { x[i] = px[4 * i + 2]; x[n + i] = px[4 * i + 1]; x[2 * n + i] = px[4 * i]; }
  g.clearRect(0, 0, SIZE, SIZE);
  const out = (await net.run({ [net.inputNames[0]]: new ort.Tensor('float32', x, [1, 3, SIZE, SIZE]) }))[net.outputNames[0]], d = out.data, step = out.dims[2];
  let phone = 0, person = 0;
  for (let i = 0; i < d.length; i += step) {
    const o = d[i + 4]; if (o < 0.05) continue;
    person = Math.max(person, o * d[i + 5 + PERSON]); for (const k of PHONES) phone = Math.max(phone, o * d[i + 5 + k]);
  }
  return { phone, person };
}
async function look() {
  if (busy || !stream || video.readyState < 2) return;
  busy = true;
  try {
    const t = performance.now(), r = await detect(video, video.videoWidth, video.videoHeight), at = Date.now();
    camera.last = { at, ...r, ms: Math.round(performance.now() - t) };
    const phone = r.phone >= 0.3;
    for (const [k, hit] of [['phone', phone], ['away', !phone && r.person < 0.3]]) { seen[k].push({ at, hit }); if (seen[k].length > 24) seen[k].shift(); }
    // Phone: 3 of the last 5 looks, about five seconds. Away: nobody for about half a minute.
    await mark('phone', judge(seen.phone), seen.phone.slice(-5).every(x => !x.hit));
    await mark('away', judge(seen.away, 18, 20), seen.away.slice(-2).some(x => !x.hit));
    if (stream) document.dispatchEvent(new CustomEvent('camera', { detail: open.phone ? 'phone' : open.away ? 'away' : 'watching' }));
  } catch (_) { /* one bad frame is not worth stopping for */ } finally { busy = false; }
}
async function mark(kind, begin, end) {
  if (!open[kind] && begin) {
    const first = seen[kind].find(x => x.hit) || { at: Date.now() };
    const slot = open[kind] = { from: first.at, sent: Date.now(), id: null };
    const r = await send(kind, slot); if (r) { slot.id = r.id; if (r.reminder) document.dispatchEvent(new CustomEvent('reminder', { detail: r.reminder })); }
  } else if (open[kind] && end) close(kind);
  else if (open[kind] && Date.now() - open[kind].sent > 15000) { open[kind].sent = Date.now(); send(kind, open[kind]); }
}
function close(kind) { const s = open[kind]; delete open[kind]; if (s?.id) send(kind, s); }
const send = (kind, s) => api('/attention', { method: 'POST', body: { kind, started_at: new Date(s.from).toISOString(), ended_at: new Date().toISOString(), id: s.id } }).catch(e => { if (/no session/.test(e.message)) stop(); return null; });
