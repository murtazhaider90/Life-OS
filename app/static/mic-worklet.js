// Gathers microphone samples into tenth-of-a-second pieces for voice.js. Nothing is kept.
registerProcessor('pieces', class extends AudioWorkletProcessor {
  constructor() { super(); this.size = Math.round(sampleRate / 10); this.buf = new Float32Array(this.size); this.n = 0; }
  process(inputs) {
    const ch = inputs[0][0];
    if (ch) for (let i = 0; i < ch.length; i++) { this.buf[this.n++] = ch[i]; if (this.n === this.size) { this.port.postMessage(this.buf.slice()); this.n = 0; } }
    return true;
  }
});
