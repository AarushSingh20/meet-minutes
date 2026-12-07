const $ = (id) => document.getElementById(id);
const toggle = $("toggle");
const micBtn = $("mic");
const statusEl = $("status");
const agendaEl = $("agenda");
const langEl = $("lang");
const setupEl = $("setup");
const nameEl = $("myname");

const send = (msg) => chrome.runtime.sendMessage({ target: "background", ...msg });

// ---------- sign-in ----------

function showAuth(auth) {
  $("loggedout").hidden = !!auth;
  $("loggedin").hidden = !auth;
  if (auth) {
    $("who").textContent = auth.user.name ? `${auth.user.name} · ${auth.user.email}` : auth.user.email;
    $("avatar").src = auth.user.picture || "";
    $("avatar").style.display = auth.user.picture ? "" : "none";
    loadHistory();
  }
}

$("signin").addEventListener("click", async () => {
  statusEl.textContent = "Google sign-in window opened. If this popup closes, sign in there and open the popup again.";
  const r = await send({ type: "signIn" });
  if (!r.ok) statusEl.textContent = r.error;
});

$("signout").addEventListener("click", async () => {
  await send({ type: "signOut" });
  statusEl.textContent = "";
});

// Works even if the popup stayed open during sign-in.
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local" || !changes.auth) return;
  statusEl.textContent = "";
  showAuth(changes.auth.newValue || null);
  if (changes.auth.newValue) chrome.storage.local.get("userName").then((s) => { if (s.userName) nameEl.value = s.userName; });
});

async function loadHistory() {
  const r = await send({ type: "history" });
  const box = $("historyList");
  box.textContent = "";
  if (!r.ok || !r.sessions.length) { $("history").hidden = true; return; }
  $("history").hidden = false;
  for (const s of r.sessions) {
    const a = document.createElement("a");
    const when = s.startedAt ? new Date(s.startedAt).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "";
    a.textContent = s.title || s.id;
    const small = document.createElement("small");
    small.textContent = ` · ${when}${s.status && s.status !== "minutes_ready" ? " · " + s.status.replace("_", " ") : ""}`;
    a.append(small);
    a.title = s.title || s.id;
    a.onclick = () => send({ type: "openReview", sessionId: s.id });
    box.append(a);
  }
}

// ---------- recording ----------

// Remember the language choice and agenda draft between popup openings.
chrome.storage.local.get(["minutesLanguage", "agendaDraft", "userName"]).then((s) => {
  if (s.userName) nameEl.value = s.userName;
  if (s.minutesLanguage) langEl.value = s.minutesLanguage;
  if (s.agendaDraft) agendaEl.value = s.agendaDraft;
});
nameEl.oninput = () => chrome.storage.local.set({ userName: nameEl.value.trim() });
langEl.onchange = () => chrome.storage.local.set({ minutesLanguage: langEl.value });
agendaEl.oninput = () => chrome.storage.local.set({ agendaDraft: agendaEl.value });

function render(recording) {
  setupEl.hidden = !!recording;
  if (recording) {
    toggle.textContent = "Stop recording";
    toggle.className = "stop";
    const mins = Math.floor((Date.now() - recording.startedAt) / 60000);
    statusEl.textContent = `Recording ${recording.withMic ? "(tab + mic)" : "(tab only)"} · ${mins} min`;
  } else {
    toggle.textContent = "Start recording";
    toggle.className = "start";
  }
}

toggle.addEventListener("click", async () => {
  toggle.disabled = true;
  statusEl.textContent = "";
  const { recording } = await send({ type: "state" });
  let reply;
  if (recording) {
    reply = await send({ type: "stop" });
    if (reply.ok) statusEl.textContent = "Stopped. The review page will open…";
  } else {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const agenda = agendaEl.value.split("\n").map((a) => a.trim()).filter(Boolean);
    reply = await send({ type: "start", tabId: tab.id, agenda, minutesLanguage: langEl.value, userName: nameEl.value.trim() });
    if (reply.ok) chrome.storage.local.remove("agendaDraft");
  }
  if (!reply.ok) statusEl.textContent = reply.error;
  else render(reply.recording);
  toggle.disabled = false;
});

// Offscreen documents cannot show a permission prompt, so the mic
// permission is granted once from a normal extension page.
micBtn.addEventListener("click", () => {
  chrome.tabs.create({ url: chrome.runtime.getURL("permission.html") });
});

chrome.storage.local.get("micGranted").then(({ micGranted }) => {
  if (micGranted) micBtn.style.display = "none";
});

send({ type: "auth" }).then((r) => showAuth(r.ok ? r.auth : null));
send({ type: "state" }).then((r) => r.ok && render(r.recording));