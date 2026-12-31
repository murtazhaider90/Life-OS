// One still picture at a time, only when asked for. The camera and screen are released straight away.
const MAX = 1568;
function still(source, w, h) {
  const r = Math.min(1, MAX / Math.max(w, h)), c = document.createElement('canvas'); c.width = Math.round(w * r); c.height = Math.round(h * r);
  c.getContext('2d').drawImage(source, 0, 0, c.width, c.height); return c.toDataURL('image/jpeg', 0.85);
}
async function grab(stream, settle) {
  try {
    const v = document.createElement('video'); v.muted = true; v.playsInline = true; v.srcObject = stream; await v.play();
    await new Promise(r => setTimeout(r, settle)); // let the exposure settle, or the share prompt fade
    return still(v, v.videoWidth, v.videoHeight);
  } finally { stream.getTracks().forEach(t => t.stop()); }
}
const plain = (e, what) => new Error(e.name === 'NotAllowedError' ? `${what} access was refused.` : e.name === 'NotFoundError' ? `No ${what.toLowerCase()} was found.` : e.message);
export const fromCamera = async () => { try { return await grab(await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1920 }, height: { ideal: 1080 }, facingMode: { ideal: 'environment' } } }), 700); } catch (e) { throw plain(e, 'Camera'); } };
export const canShareScreen = Boolean(navigator.mediaDevices?.getDisplayMedia);
export const fromScreen = async () => { try { return await grab(await navigator.mediaDevices.getDisplayMedia({ video: true }), 500); } catch (e) { throw plain(e, 'Screen'); } };
export async function fromFile(file) {
  let img; try { img = await createImageBitmap(file); } catch (_) { throw new Error('I can only read ordinary pictures, such as JPEG or PNG.'); }
  try { return still(img, img.width, img.height); } finally { img.close(); }
}
// “Look at this”, “what am I holding”, “check my screen”.
export function wants(text) {
  const t = text.toLowerCase();
  if (/\b(?:look at|check|see|read|what(?:'s| is) on|help (?:me )?with)\b.*\b(?:my |the |this )screen\b/.test(t)) return 'screen';
  return /^(?:can you |could you |please )?(?:have a |take a )?(?:look at (?:this|what i|my (?:work|working|page|notes))|look here|see this|read this|check (?:this|my working)|what am i holding|what do you see|what can you see|what(?:'s| is) (?:this|that)(?: i'm holding)?$)/.test(t.replace(/[?.!]+$/, '')) ? 'camera' : null;
}
