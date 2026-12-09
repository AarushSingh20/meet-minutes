// Service worker: coordinates recording. MV3 service workers cannot use
// audio APIs, so the actual recording happens in an offscreen document.
import { BACKEND_HTTP, GOOGLE_CLIENT_ID } from "./config.js";

const OFFSCREEN_URL = "offscreen.html";

async function ensureOffscreen() {
  const contexts = await chrome.runtime.getContexts({
    contextTypes: ["OFFSCREEN_DOCUMENT"],
  });
  if (contexts.length > 0) return;
  await chrome.offscreen.createDocument({
    url: OFFSCREEN_URL,
    reasons: ["USER_MEDIA"],
    justification: "Record Google Meet tab audio and microphone for transcription",
  });
}

// ---------- Google sign-in ----------

async function getAuth() {
  const { auth = null } = await chrome.storage.local.get("auth");
  return auth; // { token, user: { name, email, picture } } or null
}

// fetch() with the login token attached. A 401 means the login expired.
async function authFetch(path, options = {}) {
  const auth = await getAuth();
  if (!auth) throw new Error("Please sign in with Google first");
  const res = await fetch(`${BACKEND_HTTP}${path}`, {
    ...options,
    headers: { ...(options.headers || {}), Authorization: `Bearer ${auth.token}` },
  });
  if (res.status === 401) {
    await chrome.storage.local.remove("auth");
    throw new Error("Your sign-in expired. Please sign in again.");
  }
  return res;
}

async function signIn() {
  const nonce = crypto.randomUUID();
  const url = new URL("https://accounts.google.com/o/oauth2/v2/auth");
  url.search = new URLSearchParams({
    client_id: GOOGLE_CLIENT_ID,
    response_type: "id_token",
    redirect_uri: chrome.identity.getRedirectURL(), // https://<extension-id>.chromiumapp.org/
    scope: "openid email profile",
    nonce,
    prompt: "select_account",
  }).toString();

  const responseUrl = await chrome.identity.launchWebAuthFlow({ url: url.toString(), interactive: true });
  const params = new URLSearchParams(new URL(responseUrl).hash.slice(1));
  const idToken = params.get("id_token");
  if (!idToken) throw new Error(params.get("error") || "Google sign-in failed");

  const res = await fetch(`${BACKEND_HTTP}/auth/google`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idToken, nonce }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Sign-in failed (${res.status})`);
  }
  const { token, user } = await res.json();
  await chrome.storage.local.set({ auth: { token, user } });
  // First sign-in: fill "Your name" from the Google account (the user can still change it).
  const { userName } = await chrome.storage.local.get("userName");
  if (!userName && user.name) await chrome.storage.local.set({ userName: user.name });
  return user;
}

async function signOut() {
  const auth = await getAuth();
  if (auth) {
    await fetch(`${BACKEND_HTTP}/auth/logout`, {
      method: "POST",
      headers: { Authorization: `Bearer ${auth.token}` },
    }).catch(() => { });
  }
  await chrome.storage.local.remove("auth");
}

async function deleteAccount() {
  const res = await authFetch("/me", { method: "DELETE" });
  if (!res.ok) throw new Error(`Could not delete your account (${res.status})`);
  await chrome.storage.local.remove("auth");
}

async function history() {
  const res = await authFetch("/sessions?limit=5");
  if (!res.ok) throw new Error(`Could not load recordings (${res.status})`);
  return (await res.json()).sessions;
}

// The login token travels in the URL #fragment: the browser never sends it to the server,
// and the review page moves it into its own storage and removes it from the address bar.
async function openReview(sessionId) {
  const auth = await getAuth();
  const frag = auth ? `#t=${encodeURIComponent(auth.token)}` : "";
  await chrome.tabs.create({ url: `${BACKEND_HTTP}/review/${sessionId}${frag}` });
}

async function getState() {
  const { recording = null } = await chrome.storage.session.get("recording");
  return recording;
}

