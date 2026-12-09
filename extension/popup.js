import { BACKEND_HTTP } from "./config.js";

const $ = (id) => document.getElementById(id);
const local = chrome.storage.local;
const send = (message) => chrome.runtime.sendMessage({ target: "background", ...message });
let recording = null,
  user = null,
  timer,
  animation,
  busy = false;

document.querySelectorAll(".privacy").forEach((link) => (link.href = BACKEND_HTTP + "/assets/privacy.html"));
function status(message = "", error = false) {
  $("status").textContent = message;
  $("status").classList.toggle("error", error);
}
async function run(task) {
  if (busy) return;
  busy = true;
  status();
  const controls = ["start", "stop", "signin", "signout"].map($);
  controls.forEach((button) => (button.disabled = true));
  try {
    await task();
  } catch (error) {
    status(error.message || "Could not connect. Check your backend and try again.", true);
    window.scrollTo(0, 0);
  } finally {
    busy = false;
    $("start").querySelector("span").textContent = "Start recording";
    $("stop").querySelector("span").textContent = "Stop recording";
    controls.forEach((button) => (button.disabled = false));
  }
}
async function request(msg) {
  const result = await send(msg);
  if (!result?.ok) throw new Error(result?.error || "The extension did not respond. Reopen the popup.");
  return result;
}
function menu(open) {
  $("account-menu").hidden = !open;
  $("profile").setAttribute("aria-expanded", String(open));
}
$("profile").onclick = () => menu($("account-menu").hidden);
document.addEventListener("click", (e) => {
  if (!$("account").contains(e.target)) menu(false);
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || e.defaultPrevented) return;
  if (!$("account-menu").hidden) {
    e.preventDefault();
    menu(false);
    $("profile").focus();
  } else if (!$("history").hidden) {
    e.preventDefault();
    showRecent(false);
  }
});

function showMic(ready) {
  $("mic").disabled = Boolean(ready);
  $("mic-detail").textContent = ready ? "Meeting audio and your voice" : "Meeting audio only";
  $("mic-state").textContent = ready ? "Ready" : "Set up";
  $("mic").title = ready ? "Microphone access granted" : "Allow access to include your voice";
}

// Load history only on demand, so it never pushes the record button off-screen.
let historyRequest = 0;
function showRecent(open) {
  menu(false);
  $("recent").setAttribute("aria-expanded", String(open));
  $("setup").hidden = open || !user || Boolean(recording);
  $("history").hidden = !open;
  $("history-list").replaceChildren();
  historyRequest++;
  if (open) {
    $("back").focus({ preventScroll: true });
    loadHistory();
  } else if (!$("recent").hidden) {
    $("recent").focus({ preventScroll: true });
  }
}
$("recent").onclick = () => showRecent($("history").hidden);
$("back").onclick = () => showRecent(false);
$("retry").onclick = () => loadHistory();

