import { mountChat } from './chat-panel.js';
// CloudForge review console. Plain ES modules, no build step.
// Talks to the same-origin API with the X-API-Key header.

const $ = (sel, root = document) => root.querySelector(sel);

// ------------------------------------------------------------------ storage
const store = {
  get(key) { try { return localStorage.getItem(`cloudforge.${key}`); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(`cloudforge.${key}`, value); } catch { /* private mode */ } },
};

// Older chat revisions stored the internal context prompt as their request label.
function requestLabel(text) {
  if (text?.startsWith('Generate a complete revised infrastructure template using this conversation.')) {
    try { return JSON.parse(text.slice(text.indexOf('\n') + 1)).latest_request || text; }
    catch { /* Legacy or malformed record: preserve the original. */ }
  }
  return text;
}

// ---------------------------------------------------------------- vocabulary
const STATUS = {
  PENDING_REVIEW:    { label: "Ready to plan",   tone: "info" },
  VALIDATION_FAILED: { label: "Failed checks",   tone: "bad" },
  PLANNING:          { label: "Planning",        tone: "info", busy: true },
  PLANNED:           { label: "Plan ready",      tone: "warn" },
  PLAN_FAILED:       { label: "Plan failed",     tone: "bad" },
  APPROVED:          { label: "Approved",        tone: "info" },
  REJECTED:          { label: "Rejected",        tone: "muted" },
  DEPLOYING:         { label: "Deploying",       tone: "info", busy: true },
  DEPLOYED:          { label: "Deployed",        tone: "good" },
  DEPLOY_FAILED:     { label: "Deploy failed",   tone: "bad" },
  DESTROYING:        { label: "Destroying",      tone: "info", busy: true },
  DESTROYED:         { label: "Destroyed",       tone: "muted" },
  DESTROY_FAILED:    { label: "Destroy failed",  tone: "bad" },
};
const FILTERS = {
  all: null,
  waiting: ["PENDING_REVIEW", "PLANNED", "APPROVED"],
  running: ["PLANNING", "DEPLOYING", "DESTROYING"],
  live: ["DEPLOYED"],
  failed: ["VALIDATION_FAILED", "PLAN_FAILED", "DEPLOY_FAILED", "DESTROY_FAILED"],
  closed: ["REJECTED", "DESTROYED"],
};
const EVENTS = {
  generated: "Generated", plan_started: "Plan started", planned: "Plan ready",
  plan_failed: "Plan failed", approved: "Approved", rejected: "Rejected",
  deploy_started: "Deploy started", deployed: "Deployed", deploy_failed: "Deploy failed",
  destroy_started: "Destroy started", destroyed: "Destroyed", destroy_failed: "Destroy failed",
  recovered: "Marked failed after a server restart",
};
const TYPE_LABEL = { terraform: "Terraform", cloudformation: "CloudFormation" };
const SUGGESTIONS = [
  "Private S3 bucket for application logs, versioned",
  "Python Lambda function with a least-privilege role",
  "Small private Postgres database for a dev environment",
  "SQS queue with a dead-letter queue",
  "VPC with public and private subnets in two zones",
];