async function startRecording(tabId, agenda = [], minutesLanguage = "en", userName = "", spokenLanguage = "auto") {
  if (await getState()) throw new Error("Already recording");

  const tab = await chrome.tabs.get(tabId);
  if (!tab.url || !tab.url.startsWith("https://meet.google.com/")) {
    throw new Error("Open a Google Meet call first");
  }

  const auth = await getAuth();
  if (!auth) throw new Error("Please sign in with Google first");

  const res = await authFetch("/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ meetUrl: tab.url, startedAt: new Date().toISOString(), agenda, minutesLanguage, spokenLanguage, userName }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Backend error: ${res.status}`);
  }
  const { sessionId } = await res.json();

  const streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tabId });
  await ensureOffscreen();

  const { micGranted = false } = await chrome.storage.local.get("micGranted");
  const t0 = Date.now(); // audio time zero, used to line up speaker names
  const reply = await chrome.runtime.sendMessage({
    target: "offscreen",
    type: "start",
    streamId,
    sessionId,
    includeMic: micGranted,
    token: auth.token,
  });
  if (!reply || !reply.ok) throw new Error(reply?.error || "Offscreen failed to start");

  // If the mic was supposed to work but failed, show the "Allow microphone" button again.
  if (micGranted && !reply.withMic) await chrome.storage.local.set({ micGranted: false });

  const recording = { sessionId, tabId, startedAt: t0, withMic: reply.withMic };
  await chrome.storage.session.set({ recording });
  // Tell the Meet page to start noting who is speaking (needs captions on).
  chrome.tabs.sendMessage(tabId, { target: "content", type: "start", startedAt: t0 }).catch(() => { });
  chrome.action.setBadgeText({ text: "REC" });
  chrome.action.setBadgeBackgroundColor({ color: "#d93025" });
  return recording;
}

async function stopRecording(prefetchedEvents = null) {
  const recording = await getState();
  if (!recording) return null;

  await chrome.runtime.sendMessage({ target: "offscreen", type: "stop" }).catch(() => { });
  await chrome.storage.session.remove("recording");
  chrome.action.setBadgeText({ text: "" });

  // Give the last audio chunks a moment to upload, then tell the backend.
  await new Promise((r) => setTimeout(r, 1500));

  // Send the "who spoke when" timeline BEFORE asking the backend to process.
  const spoken = prefetchedEvents
    ? { events: prefetchedEvents }
    : await chrome.tabs.sendMessage(recording.tabId, { target: "content", type: "stop" }).catch(() => null);
  if (spoken && spoken.events && spoken.events.length) {
    await authFetch(`/sessions/${recording.sessionId}/speakers`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ events: spoken.events }),
    }).catch(() => { });
  }

  await authFetch(`/sessions/${recording.sessionId}/stop`, { method: "POST" }).catch(() => { });
  await chrome.offscreen.closeDocument().catch(() => { });
  // Open the review screen; it shows progress until the minutes are ready.
  await openReview(recording.sessionId);
  return recording;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.target !== "background") return;
  (async () => {
    try {
      if (msg.type === "meetingEnded") {
        // The Meet page says the call is over: stop and open the review page.
        const r = await getState();
        if (r && sender.tab && r.tabId === sender.tab.id) await stopRecording(msg.events || []);
        sendResponse({ ok: true });
      } else if (msg.type === "start") sendResponse({ ok: true, recording: await startRecording(msg.tabId, msg.agenda, msg.minutesLanguage, msg.userName, msg.spokenLanguage) });
      else if (msg.type === "stop") sendResponse({ ok: true, recording: await stopRecording() });
      else if (msg.type === "state") sendResponse({ ok: true, recording: await getState() });
      else if (msg.type === "auth") sendResponse({ ok: true, auth: await getAuth() });
      else if (msg.type === "signIn") sendResponse({ ok: true, user: await signIn() });
      else if (msg.type === "signOut") { await signOut(); sendResponse({ ok: true }); }
      else if (msg.type === "deleteAccount") { await deleteAccount(); sendResponse({ ok: true }); }
      else if (msg.type === "history") sendResponse({ ok: true, sessions: await history() });
      else if (msg.type === "openReview") { await openReview(msg.sessionId); sendResponse({ ok: true }); }
    } catch (e) {
      sendResponse({ ok: false, error: e.message });
    }
  })();
  return true; // async response
});

// Stop automatically if the Meet tab is closed.
chrome.tabs.onRemoved.addListener(async (tabId) => {
  const recording = await getState();
  if (recording && recording.tabId === tabId) await stopRecording();
});