async function loadHistory() {
  if (!user || recording || $("history").hidden) return;
  const id = ++historyRequest;
  const list = $("history-list");
  const note = $("history-note");
  list.replaceChildren();
  $("retry").hidden = true;
  note.textContent = "Loading recordings…";
  let result;
  try {
    result = await request({ type: "history" });
    if (id !== historyRequest) return;
    if (!Array.isArray(result.sessions)) throw new Error("Unexpected response");
  } catch {
    if (id !== historyRequest) return;
    note.textContent = "Couldn’t load recordings. Check that your server is running.";
    $("retry").hidden = false;
    return;
  }
  note.textContent = result.sessions.length
    ? ""
    : "Your last five recordings will appear here after you finish a meeting.";
  for (const s of result.sessions) {
    const button = document.createElement("button");
    button.className = "entry";
    button.innerHTML =
      '<svg class="icon" viewBox="0 0 24 24"><path d="M5 2h9l5 5v15H5zM14 2v6h5"/></svg><span></span><small></small><svg class="icon" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>';
    const date = s.startedAt
      ? new Date(s.startedAt).toLocaleDateString("en-GB", { day: "numeric", month: "short" })
      : "";
    button.querySelector("span").textContent = s.title || s.id;
    button.querySelector("small").textContent =
      s.status === "minutes_ready" ? date : (s.status || date).replaceAll("_", " ");
    button.title = (s.title || s.id) + " · " + date;
    button.onclick = () => run(() => request({ type: "openReview", sessionId: s.id }));
    list.append(button);
  }
}
function showAuth(auth) {
  user = auth?.user || null;
  menu(false);
  if (user) {
    $("who").textContent = user.email || user.name;
    const parts = (user.name || user.email || "?").trim().split(/\s+/);
    $("initials").textContent = [parts[0], parts.length > 1 ? parts.at(-1) : ""]
      .map((word) => Array.from(word)[0] || "")
      .join("")
      .toUpperCase();
    const image = $("avatar");
    image.hidden = true;
    $("initials").hidden = false;
    image.onload = () => {
      image.hidden = false;
      $("initials").hidden = true;
    };
    image.onerror = () => {
      image.hidden = true;
      $("initials").hidden = false;
    };
    if (user.picture) image.src = user.picture;
    else image.removeAttribute("src");
    if (!$("myname").value) $("myname").value = user.name || "";
  }
  render();
}
function render() {
  clearInterval(timer);
  animation?.kill();
  historyRequest++;
  $("history").hidden = true;
  $("history-list").replaceChildren();
  $("recent").hidden = document.querySelector(".divider").hidden = !user || Boolean(recording);
  $("recent").setAttribute("aria-expanded", "false");
  $("account").hidden = !user;
  $("loggedout").hidden = Boolean(user || recording);
  $("setup").hidden = !user || Boolean(recording);
  $("active").hidden = !recording;
  $("signout").hidden = $("delete-account").hidden = Boolean(recording);
  if (!recording) {
    syncName();
    return;
  }
  const tick = () => {
    const seconds = Math.max(0, Math.floor((Date.now() - recording.startedAt) / 1000));
    const pad = (n) => String(n).padStart(2, "0");
    $("timer").textContent = pad(Math.floor(seconds / 60)) + ":" + pad(seconds % 60);
  };
  tick();
  timer = setInterval(tick, 1000);
  $("source").textContent = recording.withMic ? "Tab audio + microphone" : "Tab audio only · microphone off";
  const wave = $("wave");
  wave.replaceChildren();
  for (let i = 0; i < 41; i++) {
    const bar = document.createElement("i");
    bar.style.height = 6 + Math.round(Math.abs(Math.sin(i * 0.62) * Math.cos(i * 0.16)) * 46) + "px";
    wave.append(bar);
  }
  // Visual recording indicator. Audio stays in the offscreen document.
  if (window.gsap && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    animation = gsap.to("#wave i", {
      scaleY: 0.32,
      duration: 0.44,
      stagger: { each: 0.035, repeat: -1, yoyo: true },
      ease: "sine.inOut",
    });
  }
}
$("signin").onclick = () =>
  run(async () => {
    status("Finish signing in with Google, then reopen the extension if it closes.");
    await request({ type: "signIn" });
    status();
  });
$("signout").onclick = () =>
  run(async () => {
    menu(false);
    await request({ type: "signOut" });
    await local.remove(["userName", "agendaDraft"]);
    $("myname").value = $("agenda").value = "";
    showAuth(null);
  });

// Two clicks: the first one asks, the second one deletes (no pop-up dialog needed).
let deleteArmed;
const deleteLabel = "Delete my account and data";
$("delete-account").onclick = () => {
  const button = $("delete-account"),
    text = button.querySelector("span");
  if (!button.dataset.armed) {
    button.dataset.armed = "1";
    text.textContent = "Click again to delete everything";
    deleteArmed = setTimeout(() => {
      delete button.dataset.armed;
      text.textContent = deleteLabel;
    }, 5000);
    return;
  }
  clearTimeout(deleteArmed);
  delete button.dataset.armed;
  text.textContent = deleteLabel;
  run(async () => {
    menu(false);
    await request({ type: "deleteAccount" });
    await local.remove(["userName", "agendaDraft"]);
    $("myname").value = $("agenda").value = "";
    showAuth(null);
    status("Your account and all your recordings were deleted.");
  });
};