// --------------------------------------------------------------------- utils
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "html") el.innerHTML = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function ago(iso) {
  if (!iso) return "";
  const then = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  const s = Math.max(0, (Date.now() - then.getTime()) / 1000);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return then.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
const fullTime = (iso) => new Date(iso).toLocaleString();

function toast(message, bad = false) {
  const el = h("div", { class: `toast${bad ? " bad" : ""}` }, message);
  $("#toasts").append(el);
  setTimeout(() => el.remove(), bad ? 7000 : 3500);
}

async function copy(text, what = "Copied") {
  try { await navigator.clipboard.writeText(text); toast(what); }
  catch { toast("Couldn't copy. Select the text and copy it manually.", true); }
}

// ----------------------------------------------------------------------- API
class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function api(path, { method = "GET", body } = {}) {
  const headers = { "X-API-Key": store.get("apiKey") || "" };
  if (body) headers["Content-Type"] = "application/json";
  let res;
  try {
    res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  } catch {
    throw new ApiError(0, "Can't reach the CloudForge server. Is it running?");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = data.detail;
    if (Array.isArray(msg)) msg = msg.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ");
    if (res.status === 401 || res.status === 503 && /API_KEY/.test(msg || "")) askForKey(msg);
    throw new ApiError(res.status, msg || `Request failed (${res.status})`);
  }
  return data;
}

// --------------------------------------------------------------- highlighter
const HCL = /(#[^\n]*|\/\/[^\n]*)|("(?:[^"\\\n]|\\.)*")|\b(resource|data|provider|terraform|output|variable|locals|module|dynamic|for_each|count|depends_on|true|false|null)\b|\b(\d+(?:\.\d+)?)\b|^([ \t]*)([A-Za-z_][\w-]*)(?=[ \t]*=)/gm;
const YAML = /(#[^\n]*)|("(?:[^"\\\n]|\\.)*"|'[^'\n]*')|(![A-Za-z]+)|\b(true|false|null)\b|^([ \t]*(?:- )?)([A-Za-z_][\w.:-]*)(?=:(?:\s|$))|\b(\d+(?:\.\d+)?)\b/gm;

function highlight(code, type) {
  let out = "", last = 0;
  const re = type === "terraform" ? HCL : YAML;
  re.lastIndex = 0;
  for (const m of code.matchAll(re)) {
    out += esc(code.slice(last, m.index));
    if (type === "terraform") {
      const [, com, str, kw, num, indent, key] = m;
      if (com) out += `<span class="tk-c">${esc(com)}</span>`;
      else if (str) out += `<span class="tk-s">${esc(str)}</span>`;
      else if (kw) out += `<span class="tk-w">${esc(kw)}</span>`;
      else if (num) out += `<span class="tk-n">${esc(num)}</span>`;
      else if (key) out += `${esc(indent)}<span class="tk-k">${esc(key)}</span>`;
    } else {
      const [, com, str, tag, lit, indent, key, num] = m;
      if (com) out += `<span class="tk-c">${esc(com)}</span>`;
      else if (str) out += `<span class="tk-s">${esc(str)}</span>`;
      else if (tag) out += `<span class="tk-w">${esc(tag)}</span>`;
      else if (lit) out += `<span class="tk-n">${esc(lit)}</span>`;
      else if (key) out += `${esc(indent)}<span class="tk-k">${esc(key)}</span>`;
      else if (num) out += `<span class="tk-n">${esc(num)}</span>`;
    }
    last = m.index + m[0].length;
  }
  out += esc(code.slice(last));
  return out.replace(/\n$/, "").split("\n").map((l) => `<span class="l">${l || " "}</span>`).join("");
}

// --------------------------------------------------------------------- state
const state = {
  health: null,
  list: [],
  current: null,
  tab: "template",
  pollTimer: null,
  generating: false,
};

// -------------------------------------------------------------------- health
async function loadHealth() {
  try {
    const res = await fetch("/health");
    state.health = await res.json();
  } catch {
    state.health = null;
  }
  const el = $("#health");
  el.replaceChildren();
  if (!state.health) return;
  const hl = state.health;
  const items = [
    hl.demo_mode ? ["Demo model", true] : ["Gemini", hl.llm_configured],
    ["Terraform", hl.tools?.terraform],
    ["cfn-lint", hl.tools?.["cfn-lint"]],
    ["Checkov", hl.tools?.checkov],
  ];
  for (const [name, ok] of items) {
    el.append(h("span", { class: ok ? "" : "off", title: ok ? `${name} is available` : `${name} is not available on the server` }, h("i"), name));
  }
  if (hl.region) el.append(h("span", { title: "AWS region" }, hl.region));
  $("#demo-banner").hidden = !hl.demo_mode;
  if (hl.demo_mode && !store.get("apiKey") && hl.demo_api_key) store.set("apiKey", hl.demo_api_key);
}

// ----------------------------------------------------------------- API key
function askForKey(reason) {
  const dialog = $("#key-dialog");
  if (dialog.open) return;
  $("#key-input").value = store.get("apiKey") || "";
  dialog.showModal();
  if (reason && store.get("apiKey")) toast(reason, true);
}
$("#key-form").addEventListener("submit", () => {
  store.set("apiKey", $("#key-input").value.trim());
  toast("API key saved");
  refreshList();
  route();
});
$("#key-btn").addEventListener("click", () => askForKey());

// -------------------------------------------------------------------- list
async function refreshList() {
  try {
    state.list = await api("/templates?limit=200");
  } catch (e) {
    if (e.status !== 401) renderListError(e.message);
    return;
  }
  renderList();
}

function renderListError(message) {
  $("#req-list").replaceChildren(h("li", { class: "req-empty" }, message));
}

function renderList() {
  const filter = FILTERS[$("#filter").value];
  const items = state.list.filter((r) => !filter || filter.includes(r.status));
  const currentId = state.current?.request_id;
  const ol = $("#req-list");
  if (!items.length) {
    ol.replaceChildren(h("li", { class: "req-empty" },
      state.list.length ? "Nothing matches this filter." : "No requests yet. Describe what you need and CloudForge drafts it, checks it and waits for your approval."));
    return;
  }
  ol.replaceChildren(...items.map((r) => {
    const s = STATUS[r.status] || { label: r.status, tone: "neutral" };
    return h("li", {},
      h("a", { href: `#/r/${r.request_id}`, "aria-current": r.request_id === currentId ? "page" : null },
        h("span", { class: `dot tone-${s.tone}`, "aria-hidden": "true" }),
        h("span", { class: "text" }, requestLabel(r.user_request)),
        h("span", { class: "meta" }, h("span", {}, s.label), h("span", {}, TYPE_LABEL[r.template_type]), h("span", {}, ago(r.created_at)))));
  }));
}
$("#filter").addEventListener("change", renderList);

// ------------------------------------------------------------------ router
let disposeChat = null;
function route() {
  disposeChat?.();
  disposeChat = null;
  clearTimeout(state.pollTimer);
  const hash = location.hash || "#/";
  const [, view, id] = hash.split("/");
  const main = $("#main");
  $("#shell").classList.toggle("has-page", view === "new" || view === "r" || view === "chat");
  if (view === "chat") {
    state.current = null;
    disposeChat = mountChat(main, api);
  } else if (view === "r" && id) {
    if (state.current?.request_id !== id) { state.current = null; state.tab = "template"; }
    loadRequest(id);
  } else if (view === "new") {
    state.current = null;
    renderComposer();
  } else {
    state.current = null;
    // Desktop: show the composer as the landing view. Mobile: the list is the landing view.
    renderComposer();
  }
  renderList();
  main.focus({ preventScroll: true });
}
window.addEventListener("hashchange", route);

// ---------------------------------------------------------------- composer
function renderComposer(prefill = "", prefType = null) {
  const type = prefType || store.get("lastType") || "terraform";
  const textarea = h("textarea", {
    id: "request", name: "request", required: true, minlength: 5, maxlength: 4000,
    placeholder: "For example: a private S3 bucket for application logs, versioned, with old versions removed after 30 days",
    "aria-label": "Describe the infrastructure you need",
  });
  textarea.value = prefill;
  const typeOpt = (value) => h("label", {},
    h("input", { type: "radio", name: "template_type", value, checked: value === type }),
    h("span", {}, TYPE_LABEL[value]));

  const form = h("form", { onsubmit: onGenerate },
    textarea,
    h("div", { class: "suggestions", "aria-label": "Examples" },
      SUGGESTIONS.map((s) => h("button", { type: "button", onclick: () => { textarea.value = s; textarea.focus(); } }, s))),
    h("div", { class: "row" },
      h("div", { class: "segmented", role: "radiogroup", "aria-label": "Template format" }, typeOpt("terraform"), typeOpt("cloudformation")),
      h("button", { class: "btn primary", type: "submit", id: "generate-btn" }, "Generate template")),
    h("div", { id: "working-slot" }));

  $("#main").replaceChildren(h("div", { class: "page composer" },
    h("a", { class: "btn ghost small back", href: "#/" }, "All requests"),
    h("h1", {}, "Describe the infrastructure you need"),
    h("p", { class: "lede" }, "CloudForge drafts the template, runs validation and policy checks, and fixes whatever fails before you see it. Nothing reaches AWS until you approve a plan."),
    form));
  if (state.generating) showWorking();
}

let workingTimer = null;
function showWorking() {
  const started = Date.now();
  const text = h("small", {}, "0 s");
  $("#working-slot").replaceChildren(h("div", { class: "working" },
    h("div", { class: "spinner", "aria-hidden": "true" }),
    h("div", {},
      h("p", {}, "Drafting, checking and repairing the template"),
      text)));
  clearInterval(workingTimer);
  workingTimer = setInterval(() => {
    const s = Math.round((Date.now() - started) / 1000);
    text.textContent = s < 20 ? `${s} s` : `${s} s. Templates that need repairs can take a minute or two.`;
  }, 1000);
}

async function onGenerate(ev) {
  ev.preventDefault();
  const form = ev.currentTarget;
  const request = form.request.value.trim();
  const template_type = form.template_type.value;
  store.set("lastType", template_type);
  state.generating = true;
  $("#generate-btn").disabled = true;
  showWorking();
  try {
    const rec = await api("/templates", { method: "POST", body: { request, template_type } });
    state.list.unshift(rec);
    toast(rec.status === "PENDING_REVIEW" ? "Template generated" : "Template generated, but it still fails some checks", rec.status !== "PENDING_REVIEW");
    location.hash = `#/r/${rec.request_id}`;
  } catch (e) {
    toast(e.message, true);
    $("#generate-btn") && ($("#generate-btn").disabled = false);
    $("#working-slot") && $("#working-slot").replaceChildren();
  } finally {
    state.generating = false;
    clearInterval(workingTimer);
  }
}

// ------------------------------------------------------------------ detail
async function loadRequest(id, { quiet = false } = {}) {
  if (!quiet && !state.current) {
    $("#main").replaceChildren(h("div", { class: "page" }, h("div", { class: "working" }, h("div", { class: "spinner" }), h("p", {}, "Loading request"))));
  }
  let rec, events;
  try {
    [rec, events] = await Promise.all([api(`/templates/${id}`), api(`/templates/${id}/events`)]);
  } catch (e) {
    if (e.status === 404) {
      $("#main").replaceChildren(h("div", { class: "page" }, h("h1", {}, "Request not found"),
        h("p", { class: "lede" }, "It may have been created on another server. "), h("a", { href: "#/new" }, "Start a new request")));
    } else if (!quiet) {
      $("#main").replaceChildren(h("div", { class: "page" }, h("div", { class: "error-box" }, e.message)));
    }
    return;
  }
  if (location.hash !== `#/r/${id}`) return; // navigated away meanwhile
  const prevStatus = state.current?.status;
  state.current = rec;
  state.events = events;
  const idx = state.list.findIndex((r) => r.request_id === id);
  if (idx >= 0) state.list[idx] = rec; else state.list.unshift(rec);
  renderList();
  if (prevStatus && prevStatus !== rec.status) announceChange(rec);
  if (prevStatus === rec.status && quiet) { schedulePoll(rec); return; }
  if (prevStatus !== rec.status && ["PLANNED"].includes(rec.status)) state.tab = "plan";
  if (prevStatus !== rec.status && rec.status === "DEPLOYED") state.tab = "outputs";
  renderDetail();
  schedulePoll(rec);
}

function announceChange(rec) {
  const messages = {
    PLANNED: "Plan ready for review", PLAN_FAILED: "Plan failed", DEPLOYED: "Deployed",
    DEPLOY_FAILED: "Deploy failed", DESTROYED: "Destroyed", DESTROY_FAILED: "Destroy failed",
  };
  if (messages[rec.status]) toast(messages[rec.status], STATUS[rec.status]?.tone === "bad");
}

function schedulePoll(rec) {
  clearTimeout(state.pollTimer);
  if (STATUS[rec.status]?.busy) {
    state.pollTimer = setTimeout(() => loadRequest(rec.request_id, { quiet: true }), 2000);
  }
}

function renderDetail() {
  const r = state.current;
  const s = STATUS[r.status] || { label: r.status, tone: "neutral" };
  const page = h("div", { class: "page" },
    h("a", { class: "btn ghost small back", href: "#/" }, "All requests"),
    h("h1", { class: "request-text" }, requestLabel(r.user_request)),
    h("div", { class: "meta-row" },
      h("span", { class: `pill tone-${s.tone}` }, s.label),
      h("span", { class: "tag" }, TYPE_LABEL[r.template_type]),
      h("span", { title: fullTime(r.created_at) }, `Created ${ago(r.created_at)}`),
      h("button", { class: "id", type: "button", title: "Copy request ID", onclick: () => copy(r.request_id, "Request ID copied") }, r.request_id)),
    renderRail(r),
    renderNext(r),
    renderTabs(r));
  $("#main").replaceChildren(page);
}

// ---------------------------------------------------------- lifecycle rail
function tally(summary) {
  if (!summary) return null;
  const n = (v, cls, sign) => h("span", { class: v ? cls : "z" }, `${sign}${v || 0}`);
  return h("span", { class: "tally", "aria-label": `${summary.create || 0} to create, ${summary.update || 0} to change, ${(summary.delete || 0) + (summary.replace || 0)} to destroy` },
    n(summary.create, "c", "+"), n(summary.update, "u", "~"), n((summary.delete || 0) + (summary.replace || 0), "d", "−"));
}

function renderRail(r) {
  const st = r.status;
  const order = ["generated", "planned", "approved", "deployed"];
  const reached = {
    PENDING_REVIEW: 1, VALIDATION_FAILED: 0, PLANNING: 1, PLANNED: 2, PLAN_FAILED: 1,
    APPROVED: 3, DEPLOYING: 3, DEPLOYED: 4, DEPLOY_FAILED: 3,
    DESTROYING: 4, DESTROYED: 4, DESTROY_FAILED: 4,
    REJECTED: r.plan_summary ? 2 : 1,
  }[st] ?? 0;
  const failedAt = { VALIDATION_FAILED: 0, PLAN_FAILED: 1, DEPLOY_FAILED: 3 }[st];
  const activeAt = { PLANNING: 1, DEPLOYING: 3 }[st];
  const attempts = r.generation_attempts || 0;

  const content = {
    generated: {
      big: attempts ? `${attempts}×` : "—",
      sub: st === "VALIDATION_FAILED" ? "Still failing checks" : attempts > 1 ? `Repaired in ${attempts} attempts` : attempts ? "Passed on the first draft" : "",
    },
    planned: { big: r.plan_summary ? tally(r.plan_summary) : "—", sub: st === "PLANNING" ? "Running" : st === "PLAN_FAILED" ? "Plan failed" : r.plan_summary ? "create / change / destroy" : "Not planned yet" },
    approved: { big: r.approved_by ? "✓" : "—", sub: r.approved_by ? `by ${r.approved_by}` : st === "REJECTED" ? `Rejected by ${r.rejected_by}` : "Waiting for review" },
    deployed: {
      big: r.deployment?.outputs ? `${Object.keys(r.deployment.outputs).length}` : "—",
      sub: st === "DEPLOYING" ? "Running" : st === "DEPLOY_FAILED" ? "Deploy failed" : r.deployment ? "outputs" : "Not deployed",
    },
  };
  const names = { generated: "Generated", planned: "Planned", approved: "Approved", deployed: "Deployed" };
  const stages = order.map((key, i) => {
    let cls = "stage";
    if (failedAt === i) cls += " failed";
    else if (activeAt === i) cls += " current active";
    else if (i < reached) cls += " done";
    else if (i === reached && !["REJECTED", "VALIDATION_FAILED"].includes(st)) cls += " current";
    return h("div", { class: cls },
      h("div", { class: "name" }, h("span", { class: "mark", "aria-hidden": "true" }), names[key]),
      h("div", { class: "big" }, content[key].big),
      h("div", { class: "sub" }, content[key].sub));
  });
  if (["DESTROYING", "DESTROYED", "DESTROY_FAILED"].includes(st)) {
    const cls = st === "DESTROYED" ? "stage done" : st === "DESTROYING" ? "stage current active" : "stage failed";
    stages.push(h("div", { class: cls },
      h("div", { class: "name" }, h("span", { class: "mark", "aria-hidden": "true" }), "Destroyed"),
      h("div", { class: "big" }, st === "DESTROYED" ? "✓" : "—"),
      h("div", { class: "sub" }, st === "DESTROYING" ? "Running" : st === "DESTROYED" ? "Everything removed" : "Destroy failed")));
  }
  return h("div", { class: "rail", style: `--stages:${stages.length}`, role: "list", "aria-label": "Progress" },
    stages.map((s) => { s.setAttribute("role", "listitem"); return s; }));
}

// --------------------------------------------------------------- next step
async function act(fn, success) {
  try {
    await fn();
    if (success) toast(success);
  } catch (e) {
    toast(e.message, true);
  }
  await loadRequest(state.current.request_id, { quiet: false });
}

const doPlan = () => act(() => api(`/templates/${state.current.request_id}/plan`, { method: "POST" }), "Plan started");
const doDeploy = () => act(() => api(`/templates/${state.current.request_id}/deploy`, { method: "POST" }), "Deploy started");

function openDialog(build) {
  const dialog = $("#action-dialog");
  const form = $("#action-form");
  form.replaceChildren(...build(() => dialog.close()));
  dialog.showModal();
  form.querySelector("input, textarea")?.focus();
}

function rejectDialog() {
  openDialog((close) => {
    const name = h("input", { type: "text", required: true, value: store.get("reviewer") || "" });
    const reason = h("textarea", { rows: 3, required: true, placeholder: "What needs to change?" });
    return [
      h("h2", {}, "Reject this request"),
      h("p", {}, "Rejected requests can't be planned or deployed. Start a new request to try again."),
      h("label", { class: "field" }, h("span", {}, "Your name"), name),
      h("label", { class: "field" }, h("span", {}, "Reason"), reason),
      h("div", { class: "actions" },
        h("button", { class: "btn ghost", type: "button", onclick: close }, "Cancel"),
        h("button", { class: "btn danger", type: "submit", onclick: (e) => {
          if (!name.value.trim() || !reason.value.trim()) return;
          e.preventDefault(); close(); store.set("reviewer", name.value.trim());
          act(() => api(`/templates/${state.current.request_id}/reject`, { method: "POST", body: { rejected_by: name.value.trim(), reason: reason.value.trim() } }), "Rejected");
        } }, "Reject")),
    ];
  });
}

function destroyDialog() {
  openDialog((close) => {
    const name = h("input", { type: "text", required: true, value: store.get("reviewer") || "" });
    const confirm = h("input", { type: "text", required: true, autocomplete: "off", placeholder: "destroy" });
    return [
      h("h2", {}, "Destroy deployed resources"),
      h("p", {}, "This deletes everything this request created in AWS. It can't be undone. Type destroy to confirm."),
      h("label", { class: "field" }, h("span", {}, "Your name"), name),
      h("label", { class: "field" }, h("span", {}, "Confirmation"), confirm),
      h("div", { class: "actions" },
        h("button", { class: "btn ghost", type: "button", onclick: close }, "Cancel"),
        h("button", { class: "btn danger solid", type: "submit", onclick: (e) => {
          e.preventDefault();
          if (confirm.value.trim().toLowerCase() !== "destroy") { confirm.focus(); toast("Type destroy to confirm", true); return; }
          if (!name.value.trim()) { name.focus(); return; }
          close(); store.set("reviewer", name.value.trim());
          act(() => api(`/templates/${state.current.request_id}/destroy`, { method: "POST", body: { confirm: state.current.request_id, requested_by: name.value.trim() } }), "Destroy started");
        } }, "Destroy")),
    ];
  });
}

function approveForm(r) {
  const iam = r.plan_summary?.iam_resources || [];
  const name = h("input", { type: "text", id: "approver", required: true, value: store.get("reviewer") || "", autocomplete: "name" });
  const comment = h("input", { type: "text", id: "comment", placeholder: "Optional" });
  const ack = h("input", { type: "checkbox", id: "ack-iam" });
  const approveBtn = h("button", { class: "btn primary", type: "submit" }, "Approve plan");
  const sync = () => { approveBtn.disabled = !name.value.trim() || (r.requires_iam && !ack.checked); };
  name.addEventListener("input", sync); ack.addEventListener("change", sync); sync();

  return h("form", { class: "approve", onsubmit: (e) => {
      e.preventDefault();
      store.set("reviewer", name.value.trim());
      act(() => api(`/templates/${r.request_id}/approve`, { method: "POST", body: {
        approved_by: name.value.trim(), acknowledge_iam: ack.checked, comment: comment.value.trim() || null } }), "Plan approved");
    } },
    r.requires_iam ? h("div", { class: "callout" },
      h("strong", {}, "This plan creates or changes IAM resources"),
      iam.length ? h("div", {}, iam.map((a, i) => [i ? ", " : "", h("code", {}, a)])) : null,
      h("label", { class: "check" }, ack, h("span", {}, "I've reviewed these permissions and they grant only what this workload needs."))) : null,
    h("div", { class: "form-grid" },
      h("label", { class: "field" }, h("span", {}, "Your name"), name),
      h("label", { class: "field" }, h("span", {}, "Comment"), comment)),
    h("div", { class: "actions" },
      approveBtn,
      h("button", { class: "btn", type: "button", onclick: doPlan }, "Plan again"),
      h("span", { class: "spacer" }),
      h("button", { class: "btn ghost", type: "button", onclick: rejectDialog }, "Reject")));
}

function renderNext(r) {
  const errorBox = r.error ? h("div", { class: "error-box" }, r.error) : null;
  const tfVerb = r.template_type === "terraform" ? "Running terraform plan" : "Creating a CloudFormation change set";
  const busy = (title, text) => [h("div", { class: "actions" }, h("div", { class: "spinner", "aria-hidden": "true" }), h("h2", {}, title)), h("p", {}, text)];
  const errors = r.checks?.errors?.length || 0;

  const views = {
    PENDING_REVIEW: () => [
      h("h2", {}, "Template passed every check"),
      h("p", {}, "Run a plan to see exactly what would be created in your AWS account. Planning doesn't change anything."),
      h("div", { class: "actions" },
        h("button", { class: "btn primary", onclick: doPlan }, "Run plan"),
        h("span", { class: "spacer" }),
        h("button", { class: "btn ghost", onclick: rejectDialog }, "Reject"))],
    VALIDATION_FAILED: () => [
      h("h2", {}, `Template still fails ${errors} ${errors === 1 ? "check" : "checks"}`),
      h("p", {}, `CloudForge tried ${r.generation_attempts} times. The errors are under Checks. Rephrase the request as a new one, or reject this one.`),
      h("div", { class: "actions" },
        h("button", { class: "btn primary", onclick: () => { location.hash = "#/new"; setTimeout(() => renderComposer(requestLabel(r.user_request), r.template_type)); } }, "Rephrase as a new request"),
        h("span", { class: "spacer" }),
        h("button", { class: "btn ghost", onclick: rejectDialog }, "Reject"))],
    PLANNING: () => busy("Planning", `${tfVerb}. This page updates on its own.`),
    PLANNED: () => [
      h("h2", {}, "Review the plan, then approve it"),
      h("p", {}, "Approving locks in this exact plan. Deploy applies it and nothing else. The full plan is under Plan."),
      approveForm(r)],
    PLAN_FAILED: () => [
      h("h2", {}, "Plan failed"),
      errorBox,
      h("p", {}, "Fix the cause (often missing AWS credentials or permissions), then plan again."),
      h("div", { class: "actions" },
        h("button", { class: "btn primary", onclick: doPlan }, "Plan again"),
        h("span", { class: "spacer" }),
        h("button", { class: "btn ghost", onclick: rejectDialog }, "Reject"))],
    APPROVED: () => [
      h("h2", {}, `Approved by ${r.approved_by}`),
      h("p", {}, `Deploy applies the approved plan${r.s3_path ? `. The template and plan are archived at ${r.s3_path}` : ""}.`),
      h("div", { class: "actions" }, h("button", { class: "btn primary", onclick: doDeploy }, "Deploy"))],
    DEPLOYING: () => busy("Deploying", "Applying the approved plan. This page updates on its own."),
    DEPLOYED: () => [
      h("h2", {}, "Deployed"),
      h("p", {}, "Resource outputs are under Outputs. Destroy removes everything this request created."),
      h("div", { class: "actions" },
        h("button", { class: "btn primary", onclick: () => { state.tab = "outputs"; renderDetail(); } }, "View outputs"),
        h("span", { class: "spacer" }),
        h("button", { class: "btn danger", onclick: destroyDialog }, "Destroy"))],
    DEPLOY_FAILED: () => [
      h("h2", {}, "Deploy failed"),
      errorBox,
      h("p", {}, "Some resources may already exist. Destroy cleans up whatever was created."),
      h("div", { class: "actions" }, h("button", { class: "btn danger", onclick: destroyDialog }, "Destroy"))],
    DESTROYING: () => busy("Destroying", "Removing deployed resources. This page updates on its own."),
    DESTROYED: () => [
      h("h2", {}, "Destroyed"),
      h("p", {}, "Everything this request created has been removed."),
      h("div", { class: "actions" }, h("button", { class: "btn", onclick: () => { location.hash = "#/new"; setTimeout(() => renderComposer(requestLabel(r.user_request), r.template_type)); } }, "Start a similar request"))],
    DESTROY_FAILED: () => [
      h("h2", {}, "Destroy failed"),
      errorBox,
      h("p", {}, "Check the AWS console for resources that still exist, then try again."),
      h("div", { class: "actions" }, h("button", { class: "btn danger", onclick: destroyDialog }, "Try destroy again"))],
    REJECTED: () => [
      h("h2", {}, `Rejected by ${r.rejected_by}`),
      h("p", {}, r.rejection_reason),
      h("div", { class: "actions" }, h("button", { class: "btn", onclick: () => { location.hash = "#/new"; setTimeout(() => renderComposer(requestLabel(r.user_request), r.template_type)); } }, "Start a new request from this one"))],
  };
  return h("section", { class: "next", "aria-label": "Next step" }, (views[r.status] || (() => [h("p", {}, r.status)]))());
}

// --------------------------------------------------------------------- tabs
function renderTabs(r) {
  const errs = r.checks?.errors?.length || 0;
  const tabs = [
    ["template", "Template"],
    ["checks", "Checks", errs ? `${errs}` : null],
    ["plan", "Plan", r.plan_summary ? `${r.plan_summary.resources?.length || 0}` : null],
    ["outputs", "Outputs"],
    ["activity", "Activity", `${state.events?.length || 0}`],
  ];
  const bar = h("div", { class: "tabs", role: "tablist" }, tabs.map(([key, label, count]) =>
    h("button", { role: "tab", id: `tab-${key}`, "aria-selected": state.tab === key ? "true" : "false", "aria-controls": "tabpanel",
      onclick: () => { state.tab = key; renderDetail(); $(`#tab-${key}`).focus(); } },
    label, count ? h("span", { class: "count" }, count) : null)));
  const panels = { template: templatePanel, checks: checksPanel, plan: planPanel, outputs: outputsPanel, activity: activityPanel };
  return h("div", {}, bar, h("div", { class: "panel", role: "tabpanel", id: "tabpanel", "aria-labelledby": `tab-${state.tab}` }, panels[state.tab](r)));
}

function templatePanel(r) {
  if (!r.template) return h("p", { class: "empty" }, "No template.");
  const ext = r.template_type === "terraform" ? "tf" : "yaml";
  const filename = r.template_type === "terraform" ? "main.tf" : "template.yaml";
  const download = () => {
    const url = URL.createObjectURL(new Blob([r.template], { type: "text/plain" }));
    const a = h("a", { href: url, download: `cloudforge-${r.request_id.slice(0, 8)}.${ext}` });
    document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  };
  return h("div", {},
    h("div", { class: "code-head" },
      h("span", { class: "file" }, filename),
      h("button", { class: "btn small", onclick: () => copy(r.template, "Template copied") }, "Copy"),
      h("button", { class: "btn small", onclick: download }, "Download")),
    h("pre", { class: "code", tabindex: "0", "aria-label": "Template source", html: highlight(r.template, r.template_type) }));
}

function issueList(issues) {
  return h("ul", { class: "issues" }, issues.map((i) =>
    h("li", {}, h("span", { class: "rule-id" }, i.rule ? `${i.check}:${i.rule}` : i.check),
      h("span", {}, i.resource ? `${i.resource}: ` : "", i.message, i.line ? ` (line ${i.line})` : ""))));
}

function checksPanel(r) {
  const c = r.checks;
  if (!c) return h("p", { class: "empty" }, "No check results.");
  const toolNames = { static: "Guardrails", "terraform-validate": "terraform validate", "cfn-lint": "cfn-lint", checkov: "Checkov policies" };
  return h("div", {},
    h("div", { class: "section" },
      h("h3", {}, c.passed ? "All checks passed" : "Final result"),
      h("div", { class: "tools" }, Object.entries(c.tools || {}).map(([tool, st]) =>
        h("span", { class: "tool" }, h("b", {}, toolNames[tool] || tool), h("span", { class: `state ${st}` }, st))))),
    c.attempts?.length ? h("div", { class: "section" },
      h("h3", {}, "Attempts"),
      h("p", { class: "note" }, "Errors from each attempt were sent back to the model to fix."),
      h("ol", { class: "attempts" }, c.attempts.map((a) =>
        h("li", { class: `attempt ${a.passed ? "ok" : "bad"}` },
          h("span", { class: "num" }, a.number),
          h("div", {},
            h("div", { class: "title" }, a.passed ? "Passed" : `${a.error_count} ${a.error_count === 1 ? "error" : "errors"}`),
            a.errors?.length ? h("ul", { class: "issues" }, a.errors.map((e) => {
              const m = e.match(/^\[([^\]]+)\]\s*(.*)$/);
              return h("li", {}, h("span", { class: "rule-id" }, m ? m[1] : "error"), h("span", {}, m ? m[2] : e));
            })) : null))))) : null,
    !c.passed && c.errors?.length ? h("div", { class: "section" }, h("h3", {}, "Remaining errors"), issueList(c.errors)) : null,
    c.warnings?.length ? h("div", { class: "section" }, h("h3", {}, "Warnings"), issueList(c.warnings)) : null,
    c.retrieval ? h("div", { class: "section" },
      h("h3", {}, "Context given to the model"),
      h("p", { class: "note" }, c.retrieval.method === "vector" ? "Examples chosen by semantic search." : c.retrieval.method === "lexical" ? "Examples chosen by keyword match." : "No retrieval."),
      h("ul", { class: "sources" }, (c.retrieval.sources || []).map((src) => {
        const [kind, rest] = src.split(/:(.*)/s);
        const [file, title] = rest.split("#");
        return h("li", {}, h("span", { class: "kind" }, kind === "policy" ? "Policy" : "Example"), title || file);
      }))) : null);
}

function planPanel(r) {
  const p = r.plan_summary;
  if (!p) return h("p", { class: "empty" }, r.status === "PLANNING" ? "Planning. Results will appear here." : "No plan yet. Run a plan to see what would change.");
  const iam = new Set(p.iam_resources || []);
  const tf = r.template_type === "terraform";
  const rows = (p.resources || []).map((res) => {
    let sym, cls, address, type;
    if (tf) {
      const a = res.actions || [];
      address = res.address; type = res.type;
      if (a.includes("create") && a.includes("delete")) { sym = "±"; cls = "r"; }
      else if (a.includes("create")) { sym = "+"; cls = "c"; }
      else if (a.includes("delete")) { sym = "−"; cls = "d"; }
      else { sym = "~"; cls = "u"; }
    } else {
      address = res.logical_id; type = res.type;
      ({ sym, cls } = { Add: { sym: "+", cls: "c" }, Modify: { sym: "~", cls: "u" }, Remove: { sym: "−", cls: "d" } }[res.action] || { sym: "~", cls: "u" });
    }
    const isIam = iam.has(address) || [...iam].some((x) => x.startsWith(`${address} `));
    return h("tr", { class: isIam ? "iam" : "" },
      h("td", { class: `sym ${cls}` }, sym),
      h("td", { class: "addr" }, address, isIam ? h("span", { class: "iam-flag" }, "IAM") : null),
      h("td", {}, type));
  });
  return h("div", {},
    h("div", { class: "section" },
      h("h3", {}, p.no_changes ? "No changes" : "What this plan will do"),
      p.destructive ? h("div", { class: "error-box" }, "This plan deletes or replaces existing resources.") : null,
      rows.length ? h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, h("th", {}, h("span", { class: "visually-hidden" }, "Action")), h("th", {}, "Resource"), h("th", {}, "Type"))),
        h("tbody", {}, rows)) : null),
    r.plan_output ? h("div", { class: "section" },
      h("details", {}, h("summary", {}, tf ? "Full terraform plan output" : "Full change set"), h("pre", { class: "raw" }, r.plan_output))) : null);
}

