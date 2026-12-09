"use strict";
const $ = (id) => document.getElementById(id);
const sessionId = location.pathname.split("/").pop();
const fragment = new URLSearchParams(location.hash.slice(1)).get("t");
let token = fragment || "";
try {
  if (fragment) localStorage.setItem("mm_token", fragment);
  else token = localStorage.getItem("mm_token") || "";
} catch {
  /* A session token in the URL still works when storage is disabled. */
}
if (fragment) history.replaceState(null, "", location.pathname);

let meeting,
  minutes,
  transcript,
  dirty = false,
  busy = false,
  toastTimer;
const icons = {
  summary: "M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h6",
  takeaways: "M8 5h13M8 12h13M8 19h13M3 5h.2M3 12h.2M3 19h.2",
  agenda: "M3 5h18v16H3zM3 10h18M7 2v6M17 2v6",
  other: "M12 3a9 8 0 1 1-4 15l-6 2 2-5a9 8 0 0 1 8-12Z",
  decisions: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M8 12l3 3 6-6",
  actions: "M3 3h18v18H3zM7 12l3 3 7-7",
  questions: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 9a3 3 0 1 1 4 3c-1 0-1 1-1 2M12 17h.1",
  people:
    "M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0M16 4a3.5 3.5 0 0 1 0 7m1 3a5 5 0 0 1 5 5v2",
  bin: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  pencil: "m4 16 13-13a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L8 20l-6 2zM15 5l4 4",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2",
  plus: "M12 4v16M4 12h16",
  close: "M6 6l12 12M18 6 6 18",
  eye: "M3 3l18 18M9 5a12 12 0 0 1 13 7l-3 4M6 6l-4 6a12 12 0 0 0 14 6M9 9a4 4 0 0 0 6 6",
  settings: "M3 6h18M3 18h18M7 3v6m9 6v6",
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", icons[name]);
  svg.append(path);
  return svg;
}
function el(tag, cls = "", ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  for (const item of children.flat()) if (item != null) node.append(item);
  return node;
}
function button(text, cls, onClick, glyph) {
  const b = el("button", cls, glyph ? icon(glyph) : text);
  b.type = "button";
  b.title = text;
  b.setAttribute("aria-label", text);
  b.onclick = onClick;
  return b;
}
function notify(text, error = false) {
  clearTimeout(toastTimer);
  const m = $("message");
  m.textContent = text;
  m.classList.toggle("error", error);
  m.hidden = !text;
  if (text)
    toastTimer = setTimeout(
      () => {
        m.hidden = true;
      },
      error ? 8500 : 3600,
    );
}
const request = async (path = "", method = "GET", body) => {
  const headers = { Authorization: "Bearer " + token };
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch("/sessions/" + encodeURIComponent(sessionId) + path, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 || (res.status === 404 && data.detail === "session not found")) {
      throw new Error(
        "Open this meeting from Recent recordings in the Meet Minute extension after signing in.",
      );
    }
    throw new Error(
      typeof data.detail === "string" ? data.detail : "Request failed (" + res.status + "). Try again.",
    );
  }
  return path === "/pdf" ? res : res.json();
};
async function execute(task, label) {
  if (busy) return;
  busy = true;
  const trigger = document.activeElement;
  $("workspace").inert = true;
  $("actions").inert = true;
  $("waiting").inert = true;
  $("dialog-error").textContent = "";
  $("confirm").disabled = true;
  if (label) notify(label);
  try {
    await task();
  } catch (error) {
    if ($("dialog").open) {
      $("dialog-error").textContent = error.message;
      notify("");
    } else notify(error.message, true);
  } finally {
    $("workspace").inert = false;
    $("actions").inert = false;
    $("waiting").inert = false;
    $("confirm").disabled = false;
    busy = false;
    if (trigger?.isConnected && trigger !== document.body) trigger.focus({ preventScroll: true });
  }
}
function changed(value = true) {
  dirty = value;
  $("save").hidden = !value;
}
window.addEventListener("beforeunload", (event) => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});
function grow(textarea) {
  textarea.style.height = "auto";
  textarea.style.height = textarea.scrollHeight + "px";
}
function resizeEditors() {
  document.querySelectorAll("#document textarea").forEach(grow);
}
function field(obj, key, label, placeholder = label) {
  const input = el("textarea");
  input.rows = 1;
  input.value = obj[key] || "";
  input.placeholder = placeholder;
  input.setAttribute("aria-label", label);
  input.oninput = () => {
    obj[key] = input.value;
    grow(input);
    changed();
  };
  return input;
}
function time(seconds) {
  return [Math.floor(seconds / 60), Math.floor(seconds % 60)]
    .map((v) => String(v).padStart(2, "0"))
    .join(":");
}
function dialog(title, nodes, label, apply) {
  $("dialog-heading").textContent = title;
  $("dialog-body").replaceChildren(...nodes);
  $("dialog-error").textContent = "";
  $("confirm").textContent = label;
  $("confirm").onclick = () =>
    execute(async () => {
      await apply();
      $("dialog").close();
    });
  $("dialog").showModal();
  $("dialog").scrollTop = 0;
}
$("cancel").onclick = $("dialog").querySelector(".close").onclick = () => {
  if (!busy) $("dialog").close();
};
$("dialog").oncancel = (e) => {
  if (busy) e.preventDefault();
};
function topic(id, title, add, label) {
  const section = el(
    "section",
    "topic",
    el("div", "topic-head", el("h2", "", title), add ? button(label, "icon-btn", add, "plus") : null),
  );
  section.id = id;
  return section;
}
function removeRow(items, i, paint, label) {
  return button(
    "Remove " + label,
    "icon-btn delete",
    () => {
      items.splice(i, 1);
      changed();
      paint();
    },
    "close",
  );
}
function cited(items, title, kind) {
  const list = el("div");
  function draw() {
    list.replaceChildren();
    if (!items.length) list.append(el("p", "empty", "Nothing recorded."));
    items.forEach((item, i) => {
      const refs = (item.lines || []).filter((n) => transcript.lines[n]);
      const ts = refs.length ? time(transcript.lines[Math.min(...refs)].start) : "";
      list.append(
        el(
          "div",
          "entry",
          kind === "decisions" ? el("span", "tick", "✓") : el("span", "bullet", "•"),
          field(item, "text", title + " " + (i + 1), "Write a point"),
          el("span", "ts", ts),
          removeRow(items, i, draw, "point " + (i + 1)),
        ),
      );
    });
    requestAnimationFrame(resizeEditors);
  }
  function add() {
    items.push({ text: "", lines: [] });
    changed();
    draw();
    list.querySelectorAll("textarea")[items.length - 1].focus();
  }
  draw();
  return { list, add };
}
function listTopic(id, title, items) {
  const { list, add } = cited(items, title, id);
  const node = topic(id, title, add, "Add to " + title);
  node.append(list);
  return node;
}
function agendaTopic(items) {
  const holder = el("div");
  function draw() {
    holder.replaceChildren();
    if (!items.length) holder.append(el("p", "empty", "No agenda items."));
    items.forEach((a, i) => {
      const { list, add } = cited((a.points ||= []), "Agenda point", "agenda");
      holder.append(
        el(
          "div",
          "agenda-name",
          field(a, "item", "Agenda topic " + (i + 1), "Agenda topic"),
          button("Add discussion point", "icon-btn", add, "plus"),
          removeRow(items, i, draw, "agenda topic " + (i + 1)),
        ),
        list,
      );
    });
    requestAnimationFrame(resizeEditors);
  }
  const node = topic(
    "agenda",
    "Agenda",
    () => {
      items.push({ item: "", points: [], discussed: true });
      changed();
      draw();
      holder.querySelectorAll(".agenda-name textarea")[items.length - 1].focus();
    },
    "Add agenda topic",
  );
  draw();
  node.append(holder);
  return node;
}
function actionTopic(items) {
  const rows = el("div");
  function draw() {
    rows.replaceChildren(
      el(
        "div",
        "cellrow labels",
        ["Task", "Owner", "Due"].map((s) => el("span", "", s)),
      ),
    );
    items.forEach((item, i) =>
      rows.append(
        el(
          "div",
          "cellrow",
          field(item, "task", "Task " + (i + 1), "Task"),
          field(item, "owner", "Owner " + (i + 1), "Owner"),
          field(item, "due", "Due " + (i + 1), "Due"),
          removeRow(items, i, draw, "task " + (i + 1)),
        ),
      ),
    );
    requestAnimationFrame(resizeEditors);
  }
  function add() {
    items.push({ task: "", owner: "", due: "", lines: [] });
    changed();
    draw();
    rows.lastChild.querySelector("textarea").focus();
  }
  const node = topic("tasks", "Action items", add, "Add an action item");
  draw();
  node.append(rows, button("+ Add action item", "link", add));
  return node;
}
function speakers() {
  return Array.from(new Set(transcript.lines.map((l) => l.speaker).filter(Boolean)));
}
async function save() {
  await request("/minutes", "PUT", minutes);
  changed(false);
}
function editNames(focusName) {
  const inputs = new Map();
  const nodes = speakers().map((name) => {
    const input = el("input");
    input.type = "text";
    input.value = name;
    input.maxLength = 60;
    inputs.set(name, input);
    const sample = transcript.lines.find((line) => line.speaker === name)?.text || "";
    return el("label", "rename", el("strong", "", name), input, el("small", "", sample.slice(0, 135)));
  });
  dialog(
    "Edit speaker names",
    [el("p", "", "Changes apply to the transcript and minutes. Identical names merge speakers."), ...nodes],
    "Apply names",
    async () => {
      const renames = Object.fromEntries(
        Array.from(inputs, ([name, input]) => [name, input.value.trim()]).filter(
          ([name, val]) => val && val !== name,
        ),
      );
      if (!Object.keys(renames).length) return;
      await save();
      const result = await request("/rename-speakers", "POST", { renames });
      transcript = result.transcript;
      if (result.minutes) minutes = result.minutes;
      paint();
      notify("Speaker names updated.");
    },
  );
  const first = inputs.get(focusName) || inputs.values().next().value;
  first?.focus();
  first?.select();
}
function showRemoved() {
  const boxes = [];
  const rows = minutes.removed.map((item) => {
    const a = Math.max(0, Math.min(item.from_line, item.to_line)),
      b = Math.max(item.from_line, item.to_line);
    const words = transcript.lines
      .slice(a, b + 1)
      .map((l) => l.speaker + ": " + l.text)
      .join("\n");
    const check = el("input");
    check.type = "checkbox";
    check.checked = !!item.restored;
    boxes.push(check);
    return el(
      "section",
      "passage",
      el("strong", "", String(item.category || "Removed").replaceAll("_", " ")),
      el("small", "", time(item.start) + " – " + time(item.end) + " · " + (item.reason || "")),
      el("blockquote", "", words),
      el("label", "check", check, "Show in full transcript"),
    );
  });
  dialog(
    "Removed passages",
    [
      el(
        "p",
        "",
        "These passages stay out of the minutes. Checked passages appear only if you include the full transcript.",
      ),
      ...rows,
    ],
    "Apply selection",
    async () => {
      boxes.forEach((box, i) => {
        minutes.removed[i].restored = box.checked;
      });
      changed();
      notify(
        $("include").checked
          ? "Selection updated."
          : "Select Include full transcript to export the checked passages.",
      );
    },
  );
}
function settings() {
  $("language").value = minutes.language || "en";
  languageState();
  $("include").checked = Boolean(minutes.includeTranscript);
  $("include").onchange = (e) => {
    minutes.includeTranscript = e.target.checked;
    changed();
  };
  const names = speakers();
  $("names").replaceChildren(
    ...names.map((name) => {
      const b = button("Edit " + name, "speaker", () => editNames(name));
      b.replaceChildren(el("span", "initial", name[0].toUpperCase()), el("span", "", name), icon("pencil"));
      return b;
    }),
  );
  if (!names.length) $("names").append(el("p", "empty", "No speakers identified."));
  $("edit-names").hidden = !names.length;
  $("edit-names").onclick = () => editNames();
  const n = minutes.removed.length;
  $("removed-heading").replaceChildren(icon("eye"), n + " passage" + (n === 1 ? "" : "s") + " removed");
  $("removed-copy").textContent = n
    ? "Check what was left out of the transcript."
    : "No passages were excluded.";
  $("check-removed").hidden = !n;
  $("check-removed").onclick = showRemoved;
}
const sections = [
  ["summary", "Summary", "summary"],
  ["takeaways", "Key takeaways", "takeaways"],
  ["decisions", "Decisions", "decisions"],
  ["tasks", "Action items", "actions"],
  ["agenda", "Agenda", "agenda"],
  ["other", "Other discussion", "other"],
  ["questions", "Open questions", "questions"],
];
function navigation() {
  const toc = $("toc");
  toc.replaceChildren();
  const rows = [
    ...sections,
    ["settings", "PDF settings", "settings"],
    ["speakers", "Speakers", "people", speakers().length],
    ["removed", "Removed", "bin", minutes.removed.length],
  ];
  rows.forEach(([id, title, glyph, count]) => {
    if (id === "settings") toc.append(el("hr"));
    const a = el("a", "nav-link", icon(glyph), title, count != null ? el("b", "", String(count)) : null);
    a.href = "#" + id;
    a.onclick = (event) => {
      event.preventDefault();
      if (id === "speakers" && count) {
        editNames();
        return;
      }
      if (id === "removed" && count) {
        showRemoved();
        return;
      }
      $(id).scrollIntoView({ block: "start" });
      if (id === "settings") $("language").focus({ preventScroll: true });
      highlight(id);
    };
    toc.append(a);
  });
  highlight("summary");
}
function highlight(id) {
  document
    .querySelectorAll("#toc a")
    .forEach((a) => a.setAttribute("aria-current", String(a.hash === "#" + id)));
}
window.addEventListener(
  "scroll",
  () => {
    if ($("workspace").hidden) return;
    const current = sections.filter(([id]) => $(id)?.getBoundingClientRect().top <= 160).at(-1);
    highlight(current?.[0] || "summary");
  },
  { passive: true },
);
function paint() {
  const d = minutes.draft,
    lines = transcript.lines;
  minutes.removed ||= [];
  $("waiting").hidden = true;
  $("workspace").hidden = false;
  $("actions").hidden = false;
  const meta = el("div", "meta");
  const date = new Date(meeting.startedAt);
  if (Number.isFinite(date.valueOf()))
    meta.append(
      el(
        "span",
        "",
        icon("agenda"),
        date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }),
      ),
    );
  const duration = lines.at(-1)?.end || Math.max(0, (Date.parse(meeting.stoppedAt) - date) / 1000);
  if (duration) meta.append(el("span", "", icon("clock"), Math.ceil(duration / 60) + " min"));
  const title = field(d, "title", "Meeting title", "Untitled meeting");
  const doc = $("document");
  doc.replaceChildren(
    meta,
    el(
      "div",
      "title",
      title,
      button("Edit title", "icon-btn", () => title.focus(), "pencil"),
    ),
    el("p", "manual", icon("pencil"), "Click any text to edit"),
    el("hr"),
  );
  if (speakers().some((n) => /^Speaker \d+$/.test(n))) {
    doc.append(
      el(
        "div",
        "notice",
        "Some speakers are unnamed. ",
        button("Edit names", "link", () => editNames()),
        meeting.hasCaptionNames === false
          ? " or turn on Meet captions before recording your next call."
          : " to correct them.",
      ),
    );
  }
  const summary = topic("summary", "Summary");
  summary.append(field(d, "summary", "Summary", "Write a summary"));
  const takeaways = listTopic("takeaways", "Key takeaways", (d.key_takeaways ||= []));
  const decisions = listTopic("decisions", "Decisions", (d.decisions ||= []));
  const tasks = actionTopic((d.action_items ||= []));
  const questions = listTopic("questions", "Open questions", (d.open_questions ||= []));
  const agenda = agendaTopic((d.agenda ||= [])),
    other = listTopic("other", "Other discussion", (d.other_discussion ||= []));
  doc.append(summary, takeaways, decisions, tasks, agenda, other, questions);
  settings();
  navigation();
  changed(false);
  requestAnimationFrame(resizeEditors);
  document.fonts?.ready.then(resizeEditors);
}
window.addEventListener("resize", resizeEditors);
function languageState() {
  const different = $("language").value !== (minutes?.language || "en");
  $("language-hint").hidden = !different;
  $("approve").disabled = different;
  $("approve").title = different ? "Regenerate in the selected language before downloading." : "";
}
$("language").onchange = languageState;
async function regenerate(language) {
  minutes = await request("/minutes", "POST", { minutesLanguage: language });
  if (!transcript) transcript = await request("/transcript");
  paint();
  notify("Your new draft is ready.");
}
$("regenerate").onclick = () =>
  dialog(
    "Regenerate minutes?",
    [
      el(
        "p",
        "",
        "A new draft in " +
        ($("language").value === "hi" ? "Hindi" : "English") +
        " will replace the current minutes, including your edits and transcript selections.",
      ),
    ],
    "Regenerate",
    async () => {
      notify("Writing your minutes…");
      await regenerate($("language").value);
    },
  );
