"use strict";

const STEPS = ["Understand", "My idea", "Brute force", "Pattern", "Optimal logic", "Dry run", "Code pieces", "Full code", "Recall"];
const $ = (id) => document.getElementById(id);

let problem = null;    // the open problem
let stage = 1;
let view = 0;          // goes up on every navigation, so late replies are ignored
let request = null;    // AbortController of the running stream
let status = null;

// ---------- server ----------

class AppError extends Error {
  constructor(message, fix) { super(message); this.fix = fix; }
}

async function call(path, { method = "GET", body, signal } = {}) {
  let response;
  try {
    response = await fetch("/api" + path, {
      method, signal, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new AppError("DSA Tutor is not running.", "Start it again with the start script, then reload this page.");
  }
  if (response.ok) return response;
  const data = await response.json().catch(() => ({}));
  const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(". ") : data.detail;
  throw new AppError(detail || `The request failed (${response.status}).`, data.fix);
}

const getJson = async (path, options) => (await call(path, options)).json();

// Reads a streamed reply and calls onText with all the text so far.
async function streamText(path, body, onText) {
  request?.abort();
  const controller = request = new AbortController();
  const response = await call(path, { method: "POST", body, signal: controller.signal });
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "", text = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) throw new AppError("The reply stopped early.", "Try again.");
    buffer += value;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) {
      const event = JSON.parse(line);
      if (event.error) throw new AppError(event.error, event.fix);
      if (event.done) return text;
      text += event.text;
      onText(text);
    }
  }
}

// ---------- messages ----------

function errorBox(error, retry) {
  const box = document.createElement("div");
  box.className = "error";
  const title = document.createElement("strong");
  title.textContent = error.message;
  box.append(title);
  if (error.fix) box.append(fixText(error.fix));
  if (retry) {
    const button = document.createElement("button");
    button.textContent = "Try again";
    button.onclick = retry;
    box.append(button);
  }
  return box;
}

// Fixes are plain text. A paragraph that is a command gets a code box.
function fixText(fix) {
  const parts = document.createElement("div");
  for (const part of fix.split("\n\n")) {
    const command = /^ollama \S/.test(part);
    const node = document.createElement(command ? "div" : "p");
    if (command) node.innerHTML = codeBlock(part); else node.textContent = part;
    parts.append(node);
  }
  return parts;
}

function notice(error, retry) {
  $("notice").replaceChildren(...(error ? [errorBox(error, retry)] : []));
  $("notice").hidden = !error;
}

// Runs an action, shows its error, and ignores streams that were cancelled on purpose.
async function attempt(action) {
  try { notice(null); await action(); } catch (error) {
    if (error.name !== "AbortError") { console.error(error); notice(error); }
  }
}

// ---------- status and settings ----------

async function refreshStatus() {
  status = await getJson("/status");
  $("model-button").textContent = !status.ok ? "Model not ready"
    : status.gemini.reachable === false ? `${status.active} (offline)` : status.active;
  $("model-button").classList.toggle("bad", !status.ok);
  return status;
}

async function checkStatus() {
  try {
    await refreshStatus();
    if (status.ok) notice(null); else notice(new AppError(status.error, status.fix), checkStatus);
  } catch (error) { notice(error, checkStatus); }
}

async function openSettings() {
  await refreshStatus();
  $("settings-problem").replaceChildren(...(status.ok ? [] : [errorBox(new AppError(status.error, status.fix))]));
  $("model-select").replaceChildren(...status.models.map((m) =>
    new Option(`${m.name} (${(m.size / 1e9).toFixed(1)} GB)`, m.name, false, m.name === status.model)));
  $("model-select").disabled = !status.models.length;
  $("thinking").checked = status.thinking;
  $("backup-problem").replaceChildren(...(status.backup_error ? [errorBox(new AppError(status.backup_error, status.backup_fix))] : []));
  const gemini = status.gemini;
  $("gemini-on").checked = gemini.on;
  $("gemini-options").hidden = !gemini.on;
  $("gemini-model").replaceChildren(...[...new Set([gemini.model, ...gemini.models])].map((name) => new Option(name)));
  $("gemini-key").value = "";
  $("gemini-key").placeholder = gemini.key_saved ? "Saved. Paste a new key to replace it" : "Paste your Google API key";
  $("gemini-key-status").textContent = gemini.key_saved ? "Your key is saved in the data folder on this computer."
    : "Copy it from aistudio.google.com/apikey. It is saved on this computer and sent only to Google.";
  $("gemini-key-remove").hidden = !gemini.key_saved;
  if (!$("settings").open) $("settings").showModal();
}