function outputsPanel(r) {
  const d = r.deployment;
  if (!d) return h("p", { class: "empty" }, "Nothing deployed yet. Outputs such as bucket names and ARNs appear here after deploy.");
  const outputs = Object.entries(d.outputs || {});
  return h("div", {},
    h("div", { class: "section" },
      h("h3", {}, "Outputs"),
      outputs.length ? h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, h("th", {}, "Name"), h("th", {}, "Value"))),
        h("tbody", {}, outputs.map(([k, v]) => {
          const text = typeof v === "string" ? v : JSON.stringify(v);
          return h("tr", {}, h("td", { class: "addr" }, k), h("td", { class: "addr" }, text, h("button", { class: "copy", onclick: () => copy(text, `${k} copied`) }, "Copy")));
        }))) : h("p", { class: "empty" }, "This template declares no outputs.")),
    d.output ? h("div", { class: "section" }, h("details", {}, h("summary", {}, "Deploy log"), h("pre", { class: "raw" }, d.output))) : null,
    d.destroy_output ? h("div", { class: "section" }, h("details", {}, h("summary", {}, "Destroy log"), h("pre", { class: "raw" }, d.destroy_output))) : null);
}

function activityPanel() {
  const events = state.events || [];
  if (!events.length) return h("p", { class: "empty" }, "No activity yet.");
  return h("ol", { class: "timeline" }, [...events].reverse().map((e) => {
    const detail = e.detail ? Object.entries(e.detail).filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && !v.length)) : [];
    return h("li", {},
      h("time", { datetime: e.created_at, title: fullTime(e.created_at) }, ago(e.created_at)),
      h("div", {},
        h("div", {}, EVENTS[e.event] || e.event, e.actor && e.actor !== "system" && e.actor !== "api-key" ? h("span", { class: "who" }, ` by ${e.actor}`) : null),
        detail.length ? h("div", { class: "detail" }, detail.map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join("   ")) : null));
  }));
}

// -------------------------------------------------------------------- boot
(async function boot() {
  await loadHealth();
  if (!store.get("apiKey")) askForKey();
  await refreshList();
  route();
  setInterval(() => { if (!document.hidden) refreshList(); }, 15000);
})();
