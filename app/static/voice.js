// Hands-free. Sound is cut into phrases here and recognised by Life OS on your own laptop; anything not addressed to it is dropped there.
import { api, toast } from './ui.js';
const RATE = 16000, STEP = 0.1;
const get = (k, d) => { try { return JSON.parse(localStorage.getItem('voice.' + k)) ?? d; } catch (_) { return d; } };
const set = (k, v) => { try { localStorage.setItem('voice.' + k, JSON.stringify(v)); } catch (_) { /* this visit only */ } };
export const prefs = { get aloud() { return get('aloud', false); }, set aloud(v) { set('aloud', v); }, get rate() { return get('rate', 1.05); }, set rate(v) { set('rate', v); }, get name() { return get('name', ''); }, set name(v) { set('name', v); } };
export const voice = { state: 'off', level: 0, heard: '', on: false };
const tell = (state = voice.state) => { voice.state = state; document.dispatchEvent(new CustomEvent('voice', { detail: state })); };

// --- speaking: a sentence at a time, so it starts before the answer is finished ---
const synth = window.speechSynthesis;
export const voices = () => (synth?.getVoices() || []).filter(v => v.lang.startsWith('en'));
// Voices that run on this device come first. The others send the text to their maker, so they are only used if chosen.
function pick() { const all = voices(); return all.find(v => v.name === prefs.name) || all.find(v => v.localService && v.lang === 'en-GB' && /ryan|george|daniel|male/i.test(v.name) && !/female/i.test(v.name)) || all.find(v => v.localService && v.lang === 'en-GB') || all.find(v => v.localService) || null; }
const clean = t => t.replace(/\[S\d+\]/g, '').replace(/\$+([^$]*)\$+/g, '$1').replace(/[*_#`>|]/g, '').replace(/^\s*[-•]\s+/gm, '').replace(/https?:\/\/\S+/g, 'a link').trim();
let queued = 0, tail = '', spokenUntil = 0;
export const speaking = () => queued > 0;
function utter(text) {
  text = clean(text); if (!text || !synth) return;
  const v = pick(); if (!v && voices().length) return; // only online voices exist and none was chosen
  const u = new SpeechSynthesisUtterance(text); u.voice = v; u.lang = v?.lang || 'en-GB'; u.rate = prefs.rate;
  let over = false; const mine = generation;
  const done = () => { if (over) return; over = true; clearTimeout(guard); if (mine !== generation) return; queued--; if (!queued) { spokenUntil = Date.now(); finished(); } };
  const guard = setTimeout(done, 4000 + text.length * 120); // some browsers forget to say that they finished
  u.onend = u.onerror = done; queued++; if (voice.on) tell('speaking'); synth.speak(u);
}
let generation = 0;
export function hush() { generation++; queued = 0; tail = ''; synth?.cancel(); if (voice.on && voice.state === 'speaking') tell('listening'); }
export const enabled = () => prefs.aloud || voice.on;
export function feed(text) { // text as it streams in
  if (!enabled()) return; tail += text;
  for (let m; (m = tail.match(/^[\s\S]*?[.!?:](?=\s)|^[\s\S]*?\n/));) { const s = tail.slice(0, m[0].length); if (/\b(?:e\.g|i\.e|Dr|Mr|Ms|vs|approx|Fig|Eq|No)\.$/.test(s.trim())) { const next = tail.slice(m[0].length).search(/[.!?](?=\s)/); if (next < 0) break; const cut = m[0].length + next + 1; utter(tail.slice(0, cut)); tail = tail.slice(cut); } else { utter(s); tail = tail.slice(m[0].length); } }
}
export function flush(extra = '') { const t = tail; tail = ''; if (!enabled()) return; utter(t); if (extra) utter(extra); if (!queued) finished(); }
let awakeUntil = 0;
function finished() { if (voice.on) { awakeUntil = Date.now() + 8000; tell('listening'); setTimeout(() => { if (voice.on && voice.state === 'listening') tell(); }, 8100); } }
export const awake = () => Date.now() < awakeUntil;

// --- listening ---
export function wav(samples) {
  const b = new DataView(new ArrayBuffer(44 + samples.length * 2)), str = (o, s) => [...s].forEach((c, i) => b.setUint8(o + i, c.charCodeAt(0)));
  str(0, 'RIFF'); b.setUint32(4, 36 + samples.length * 2, true); str(8, 'WAVEfmt '); b.setUint32(16, 16, true); b.setUint16(20, 1, true); b.setUint16(22, 1, true);
  b.setUint32(24, RATE, true); b.setUint32(28, RATE * 2, true); b.setUint16(32, 2, true); b.setUint16(34, 16, true); str(36, 'data'); b.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) b.setInt16(44 + i * 2, Math.max(-1, Math.min(1, samples[i])) * 32767, true);
  return b.buffer;
}
export function resample(x, from) {
  if (from === RATE) return x;
  const r = from / RATE, out = new Float32Array(Math.floor(x.length / r));
  for (let i = 0; i < out.length; i++) { let s = 0, n = 0; for (let j = Math.floor(i * r); j < Math.min(x.length, Math.max(Math.floor((i + 1) * r), Math.floor(i * r) + 1)); j++) { s += x[j]; n++; } out[i] = s / n; }
  return out;
}
// Splits sound into phrases by loudness, adapting to the room. Returns the phrase when one ends.
export function phrases({ quiet = 0.8, longest = 20 } = {}) {
  let floor = 0.005, before = [], now = null, loud = 0, silent = 0;
  return piece => {
    let e = 0; for (const s of piece) e += s * s; const level = Math.sqrt(e / piece.length), on = level > Math.max(0.01, floor * 3);
    if (!now) {
      if (!on) floor = floor * 0.95 + level * 0.05;
      before.push(piece); if (before.length > 6) before.shift();
      loud = on ? loud + 1 : 0;
      if (loud >= 2) { now = before; before = []; silent = 0; return { level, started: true }; }
      return { level };
    }
    now.push(piece); silent = on ? 0 : silent + STEP;
    if (silent < quiet && now.length * STEP < longest) return { level };
    // A noise that never stops is the room, not a person: raise the floor so that it no longer counts.
    if (silent < quiet) floor = Math.max(floor, level / 2);
    const whole = new Float32Array(now.reduce((n, p) => n + p.length, 0)); let at = 0; for (const p of now) { whole.set(p, at); at += p.length; }
    now = null; loud = 0; return { level, phrase: whole };
  };
}
let stream, ctx, node, onCommand = () => {}, waiting = 0;
export const setCommand = fn => { onCommand = fn; };
export async function open() {
  if (voice.on) return;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } }); }
  catch (e) { throw new Error(e.name === 'NotAllowedError' ? 'Microphone access was refused for this page.' : 'No microphone was found.'); }
  try {
    try { ctx = new AudioContext({ sampleRate: RATE }); ctx.createMediaStreamSource(stream); } catch (_) { ctx?.close(); ctx = new AudioContext(); }
    await ctx.audioWorklet.addModule('/static/mic-worklet.js'); await ctx.resume();
    node = new AudioWorkletNode(ctx, 'pieces'); ctx.createMediaStreamSource(stream).connect(node);
  } catch (e) { shut(); throw new Error('Listening could not start: ' + e.message); }
  const cut = phrases(), rate = ctx.sampleRate;
  node.port.onmessage = e => {
    const r = cut(e.data); voice.level = r.level;
    if (r.started && voice.state === 'listening') tell('hearing');
    if (r.phrase) recognise(resample(r.phrase, rate));
  };
  stream.getAudioTracks()[0].onended = shut;
  voice.on = true; awakeUntil = Date.now() + 8000; tell('listening');
}
export function shut() {
  stream?.getTracks().forEach(t => t.stop()); node?.disconnect(); if (ctx && ctx.state !== 'closed') ctx.close(); stream = ctx = node = null;
  const was = voice.on; voice.on = false; voice.level = 0; if (was) hush(); tell('off');
}
async function recognise(samples) {
  if (waiting > 1) return; // fall behind gracefully rather than answer something said a minute ago
  // While it is talking it can hear itself, so only its name, not any speech, may interrupt.
  const talkedOver = speaking() || Date.now() - spokenUntil < samples.length / RATE * 1000, open_ = awake() && !talkedOver;
  waiting++;
  try {
    const r = await fetch('/api/voice/hear?awake=' + open_, { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wav(samples) }), d = await r.json();
    if (!r.ok) throw new Error(d.detail);
    if (!voice.on) return;
    if (!d.addressed && !d.text) { if (voice.state === 'hearing') tell('listening'); return; }
    voice.heard = d.text; if (d.addressed) hush();
    if (/^(?:stop|quiet|be quiet|shut up|that'?s all|thanks?(?: you)?|never ?mind|cancel that|enough)[.! ]*$/i.test(d.text)) { document.dispatchEvent(new Event('stop-reply')); awakeUntil = 0; tell('listening'); return; }
    if (/^(?:stop listening|go to sleep|turn off(?: the)? (?:mic|microphone))[.! ]*$/i.test(d.text)) { shut(); toast('Hands-free is off.'); return; }
    if (!d.text) { utter('Yes?'); return; }
    tell('thinking'); await onCommand(d.text); if (voice.on && voice.state === 'thinking') finished();
  } catch (e) { toast(e.message || 'I could not recognise that.'); if (voice.on) tell('listening'); } finally { waiting--; }
}
