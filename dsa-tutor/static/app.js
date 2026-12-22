"use strict";

const STEPS = ["Understand", "My idea", "Brute force", "Pattern", "Optimal logic", "Dry run", "Code, piece by piece", "Full code"];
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
  $("model-button").textContent = status.ok ? status.model : "Model not ready";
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
  if (!$("settings").open) $("settings").showModal();
}

async function saveSettings() {
  try {
    await call("/settings", { method: "PUT", body: { model: $("model-select").value || null, thinking: $("thinking").checked } });
    $("settings").close();
    await checkStatus();
  } catch (error) { $("settings-problem").replaceChildren(errorBox(error)); }
}

function themeLabel() {
  $("theme-button").textContent = document.documentElement.dataset.theme === "dark" ? "Light mode" : "Dark mode";
}

// ---------- home ----------

async function showHome() {
  $("home").hidden = false;
  $("lesson").hidden = $("steps").hidden = true;
  document.title = "DSA Tutor";
  const problems = await getJson("/problems");
  $("recent").hidden = !problems.length;
  $("recent-list").replaceChildren(...problems.map((p) => {
    const item = document.createElement("li");
    const link = document.createElement("a");
    link.href = `#/problem/${p.id}`;
    link.textContent = p.title;
    const where = document.createElement("span");
    where.className = "muted";
    where.textContent = p.status === "ready" ? `Step ${p.current_stage}: ${STEPS[p.current_stage - 1]}` : p.status === "planning" ? "Preparing" : "Could not prepare";
    const remove = document.createElement("button");
    remove.className = "quiet";
    remove.textContent = "Delete";
    remove.setAttribute("aria-label", `Delete ${p.title}`);
    remove.onclick = () => {
      if (confirm(`Delete "${p.title}" and its lesson?`)) attempt(async () => { await call(`/problems/${p.id}`, { method: "DELETE" }); await showHome(); });
    };
    item.append(link, where, remove);
    return item;
  }));
}

// ---------- lesson ----------

function drawSteps() {
  const nav = $("steps");
  nav.hidden = false;
  nav.replaceChildren(...STEPS.map((name, index) => {
    const number = index + 1;
    const open = problem.status === "ready" && (number <= problem.max_stage || (number === 8 && problem.code_unlocked));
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
  $("verification").replaceChildren(...(problem.verification ? [verificationBox()] : []));
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function verificationBox() {
  const v = problem.verification, passed = v.status === "passed";
  const box = element("div", "", passed ? "passed" : "warning");
  box.append(element("strong", passed ? "Tests passed" : "Unverified"));
  const ran = v.tries ? `${plural(v.examples, "example")} from the problem gave the right answer. Both solutions agreed on ${plural(v.compared, "other input")}.` : "";
  if (v.reason) box.append(element("p", v.reason));
  if (passed) box.append(element("p", ran));
  if (v.case) {
    const list = element("dl");
    const row = (name, value) => { if (value !== null) list.append(element("dt", name), element("dd", value)); };
    for (const [name, value] of Object.entries(v.case.input)) row(name, JSON.stringify(value));
    row("Correct answer", v.case.expected);
    row("Optimal solution", v.case.optimal);
    row("Brute force", v.case.brute_force);
    box.append(list);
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
  $("home").hidden = true;
  problem = await getJson(`/problems/${id}`);
  if (mine !== view) return;
  $("lesson").hidden = false;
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
    <p class="muted">${again} This can take several minutes without a GPU. You can close this page and come back, as long as the app keeps running.</p>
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
  const ahead = problem.max_stage;
  $("next").hidden = stage === 8 && ahead === 8;
  $("next").textContent = stage === 8 ? `Go back to step ${ahead}` : "Next";
  $("show-code").hidden = stage === 8;
  setBusy(true);
  scrollTo(0, 0);
  $("stage-title").focus({ preventScroll: true });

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
  const [path, target] = stage === 8 ? ["goto", problem.max_stage] : ["next", stage];
  problem = await getJson(`/problems/${problem.id}/${path}`, { method: "POST", body: { stage: target } });
  await showStage();
});

$("show-code").onclick = () => attempt(async () => {
  problem = await getJson(`/problems/${problem.id}/show-code`, { method: "POST" });
  await showStage();
});

$("model-button").onclick = () => attempt(openSettings);
$("settings-save").onclick = saveSettings;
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

function route() {
  view++;
  request?.abort();
  const match = location.hash.match(/^#\/problem\/(\d+)$/);
  return attempt(() => (match ? showProblem(match[1]) : showHome()));
}

window.addEventListener("hashchange", route);
themeLabel();
route().then(checkStatus);
