// Offscreen document: captures tab audio (other participants) and the
// microphone (you) as two separate tracks, and streams each to the backend.
import { BACKEND_WS } from "./config.js";

const CHUNK_MS = 5000;
let active = []; // { recorder, ws, stream }
let audioCtx = null;

function streamTrack(stream, sessionId, source, token) {
  const ws = new WebSocket(`${BACKEND_WS}/audio?session=${sessionId}&source=${source}`);
  ws.binaryType = "arraybuffer";
  const queue = [];

  const recorder = new MediaRecorder(stream, { mimeType: "audio/webm;codecs=opus" });
  recorder.ondataavailable = async (e) => {
    if (!e.data || e.data.size === 0) return;
    const buf = await e.data.arrayBuffer();
    if (ws.readyState === WebSocket.OPEN) ws.send(buf);
    else queue.push(buf);
  };
  recorder.onstop = () => {
    // Wait for the final chunk to be sent before closing.
    setTimeout(() => ws.close(), 1000);
  };
  ws.onopen = () => {
    ws.send(JSON.stringify({ token })); // first message = who is uploading
    while (queue.length) ws.send(queue.shift());
  };
  ws.onerror = (e) => console.error(`[${source}] websocket error`, e);

  recorder.start(CHUNK_MS);
  active.push({ recorder, ws, stream });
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