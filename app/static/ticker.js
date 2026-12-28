// Timers in a worker keep their pace when the tab is behind another window.
let t; onmessage = e => { clearInterval(t); if (e.data) t = setInterval(() => postMessage(0), e.data); };
