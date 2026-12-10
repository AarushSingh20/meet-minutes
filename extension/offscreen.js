// Offscreen document: captures tab audio (other participants) and the
// microphone (you) as two separate tracks, and streams each to the backend.
import { BACKEND_HTTP, BACKEND_WS } from "./config.js";

const CHUNK_MS = 5000;
let active = []; // { recorder, ws, stream }
let audioCtx = null;
let keepAlive = null;

// One track (tab or mic) -> one WebSocket. If the connection drops (server restart, Wi-Fi blip,
// a sleeping free server) we keep recording, hold the chunks in memory, and reconnect until
// everything has been delivered.
function streamTrack(stream, sessionId, source, token) {
  const url = `${BACKEND_WS}/audio?session=${sessionId}&source=${source}`;
  const queue = [];
  let ws = null;
  let firstChunk = null;   // holds the WebM header, needed if the server lost the file
  let everConnected = false;
  let done = false;        // set when we are finished (or gave up) so we stop reconnecting
  let retries = 0;
  let retryTimer = null;

  const flush = () => {
    while (queue.length && ws && ws.readyState === WebSocket.OPEN) ws.send(queue.shift());
  };

  function connect() {
    if (done) return;
    const sock = new WebSocket(url);
    ws = sock;
    sock.binaryType = "arraybuffer";
    let ready = false;

    // `stored` = how many bytes the server already has for this track (null if it did not say).
    const go = (stored) => {
      if (ready || ws !== sock) return;
      ready = true;
      if (everConnected && stored === 0 && firstChunk) sock.send(firstChunk); // server restarted: new file needs the header
      everConnected = true;
      retries = 0;
      flush();
    };
    sock.onopen = () => {
      sock.send(JSON.stringify({ token })); // first message = who is uploading
      setTimeout(() => go(null), 3000);      // older servers do not answer: carry on anyway
    };
    sock.onmessage = (e) => {
      try {
        const m = JSON.parse(e.data);
        if (typeof m.stored === "number") go(m.stored);
      } catch { /* ignore */ }
    };
    sock.onerror = (e) => console.error(`[${source}] websocket error`, e);
    sock.onclose = () => {
      if (ws !== sock || done) return;
      ws = null;
      const delay = Math.min(30000, 1000 * 2 ** retries++); // 1s, 2s, 4s ... 30s
      retryTimer = setTimeout(connect, delay);
    };
  }

  const recorder = new MediaRecorder(stream, { mimeType: "audio/webm;codecs=opus" });
  recorder.ondataavailable = async (e) => {
    if (!e.data || e.data.size === 0) return;
    const buf = await e.data.arrayBuffer();
    if (!firstChunk) firstChunk = buf;
    queue.push(buf);
    flush();
  };
  recorder.onstop = () => {
    // Give the last chunks up to ~15 s to get through, then close.
    let tries = 0;
    const t = setInterval(() => {
      flush();
      const sent = !queue.length && (!ws || ws.bufferedAmount === 0);
      if (sent || ++tries > 30) {
        clearInterval(t);
        done = true;
        clearTimeout(retryTimer);
        if (ws) ws.close();
      }
    }, 500);
  };

  connect();
  recorder.start(CHUNK_MS);
  active.push({ recorder, stream });
}

async function start({ streamId, sessionId, includeMic, token }) {
  const tabStream = await navigator.mediaDevices.getUserMedia({
    audio: { mandatory: { chromeMediaSource: "tab", chromeMediaSourceId: streamId } },
    video: false,
  });

  // Capturing a tab mutes it for the user, so play the audio back.
  audioCtx = new AudioContext();
  audioCtx.createMediaStreamSource(tabStream).connect(audioCtx.destination);

  streamTrack(tabStream, sessionId, "tab", token);

  // A tiny request every 4 minutes. Free hosting puts a server to sleep after ~15 minutes without
  // normal web requests (an open audio connection does not count), which would cut a long meeting.
  clearInterval(keepAlive);
  keepAlive = setInterval(() => fetch(`${BACKEND_HTTP}/health`, { cache: "no-store" }).catch(() => { }), 4 * 60 * 1000);

  let withMic = false;
  if (includeMic) {
    try {
      const micStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });
      streamTrack(micStream, sessionId, "mic", token);
      withMic = true;
    } catch (e) {
      console.warn("Mic unavailable, recording tab audio only", e);
    }
  }
  return withMic;
}

function stop() {
  for (const { recorder, stream } of active) {
    if (recorder.state !== "inactive") recorder.stop();
    stream.getTracks().forEach((t) => t.stop());
  }
  active = [];
  clearInterval(keepAlive);
  keepAlive = null;
  if (audioCtx) audioCtx.close();
  audioCtx = null;
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.target !== "offscreen") return;
  if (msg.type === "start") {
    start(msg)
      .then((withMic) => sendResponse({ ok: true, withMic }))
      .catch((e) => sendResponse({ ok: false, error: e.message }));
    return true;
  }
  if (msg.type === "stop") {
    stop();
    sendResponse({ ok: true });
  }
});