$("mic").onclick = () => run(() => chrome.tabs.create({ url: chrome.runtime.getURL("permission.html") }));
const nameInput = $("myname");
let previousName = "";
function syncName() {
  const name = nameInput.value.trim();
  $("display-name").textContent = name || "Add your name";
  $("edit-name").title = name ? "Edit " + name : "Add your name";
}
function editName() {
  if (!nameInput.hidden) return;
  previousName = nameInput.value;
  $("edit-name").hidden = true;
  nameInput.hidden = $("done-name").hidden = false;
  nameInput.focus();
  nameInput.select();
}
function finishName(cancel = false, restoreFocus = false) {
  if (nameInput.hidden) return;
  nameInput.value = cancel ? previousName : nameInput.value.trim();
  local.set({ userName: nameInput.value });
  nameInput.hidden = $("done-name").hidden = true;
  $("edit-name").hidden = false;
  syncName();
  if (restoreFocus) $("edit-name").focus();
}
$("edit-name").onclick = editName;
document.querySelector(".identity label").onclick = (event) => {
  event.preventDefault();
  editName();
};
nameInput.oninput = () => local.set({ userName: nameInput.value.trim() });
nameInput.onkeydown = (event) => {
  if (event.isComposing || !["Enter", "Escape"].includes(event.key)) return;
  event.preventDefault();
  finishName(event.key === "Escape", true);
};
$("done-name").onclick = () => finishName(false, true);
document.querySelector(".identity").addEventListener("focusout", (event) => {
  if (!event.currentTarget.contains(event.relatedTarget)) finishName();
});
$("agenda").oninput = () => local.set({ agendaDraft: $("agenda").value });
$("spoken").onchange = () => local.set({ spokenLanguage: $("spoken").value });
const lang = () => document.querySelector('input[name="lang"]:checked').value;
document
  .querySelectorAll('input[name="lang"]')
  .forEach((radio) => (radio.onchange = () => local.set({ minutesLanguage: lang() })));
$("start").onclick = () =>
  run(async () => {
    $("start").querySelector("span").textContent = "Starting…";
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id) throw new Error("Open a Google Meet call first.");
    const result = await request({
      type: "start",
      tabId: tab.id,
      minutesLanguage: lang(),
      spokenLanguage: $("spoken").value,
      userName: $("myname").value.trim(),
      agenda: $("agenda")
        .value.split(/\r?\n/)
        .map((v) => v.trim())
        .filter(Boolean),
    });
    recording = result.recording;
    $("agenda").value = "";
    await local.remove("agendaDraft");
    render();
  });
$("stop").onclick = () =>
  run(async () => {
    $("stop").querySelector("span").textContent = "Finishing…";
    await request({ type: "stop" });
    recording = null;
    render();
    status("Recording stopped. Your review will open in a new tab.");
  });
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local") {
    if (changes.auth) {
      status();
      showAuth(changes.auth.newValue);
    }
    if (changes.micGranted) showMic(changes.micGranted.newValue);
  }
  if (area === "session" && changes.recording) {
    recording = changes.recording.newValue || null;
    render();
  }
});
run(async () => {
  const [prefs, auth, state] = await Promise.all([
    local.get(["minutesLanguage", "spokenLanguage", "userName", "agendaDraft", "micGranted"]),
    request({ type: "auth" }),
    request({ type: "state" }),
  ]);
  $("myname").value = prefs.userName || "";
  $("agenda").value = prefs.agendaDraft || "";
  $("spoken").value = prefs.spokenLanguage || "auto";
  if (!$("spoken").value) $("spoken").value = "auto";
  document.querySelector('input[value="' + (prefs.minutesLanguage === "hi" ? "hi" : "en") + '"]').checked =
    true;
  showMic(prefs.micGranted);
  recording = state.recording;
  showAuth(auth.auth);
});