async function saveSettings() {
  try {
    const key = $("gemini-key").value.trim();
    await call("/settings", { method: "PUT", body: {
      model: $("model-select").value || null, thinking: $("thinking").checked, gemini: $("gemini-on").checked,
      gemini_model: $("gemini-model").value, ...(key && $("gemini-on").checked ? { gemini_key: key } : {}) } });
    $("settings").close();
    await checkStatus();
  } catch (error) { $("settings-problem").replaceChildren(errorBox(error)); }
}

async function removeKey() {
  try {
    await call("/settings", { method: "PUT", body: { gemini_key: "", gemini: false } });
    await openSettings();
  } catch (error) { $("settings-problem").replaceChildren(errorBox(error)); }
}

function themeLabel() {
  $("theme-button").textContent = document.documentElement.dataset.theme === "dark" ? "Light mode" : "Dark mode";
}

// ---------- home ----------

const OUTCOMES = { myself: "Solved myself", hints: "Needed hints", viewed: "Only viewed the code" };

function showOnly(name) {
  for (const id of ["home", "history", "lesson"]) $(id).hidden = id !== name;
  if (name !== "lesson") $("steps").hidden = true;
}

function when(date) {
  // Compare calendar days, not hours.
  const [y, m, d] = date.split("-").map(Number), now = new Date();
  const days = Math.round((Date.UTC(y, m - 1, d) - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
  return days <= 0 ? "Retry due" : days === 1 ? "Retry tomorrow" : `Retry in ${days} days`;
}

function problemRow(p, refresh) {
  const item = element("li");
  const main = element("div");
  const link = element("a", p.title);
  link.href = `#/problem/${p.id}`;
  const facts = [];
  if (p.status !== "ready") facts.push(p.status === "planning" ? "Preparing" : "Could not prepare");
  else facts.push(OUTCOMES[p.outcome] || `Step ${p.current_stage}: ${STEPS[p.current_stage - 1]}`);
  if (p.pattern) facts.push(p.pattern);
  if (p.due_on) facts.push(when(p.due_on));
  else if (p.outcome) facts.push("All retries done");
  main.append(link, element("p", facts.join(", "), "muted"));
  const remove = element("button", "Delete", "quiet");
  remove.setAttribute("aria-label", `Delete ${p.title}`);
  remove.onclick = () => {
    if (confirm(`Delete "${p.title}", its lesson and your notes?`)) attempt(async () => { await call(`/problems/${p.id}`, { method: "DELETE" }); await refresh(); });
  };
  item.append(main, remove);
  return item;
}

async function showHome() {
  const mine = view;
  showOnly("home");
  document.title = "DSA Tutor";
  const [problems, progress] = await Promise.all([getJson("/problems"), getJson("/progress")]);
  if (mine !== view) return;
  $("due").hidden = !progress.due.length;
  $("due-list").replaceChildren(...progress.due.map((d) => {
    const item = element("li");
    const main = element("div");
    main.append(element("strong", d.title), element("p", d.days_late ? `${plural(d.days_late, "day")} late` : "Due today", "muted"));
    const start = element("button", "Start retry");
    start.setAttribute("aria-label", `Start retry of ${d.title}`);
    start.onclick = () => attempt(async () => {
      await call(`/problems/${d.id}/recall/start`, { method: "POST" });
      location.hash = `#/problem/${d.id}`;
    });
    item.append(main, start);
    return item;
  }));
  // A due problem's pattern would give the answer away on this page.
  const dueIds = new Set(progress.due.map((d) => d.id));
  $("recent").hidden = !problems.length;
  $("recent-list").replaceChildren(...problems.slice(0, 5).map((p) => problemRow(dueIds.has(p.id) ? { ...p, pattern: null } : p, showHome)));
}

async function showHistory() {
  const mine = view;
  showOnly("history");
  document.title = "History | DSA Tutor";
  const progress = await getJson("/progress");
  if (mine !== view) return;
  const chosen = $("pattern").value;
  $("pattern").replaceChildren(new Option("All patterns", ""), ...progress.patterns.map((p) => new Option(p, p, false, p === chosen)));
  $("weakest").hidden = !progress.weakest.length;
  $("weakest-rows").replaceChildren(...progress.weakest.slice(0, 5).map((g) => {
    const row = element("tr");
    row.append(element("td", g.pattern), element("td", `${g.myself} of ${g.total}`), element("td", String(g.hints)), element("td", String(g.viewed)));
    return row;
  }));
  await filterHistory();
}

let searchNumber = 0;
async function filterHistory() {
  const mine = view, number = ++searchNumber;
  const query = new URLSearchParams({ search: $("search").value, pattern: $("pattern").value });
  const problems = await getJson(`/problems?${query}`);
  if (mine !== view || number !== searchNumber) return;
  $("history-list").replaceChildren(...problems.map((p) => problemRow(p, showHistory)));
  $("history-empty").hidden = problems.length > 0;
  $("history-empty").textContent = $("search").value || $("pattern").value ? "No problem matches. Change the search or the pattern." : "No problems yet. Paste one on the home page to start.";
}

// ---------- lesson ----------

function drawSteps() {
  const nav = $("steps");
  nav.hidden = false;
  nav.replaceChildren(...STEPS.map((name, index) => {
    const number = index + 1;
    const open = problem.status === "ready" && (number <= problem.max_stage || (number >= 8 && (problem.code_unlocked || problem.max_stage === 8)));
    const button = document.createElement("button");
    button.innerHTML = `<i></i><span>${number}. ${name}</span>`;
    button.disabled = !open;
    button.classList.toggle("done", number < problem.max_stage);
    if (open && number === stage) button.setAttribute("aria-current", "step");
    button.onclick = () => attempt(async () => {
      problem = await getJson(`/problems/${problem.id}/goto`, { method: "POST", body: { stage: number } });
      await showStage();
    });
    return button;
  }));
}

function drawProblem() {
  $("problem-title").textContent = problem.title;
  document.title = `${problem.title} | DSA Tutor`;
  $("problem-text").textContent = problem.statement;
  if (!notesDirty) $("notes").value = problem.notes;
  $("notes-status").textContent = "";
  $("verification").replaceChildren(...(problem.verification ? [verificationBox()] : []));
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function factList(rows) {
  const list = element("dl");
  for (const [name, value] of rows) list.append(element("dt", name), element("dd", value));
  return list;
}

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function verificationBox() {
  const v = problem.verification, passed = v.status === "passed";
  const box = element("div", "", passed ? "passed" : "warning");
  box.append(element("strong", passed ? "Tests passed" : "Unverified"));
  const ran = v.tries ? `${plural(v.examples, "example")} from the problem gave the right answer. The lesson's brute-force and optimal solutions agreed on ${plural(v.compared, "other input")}.` : "";
  if (v.reason) box.append(element("p", v.reason));
  if (passed) box.append(element("p", ran));
  if (v.case) {
    const rows = Object.entries(v.case.input).map(([name, value]) => [name, JSON.stringify(value)]);
    if (v.case.expected !== null) rows.push(["Correct answer", v.case.expected]);
    box.append(factList([...rows, ["Optimal solution", v.case.optimal], ["Brute force", v.case.brute_force]]));
  }
  for (const note of v.notes) box.append(element("p", note));
  if (!passed) {
    if (v.tries > 1) box.append(element("p", `The model tried ${v.tries} times.`));
    if (ran) box.append(element("p", ran));
    const again = element("button", "Prepare again");
    again.onclick = () => {
      if (confirm("Prepare this lesson again? The current steps and questions will be replaced.")) attempt(() => prepareAgain(problem.id));
    };
    box.append(again);
  }
  return box;
}

async function prepareAgain(id) {
  await call(`/problems/${id}/retry`, { method: "POST" });
  request?.abort();
  view++;
  await showProblem(id);
}

async function showProblem(id) {
  const mine = view;
  problem = await getJson(`/problems/${id}`);
  if (mine !== view) return;
  showOnly("lesson");
  drawProblem();
  stage = problem.current_stage;
  drawSteps();
  $("stage").hidden = problem.status !== "ready";
  $("planning").hidden = problem.status === "ready";
  if (problem.status === "ready") return showStage();
  if (problem.status === "failed") {
    const [message, ...fix] = problem.error.split("\n\n");
    return $("planning").replaceChildren(errorBox(new AppError(message, fix.join("\n\n")), () => attempt(() => prepareAgain(id))));
  }
  drawPlanning();
  setTimeout(() => { if (mine === view) attempt(() => showProblem(id)); }, 1500);
}

function drawPlanning() {
  const p = problem.progress || { label: "Preparing", attempt: 1, characters: 0 };
  const again = p.attempt > 1 ? ` The last reply had a mistake, so this is try ${p.attempt}.` : "";
  $("planning").innerHTML = `<h2>Preparing your lesson</h2><p class="working">${escapeHtml(p.label)}${p.characters ? `, ${p.characters} characters so far` : ""}</p>
    <p class="muted">${again} ${problem.model.startsWith("gemini-") ? "Gemini is preparing it." : "This can take several minutes without a dedicated graphics card."} You can close this page and come back, as long as the app keeps running.</p>
    <p>While you wait, think about how you would solve it. You will be asked in step 2.</p>`;
}

function setBusy(busy) {
  for (const id of ["next", "simplify", "ask-button"]) $(id).disabled = busy;
  $("content").setAttribute("aria-busy", busy);
}

// Draws streamed text at most once per frame.
function painter(node) {
  let latest = null;
  return (text) => {
    if (latest === null) requestAnimationFrame(() => { if (latest !== null) node.innerHTML = renderMarkdown(latest); latest = null; });
    latest = text;
  };
}

function addMessage(question, answer) {
  const box = document.createElement("section");
  box.className = "reply";
  const ask = document.createElement("p");
  ask.className = "question";
  ask.textContent = question;
  const body = document.createElement("div");
  body.className = "prose";
  if (answer) body.innerHTML = renderMarkdown(answer); else body.innerHTML = '<p class="working">Thinking</p>';
  box.append(ask, body);
  $("thread").append(box);
  return { box, body };
}

async function showStage() {
  request?.abort();
  const mine = ++view;
  stage = problem.current_stage;
  drawSteps();
  $("stage-title").textContent = `${stage}. ${STEPS[stage - 1]}`;
  $("thread").replaceChildren();
  $("code-check").replaceChildren(...(stage === 8 ? [verificationBox()] : []));
  $("content").innerHTML = '<p class="working">Writing this step</p>';
  $("ask-form").reset();
  $("ask-label").textContent = stage === 2 ? "How would you solve it?" : "Ask a question about this step";
  $("ask-button").textContent = stage === 2 ? "Review my idea" : "Ask";
  const jumped = stage === 8 && problem.max_stage < 8;  // came here with "Show full code now"
  $("back").hidden = !jumped;
  $("back").textContent = `Go back to step ${problem.max_stage}`;
  $("next").textContent = stage === 8 ? "Write it from memory" : "Next";
  $("next").classList.add("primary");
  $("show-code").hidden = stage >= 8;
  $("simplify").hidden = $("ask-form").hidden = $("content").hidden = stage === 9;
  $("recall").hidden = stage !== 9;
  setBusy(true);
  scrollTo(0, 0);
  $("stage-title").focus({ preventScroll: true });

  if (stage === 9) {
    const state = await getJson(`/problems/${problem.id}/recall`);
    if (mine !== view) return;
    setBusy(false);
    drawRecall(state, true);
    return;
  }
  const saved = await getJson(`/problems/${problem.id}/stages/${stage}`);
  if (mine !== view) return;
  if (saved.content) $("content").innerHTML = renderMarkdown(saved.content);
  else if (!(await teach(mine))) return;
  saved.messages.forEach((m) => addMessage(m.question, m.answer));
  setBusy(false);
}

async function teach(mine) {
  const paint = painter($("content"));
  try {
    const text = await streamText(`/problems/${problem.id}/stages/${stage}/teach`, undefined, (t) => { if (mine === view) paint(t); });
    if (mine !== view) return false;
    paint(text);
    return true;
  } catch (error) {
    if (error.name === "AbortError" || mine !== view) return false;
    // Wait one frame so a pending repaint cannot cover the error.
    requestAnimationFrame(() => { if (mine === view) $("content").append(errorBox(error, () => attempt(showStage))); });
    return false;
  }
}

async function followUp(path, question, body) {
  const mine = view;
  setBusy(true);
  const { box, body: answer } = addMessage(question);
  const paint = painter(answer);
  box.scrollIntoView({ block: "nearest" });
  try {
    paint(await streamText(`/problems/${problem.id}${path}`, body, (t) => { if (mine === view) paint(t); }));
    return true;
  } catch (error) {
    if (error.name === "AbortError" || mine !== view) return false;
    requestAnimationFrame(() => answer.replaceChildren(errorBox(error)));
    return false;
  } finally { if (mine === view) setBusy(false); }
}

// ---------- step 9: recall ----------

let recall = null, draftDirty = false, draftTimer = 0;

function drawRecall(state, first) {
  recall = state;
  if (first) { $("editor").value = state.code; colourEditor(); state.messages.forEach((m) => addMessage(m.question, m.answer)); }
  $("recall-intro").textContent = state.active
    ? "The solution is hidden. Rewrite it from memory, then run the tests. Hints, feedback on failing code, and opening steps 3 to 8 all count as needing hints."
    : "You finished this one. Start again to practise with an empty editor.";
  $("hints").replaceChildren(...state.hints.map((h) => element("li", h)));
  $("hint").disabled = !state.more_hints || !state.active;
  $("restart").hidden = !state.result && state.active;
  $("feedback").disabled = !state.result || Boolean(state.result.error);
  $("next").textContent = state.active ? "Skip for now" : "Finish";
  $("next").classList.toggle("primary", !state.active);
  drawResult(state);
}

function drawResult({ result, active, outcome, due_on }) {
  if (!result) return $("run-result").replaceChildren();
  const box = element("div", "", result.status === "passed" ? "passed" : "warning");
  const title = { passed: "All tests passed", failed: "Not right yet", unclear: "The app cannot judge this" }[result.status];
  box.append(element("strong", title));
  if (result.error) box.append(element("p", result.error));
  else box.append(element("p", `${result.passed} of ${plural(result.total, "test")} passed.`));
  if (result.case) {
    const rows = Object.entries(result.case.input).map(([name, value]) => [name, JSON.stringify(value)]);
    rows.push(["Known answer", result.case.expected], ["Your answer", result.case.got]);
    if (result.case.printed) rows.push(["Printed", result.case.printed]);
    box.append(factList(rows));
    if (result.case.note) box.append(element("p", result.case.note));
  }
  if (result.status === "unclear" && active) {
    box.append(element("p", "This problem can have several right answers, or there was no trusted answer to compare with. Check it yourself."));
    const accept = element("button", "My answer is right");
    accept.onclick = () => attempt(async () => drawRecall(await getJson(`/problems/${problem.id}/recall/accept`, { method: "POST" })));
    box.append(accept);
  }
  if (!active) box.append(element("p", `Saved as "${OUTCOMES[outcome]}". ${due_on ? when(due_on) + "." : "All retries are done."}`));
  $("run-result").replaceChildren(box);
}

function colourEditor() {
  // The final newline keeps the coloured layer as tall as the text.
  $("editor-colours").innerHTML = highlightPython($("editor").value) + "\n";
  const layer = $("editor-colours").parentElement;
  layer.scrollTop = $("editor").scrollTop;
  layer.scrollLeft = $("editor").scrollLeft;
}

async function saveDraft() {
  clearTimeout(draftTimer);
  if (!draftDirty) return;
  draftDirty = false;
  await call(`/problems/${problem.id}/recall/draft`, { method: "PUT", body: { code: $("editor").value } });
}

$("editor").oninput = () => {
  colourEditor();
  draftDirty = true;
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => attempt(saveDraft), 800);
};
$("editor").onscroll = colourEditor;

// insertText keeps the browser's undo history working.
const insert = (text) => document.execCommand("insertText", false, text);
let tabLeaves = false;
$("editor").onkeydown = (event) => {
  const editor = $("editor"), { selectionStart: start, selectionEnd: end, value } = editor;
  const lineStart = value.lastIndexOf("\n", start - 1) + 1;
  if (event.key === "Escape") { tabLeaves = true; return; }
  if (event.key === "Tab" && !tabLeaves) {
    event.preventDefault();
    if (event.shiftKey || value.slice(start, end).includes("\n")) {
      const block = value.slice(lineStart, end);
      const changed = event.shiftKey ? block.replace(/^ {1,4}/gm, "") : block.replace(/^(?=.)/gm, "    ");
      if (changed === block) return;
      editor.setSelectionRange(lineStart, end);
      if (changed) insert(changed); else document.execCommand("delete");
      const newEnd = lineStart + changed.length;
      editor.setSelectionRange(start === end ? newEnd : lineStart, newEnd);
    } else insert(" ".repeat(4 - ((start - lineStart) % 4)));
  } else if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    $("run").click();
  } else if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    const line = value.slice(lineStart, start);
    insert("\n" + line.match(/^ */)[0] + (/:\s*(#.*)?$/.test(line) ? "    " : ""));
  }
  if (event.key !== "Shift") tabLeaves = false;
};

$("run").onclick = () => attempt(async () => {
  const mine = view;
  clearTimeout(draftTimer);
  draftDirty = false;
  $("run").disabled = true;
  $("run-result").innerHTML = '<p class="working">Running</p>';
  try {
    const state = await getJson(`/problems/${problem.id}/recall/run`, { method: "POST", body: { code: $("editor").value } });
    if (mine === view) drawRecall(state);
  } catch (error) { $("run-result").replaceChildren(); throw error; } finally { $("run").disabled = false; }
});

$("hint").onclick = () => attempt(async () => drawRecall(await getJson(`/problems/${problem.id}/recall/hint`, { method: "POST" })));

$("feedback").onclick = async () => {
  $("feedback").disabled = true;
  await followUp("/recall/feedback", "Feedback on my code");
  $("feedback").disabled = false;
};

$("restart").onclick = () => attempt(async () => {
  if (!confirm("Clear the editor and start again?")) return;
  clearTimeout(draftTimer);
  draftDirty = false;
  request?.abort();
  $("thread").replaceChildren();
  drawRecall(await getJson(`/problems/${problem.id}/recall/start`, { method: "POST" }), true);
  $("editor").focus();
});

// ---------- notes ----------

let notesDirty = false, notesTimer = 0;

async function saveNotes() {
  clearTimeout(notesTimer);
  if (!notesDirty) return;
  notesDirty = false;
  try {
    await call(`/problems/${problem.id}/notes`, { method: "PUT", body: { notes: $("notes").value } });
    $("notes-status").textContent = "Saved";
  } catch (error) {
    notesDirty = true;
    $("notes-status").textContent = "Not saved. " + error.message;
  }
}

$("notes").oninput = () => {
  notesDirty = true;
  $("notes-status").textContent = "";
  clearTimeout(notesTimer);
  notesTimer = setTimeout(saveNotes, 800);
};

$("filters").onsubmit = (event) => event.preventDefault();
let filterTimer = 0;
$("search").oninput = () => { clearTimeout(filterTimer); filterTimer = setTimeout(() => attempt(filterHistory), 200); };
$("pattern").onchange = () => attempt(filterHistory);

// ---------- events ----------

$("new-form").onsubmit = (event) => {
  event.preventDefault();
  const button = event.submitter || event.target.querySelector("button");
  button.disabled = true;
  attempt(async () => {
    const created = await getJson("/problems", { method: "POST", body: { statement: $("statement").value } });
    event.target.reset();
    location.hash = `#/problem/${created.id}`;
  }).finally(() => { button.disabled = false; });
};

$("ask-form").onsubmit = async (event) => {
  event.preventDefault();
  const text = $("question").value.trim();
  if (!text || $("ask-button").disabled) return;
  const path = stage === 2 ? "/idea" : `/stages/${stage}/ask`;
  if (await followUp(path, text, { text })) $("question").value = "";
};

$("question").onkeydown = (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); $("ask-form").requestSubmit(); }
};

$("simplify").onclick = () => followUp(`/stages/${stage}/simplify`, "Explain more simply");

$("next").onclick = () => attempt(async () => {
  if (stage === 9) { await saveDraft(); location.hash = "#/"; return; }
  problem = await getJson(`/problems/${problem.id}/next`, { method: "POST", body: { stage } });
  await showStage();
});

$("back").onclick = () => attempt(async () => {
  problem = await getJson(`/problems/${problem.id}/goto`, { method: "POST", body: { stage: problem.max_stage } });
  await showStage();
});

$("show-code").onclick = () => attempt(async () => {
  problem = await getJson(`/problems/${problem.id}/show-code`, { method: "POST" });
  await showStage();
});

$("model-button").onclick = () => attempt(openSettings);
$("settings-save").onclick = saveSettings;
$("gemini-on").onchange = () => { $("gemini-options").hidden = !$("gemini-on").checked; };
$("gemini-key-remove").onclick = removeKey;
$("settings-close").onclick = () => $("settings").close();
$("theme-button").onclick = () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
  themeLabel();
};

document.addEventListener("click", async (event) => {
  if (!event.target.matches(".copy")) return;
  const button = event.target;
  try {
    await navigator.clipboard.writeText(button.parentElement.querySelector("code").textContent);
    button.textContent = "Copied";
  } catch { button.textContent = "Copy failed"; }
  setTimeout(() => { button.textContent = "Copy"; }, 1500);
});

async function route() {
  // Save before `problem` changes. Errors must not block the navigation.
  if (problem) { await saveNotes(); await saveDraft().catch(() => {}); }
  notesDirty = false;
  view++;
  request?.abort();
  const match = location.hash.match(/^#\/problem\/(\d+)$/);
  return attempt(() => (match ? showProblem(match[1]) : location.hash === "#/history" ? showHistory() : showHome()));
}

window.addEventListener("hashchange", route);
// Closing the page: keepalive lets the last save finish.
window.addEventListener("pagehide", () => {
  if (!problem) return;
  const put = (path, body) => fetch(`/api/problems/${problem.id}/${path}`, { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (notesDirty) put("notes", { notes: $("notes").value });
  if (draftDirty) put("recall/draft", { code: $("editor").value });
});
themeLabel();
route().then(checkStatus);