$("save").onclick = () =>
  execute(async () => {
    await save();
    notify("Edits saved.");
  }, "Saving…");
$("approve").onclick = () =>
  execute(async () => {
    if ($("approve").disabled) return;
    await save();
    const result = await request("/pdf");
    const file = await result.blob();
    if (!file.size || !file.type.includes("pdf")) throw new Error("The PDF was not created. Try again.");
    const a = el("a");
    a.href = URL.createObjectURL(file);
    a.download =
      ((minutes.draft.title || "Minutes")
        .replace(/[^\p{Letter}\p{Number}\p{Mark} _-]/gu, "")
        .trim()
        .slice(0, 100) || "Minutes") + ".pdf";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    notify("Your PDF is ready.");
  }, "Saving edits and creating your PDF…");

$("delete-meeting").onclick = () =>
  dialog(
    "Delete this meeting?",
    [el("p", "", "The transcript and minutes are permanently deleted. This cannot be undone.")],
    "Delete permanently",
    async () => {
      await request("", "DELETE");
      changed(false);
      $("workspace").hidden = true;
      $("actions").hidden = true;
      waitView("Meeting deleted", "Its transcript and minutes were removed from our servers.");
    },
  );
function waitView(title, text, ...controls) {
  $("waiting").hidden = false;
  $("waiting").replaceChildren(el("h1", "", title), el("p", "", text), ...controls);
}
const progress = {
  recording: "Recording is still in progress. Stop it from the extension to review your minutes.",
  processing: "Finishing your audio upload…",
  transcribing: "Transcribing the conversation…",
  writing_minutes: "Writing a draft from your transcript…",
};
async function load() {
  try {
    meeting = await request();
    if (
      meeting.status === "minutes_ready" ||
      (meeting.status === "failed" && meeting.hasMinutes && meeting.hasTranscript)
    ) {
      [minutes, transcript] = await Promise.all([request("/minutes"), request("/transcript")]);
      paint();
      if (meeting.status === "failed") notify("Regeneration failed. Showing your previous draft.", true);
      return;
    }
    if (["failed", "transcribed", "audio_saved"].includes(meeting.status)) {
      const error =
        meeting.error ||
        (meeting.hasTranscript
          ? "Your transcript is ready. Check the Gemini configuration and generate your minutes."
          : "Check the transcription service configuration before retrying.");
      if (meeting.hasTranscript) {
        const lang = $("language").cloneNode(true);
        lang.id = "retry-language";
        lang.setAttribute("aria-label", "Minutes language");
        lang.value = meeting.minutesLanguage || "en";
        waitView(
          "Finish your minutes",
          error,
          lang,
          button("Generate minutes", "btn", () =>
            execute(() => regenerate(lang.value), "Writing your minutes…"),
          ),
        );
      } else if (meeting.hasAudio) {
        waitView(
          "Transcription needs attention",
          error,
          button("Try again", "btn", () =>
            execute(async () => {
              await request("/transcribe", "POST");
              waitView("Trying again", "Transcribing the recording…");
              setTimeout(load, 2000);
            }),
          ),
        );
      } else waitView("Recording unavailable", "No audio or transcript remains for this meeting.");
      return;
    }
    waitView("Preparing your minutes", progress[meeting.status] || "Checking the recording…");
    setTimeout(load, 2500);
  } catch (error) {
    waitView("Couldn’t open this meeting", error.message, button("Try again", "btn", load));
  }
}
load();
