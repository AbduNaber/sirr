// @ts-check
/* The pages of SIRR's forms in VS Code: the Send panel and the small dialogs
   (listen on a port, send to, save to, copy a protocol, a new rules file, add a protocol),
   in VS Code's look (--vscode-* colors).

   Pure functions only, no `require`: the same file renders the pages in the extension
   (src/formPanel.js), in the test harness page (vscode/test-harness/) and in the
   JavaScriptCore tests (tests/test_vscode_extension.py). A page is plain HTML with one small
   script (FORM_SCRIPT) that sends the form's values to the extension and swaps the parts the
   extension sends back (the command line, the preview, an error), so typing never loses focus. */
"use strict";

const esc = value => String(value === undefined || value === null ? "" : value)
  .replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// Command lines ----------------------------------------------------------------------------

/** True in the extension host on Windows, where the terminal is PowerShell. */
const ON_WINDOWS = typeof process !== "undefined" && process.platform === "win32";

/** Words as one line the way SIRR writes it (sirr.run.runspec.command_line): a word with other
    characters than letters, digits and @%+=:,./- is put in single quotes. A quote in it is
    written for a POSIX shell ('"'"', shlex.join), or on Windows for PowerShell: each of
    PowerShell's single quotes (' and the typographic ones) doubled. */
const shellWord = (word, windows = ON_WINDOWS) => {
  const text = String(word);
  if (text === "") return "''";
  if (/^[A-Za-z0-9_@%+=:,./-]+$/.test(text)) return text;
  return windows ? `'${text.replace(/(['\u2018\u2019\u201a\u201b])/g, "$1$1")}'` : `'${text.replace(/'/g, `'"'"'`)}'`;
};
const shellJoin = (words, windows = ON_WINDOWS) => words.map(word => shellWord(word, windows)).join(" ");

/** D-43 point 1: the protocols a listen form names, in their order: `chosen`, or
    the one `protocol` of an older form; [] is a port without a protocol (D-23). */
const chosenOf = d => Array.isArray(d.chosen) ? d.chosen.filter(Boolean).map(String) : d.protocol ? [String(d.protocol)] : [];

/** The --rules of a listen form, or "": none for one protocol's own rules file, nor for ""
    (with several protocols: each protocol's own). */
function listenRules(d) {
  const chosen = chosenOf(d), rules = String(d.rules || "");
  if (!chosen.length || !rules || (chosen.length === 1 && rules === chosen[0])) return "";
  return rules;
}

/** The words of `sirr run` a listen form stands for (as the control API builds them). */
function listenWords(d) {
  const words = [...chosenOf(d), "--port", String(d.port || "").trim() || "PORT"];
  const rules = listenRules(d);
  if (rules) words.push("--rules", rules);
  const save = d.into || String(d.save || "").trim();
  if (save) words.push("--save", save);
  return words;
}
const listenCommand = d => `sirr run ${shellJoin(listenWords(d))}`;

/** The request body of /api/start for a listen form. */
function listenBody(d) {
  const body = { protocols: chosenOf(d), ports: [Number(String(d.port).trim())] };
  const rules = listenRules(d);
  if (rules) body.rules = rules;
  const save = d.into || String(d.save || "").trim();
  if (save) body.save = save;
  return body;
}

/** The rules files a listen form offers, as [value, label]: for one protocol its files (its own
    is the default); for several "each protocol's own" ("") and the names that every one of them
    has (--rules takes NAME.rules.ini of each protocol); [] when there is nothing to choose. */
function listenRulesChoices(d) {
  const chosen = chosenOf(d);
  const rulesOf = name => {
    const found = (d.protocols || []).find(p => p.name === name);
    return found ? (found.rules && found.rules.length ? found.rules.map(String) : [name]) : null;
  };
  const lists = chosen.map(rulesOf);
  if (!chosen.length || lists.some(list => !list)) return [];
  const label = name => [name, `${name}.rules.ini`];
  if (chosen.length === 1) return lists[0].map(label);
  const common = lists[0].filter(name => lists.every(list => list.includes(name)));
  return common.length ? [["", "each protocol's own"], ...common.map(label)] : [];
}

/** A change of a listen form's values (`v` from the page): a protocol chosen in "+ add a
    protocol…" joins the list (the rules file goes back to the default); the port, the rules
    file and the saved run are taken. Changes `d`. */
function mergeListenValues(d, v) {
  d.chosen = chosenOf(d);
  if (v.add && !d.chosen.includes(String(v.add))) { d.chosen = [...d.chosen, String(v.add)]; d.rules = ""; }
  else if ("rules" in v && !v.add) d.rules = v.rules;
  if ("port" in v) d.port = v.port;
  if ("save" in v) d.save = v.save;
  return d;
}

/** ✕ of a protocol in a listen form: it leaves the list (the rules file goes back to the default). Changes `d`. */
function removeListenProtocol(d, name) {
  d.chosen = chosenOf(d).filter(p => p !== name);
  d.rules = "";
  return d;
}

const isPort = text => /^\d+$/.test(String(text).trim()) && Number(text) >= 1 && Number(text) <= 65535;
const NAME = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;

/** The send form's values as /api/send's body: only what differs from sirr send's defaults. */
function sendBody(s) {
  const body = { protocol: s.protocol, port: Number(String(s.port).trim()) };
  const text = key => String(s[key] === undefined || s[key] === null ? "" : s[key]).trim();
  if (text("host") && text("host") !== "127.0.0.1") body.host = text("host");
  if (s.rules && s.rules !== s.protocol) body.rules = s.rules;
  if (text("rate") && Number(text("rate")) !== 10) body.rate = text("rate");
  if (text("count") && Number(text("count")) !== 0) body.count = text("count");
  if (text("invalid") && Number(text("invalid")) !== 0) body.invalid = text("invalid");
  if (text("truncate") && Number(text("truncate")) !== 0) body.truncate = text("truncate");
  if (text("seed")) body.seed = text("seed");
  const sets = (s.sets || []).filter(x => x.f && String(x.v).trim() !== "").map(x => `${x.f}=${String(x.v).trim()}`);
  if (sets.length) body.set = sets;
  if (s.wild) body.wild = true;
  if (s.keep) body.keep = true;
  return body;
}

/** The words of `sirr send` the body stands for, in the order the control API writes them
    (sirr.report.control.send_arguments), so the line shown is the line that runs. */
function sendWords(s) {
  const body = sendBody(s);
  const words = [body.protocol, "--port", String(s.port || "").trim() || "PORT"];
  for (const [key, flag] of [["host", "--host"], ["rules", "--rules"], ["rate", "--rate"], ["count", "--count"],
                             ["invalid", "--invalid"], ["truncate", "--truncate"], ["seed", "--seed"]]) {
    if (body[key] !== undefined) words.push(flag, String(body[key]));
  }
  for (const assignment of body.set || []) words.push("--set", assignment);
  if (body.wild) words.push("--wild");
  if (body.keep) words.push("--keep");
  return words;
}
const sendCommand = s => `sirr send ${shellJoin(sendWords(s))}`;

/** What is wrong with the send form, or "" (checked before Start sending and Save to…). */
function sendProblem(s) {
  if (!isPort(s.port)) return "Port: give a number between 1 and 65535.";
  if (String(s.rate).trim() && !(Number(s.rate) > 0)) return "Messages per second: a number above 0.";
  for (const key of ["count", "invalid", "truncate", "seed"]) {
    const value = String(s[key] === undefined || s[key] === null ? "" : s[key]).trim();
    if (value && !/^\d+$/.test(value)) return `${{ count: "Stop after", invalid: "Every Nth message breaks one rule", truncate: "Every Nth message is cut short", seed: "Seed" }[key]}: a whole number, or empty.`;
  }
  return "";
}

/** A saved send line's words back to the send form's values. */
function sendStateOfArgs(args) {
  const s = { protocol: "", host: "127.0.0.1", port: "", rules: "", rate: "10", count: "", invalid: "0", truncate: "0",
              seed: "", wild: false, keep: false, sets: [] };
  const flags = { "--host": "host", "--port": "port", "--rules": "rules", "--rate": "rate", "--count": "count",
                  "--invalid": "invalid", "--truncate": "truncate", "--seed": "seed" };
  for (let i = 0; i < args.length; i++) {
    const word = String(args[i]);
    if (word === "--set") { const [f, ...v] = String(args[++i] || "").split("="); s.sets.push({ f, v: v.join("=") }); }
    else if (word === "--wild") s.wild = true;
    else if (word === "--keep") s.keep = true;
    else if (word in flags) s[flags[word]] = String(args[++i] || "");
    else if (word.startsWith("--")) i++;
    else if (!s.protocol) s.protocol = word;
  }
  return s;
}

/** The columns of the preview: the fixed fields, then the fields with rules, then the
    others, at most `max` (the table scrolls sideways; every value is in the row's tooltip). */
function previewColumns(rows, rules, sets, max = 6) {
  const leaves = [];
  for (const row of rows || []) for (const path of Object.keys(row.values || {})) if (!leaves.includes(path)) leaves.push(path);
  const matches = (pattern, path) => {
    const bare = String(pattern).split("#")[0];
    const re = new RegExp("^" + bare.replace(/[.+?^${}()|\\]/g, "\\$&").replace(/\[\*\]/g, "\\[\\d+\\]").replace(/\[(\d+)\]/g, "\\[$1\\]") + "$");
    return re.test(path);
  };
  const chosen = [];
  const add = path => { if (path && !chosen.includes(path) && chosen.length < max) chosen.push(path); };
  for (const set of sets || []) leaves.filter(path => set.f && matches(set.f, path)).forEach(add);
  for (const rule of rules || []) leaves.filter(path => matches(rule, path)).forEach(add);
  leaves.forEach(add);
  return chosen;
}

// The page ---------------------------------------------------------------------------------

const STYLE = `
/* The look of the send form (panels on a lighter ground, dark input
   wells, a status pill, the primary button with the highest contrast). Every colour comes from
   the theme: --vscode-* variables, color-mix() and, where the browser has it, colours made from
   the editor background (--strong: the most contrast to it; --deep: the least), so that dark,
   light and high-contrast themes are right. In a high-contrast theme --vscode-contrastBorder
   draws the edge of each panel and button (else it is not set: no edge). */
:root { --line: var(--vscode-panel-border, var(--vscode-widget-border, #8884)); --muted: var(--vscode-descriptionForeground);
  --accent: var(--vscode-focusBorder); --soft: var(--vscode-list-hoverBackground); --mono: var(--vscode-editor-font-family, monospace);
  --ui: var(--vscode-font-family, system-ui); --bg: var(--vscode-editor-background); --fg: var(--vscode-foreground);
  --strong: var(--vscode-editor-foreground, var(--fg)); --deep: var(--vscode-input-background);
  --panel: color-mix(in srgb, var(--fg) 6%, var(--bg)); --edge: var(--vscode-contrastBorder, transparent);
  --ok: var(--vscode-testing-iconPassed, var(--vscode-charts-green, #3c3));
  --amber: var(--vscode-editorWarning-foreground, var(--vscode-charts-yellow, #c90)); }
@supports (color: rgb(from red r g b)) {
  /* white on a dark background, black on a light one (and the other way round for --deep) */
  :root { --strong: rgb(from var(--vscode-editor-background) clamp(0, (128 - r) * 8 + 128, 255) clamp(0, (128 - g) * 8 + 128, 255) clamp(0, (128 - b) * 8 + 128, 255));
          --deep: rgb(from var(--vscode-editor-background) clamp(0, (r - 128) * 8 + 128, 255) clamp(0, (g - 128) * 8 + 128, 255) clamp(0, (b - 128) * 8 + 128, 255)); }
}
:root { --well: color-mix(in srgb, var(--bg) 75%, var(--deep)); --quiet: color-mix(in srgb, var(--fg) 30%, var(--panel)); }
body.vscode-dark, body.vscode-high-contrast { color-scheme: dark; } body.vscode-light, body.vscode-high-contrast-light { color-scheme: light; }
html, body { margin: 0; }
body { background: var(--bg); color: var(--fg); font: var(--vscode-font-size, 13px)/1.45 var(--ui); }
button { font: inherit; }
.btn { border: 1px solid var(--vscode-contrastBorder, var(--quiet)); background: transparent; color: var(--fg);
  border-radius: 4px; padding: 2px 10px; cursor: pointer; font-size: 12px; white-space: nowrap; }
.btn:hover { background: color-mix(in srgb, var(--fg) 10%, transparent); }
.btn.primary { background: color-mix(in srgb, var(--strong) 90%, var(--bg)); color: var(--bg); border-color: var(--edge); font-weight: 600; padding: 3px 12px; }
.btn.primary:hover { background: var(--strong); }
.btn:focus-visible, input:focus, select:focus { outline: 1px solid var(--accent); outline-offset: -1px; }
.btn.primary:focus-visible { outline-offset: 1px; }
input[type=text], select { font: 12px var(--mono); background: var(--well); color: var(--vscode-input-foreground, var(--fg));
  border: 1px solid var(--vscode-input-border, var(--quiet)); border-radius: 4px; padding: 3px 9px; min-width: 0; }
select { color: var(--vscode-dropdown-foreground, var(--vscode-input-foreground)); }
input[type=radio], input[type=checkbox] { accent-color: var(--vscode-button-background); }
code { font: 12px var(--mono); background: var(--vscode-textCodeBlock-background); padding: 2px 6px; border-radius: 3px; color: var(--vscode-foreground); }
.sub { color: var(--muted); font: 11.5px var(--ui); }
.note { color: var(--muted); font-size: 12px; margin: 0; }
.error { color: var(--vscode-errorForeground); font-size: 12px; white-space: pre-wrap; }
.error:empty { display: none; }
.warn { color: var(--vscode-editorWarning-foreground); } .bad { color: var(--vscode-errorForeground); }
/* the send form: panels on a lighter ground (the top line, the three groups of settings, Fixed
   fields, the preview), about 9px apart */
/* the full width of the tab at every size (no cap: a wide tab kept Start sending in the middle);
   what would stretch too far has its own limit (the settings grid, the Fixed fields rows) */
.form { padding: 12px 16px 16px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 9px; align-content: start; }
.form > * { min-width: 0; }
.panel { background: var(--panel); border: 1px solid var(--edge); border-radius: 6px; padding: 8px 12px 10px; }
.ptitle, legend { font: 600 12.5px var(--ui); color: var(--strong); }
.phead { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; padding: 7px 12px; }
.sp { flex: 1; }
.topline { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; font-size: 12px; }
.topline strong { font: 600 12px var(--mono); color: var(--strong); }
.topline .muted { color: var(--muted); }
.topline input.host { width: 13ch; } .topline input.port { width: 7ch; } .topline input.rate { width: 5ch; }
input[aria-invalid=true] { border-color: var(--vscode-inputValidation-errorBorder, var(--vscode-errorForeground)); }
/* on the right also when the top line wraps (a narrow tab) */
.headacts { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; justify-content: flex-end; margin-left: auto; }
.wait { display: inline-flex; }
.btn:disabled { opacity: .5; cursor: default; }
/* the state: a pill, green while a send of this form runs, grey when nothing is sent */
.pill { display: inline-flex; align-items: center; gap: 7px; padding: 2px 12px 2px 9px; border-radius: 12px; font-size: 12px; white-space: nowrap;
  background: color-mix(in srgb, var(--fg) 9%, var(--panel)); color: var(--muted); border: 1px solid var(--edge); }
.dot { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--muted); }
.pill.on { background: color-mix(in srgb, var(--ok) 22%, var(--bg)); color: color-mix(in srgb, var(--ok) 30%, var(--strong)); font-variant-numeric: tabular-nums; }
.pill.on .dot { background: var(--ok); }
.pill.on b { font: 700 12px var(--ui); color: var(--strong); text-transform: uppercase; letter-spacing: .04em; }
/* nothing listens on the port the form sends to: an amber row with Listen on udp/N */
.warnrow { display: flex; align-items: center; gap: 8px; padding: 5px 12px; border-radius: 6px; border: 1px solid var(--edge); font-size: 12px;
  background: color-mix(in srgb, var(--amber) 16%, var(--bg)); color: color-mix(in srgb, var(--amber) 22%, var(--strong)); }
.warnrow .dot { background: var(--amber); }
.warnrow .btn { margin-left: auto; color: inherit; border-color: var(--vscode-contrastBorder, color-mix(in srgb, var(--amber) 55%, var(--bg))); }
#dest:empty { display: none; }
.chips { display: flex; gap: 6px; flex-wrap: wrap; }
.chips:empty, .note:empty { display: none; }
.chip { display: inline-flex; gap: 4px; align-items: center; font-size: 11.5px; padding: 1px 2px 1px 8px; border-radius: 10px;
  background: var(--vscode-badge-background); color: var(--vscode-badge-foreground); }
.chip button { border: 0; background: transparent; color: inherit; cursor: pointer; padding: 0 5px; border-radius: 8px; font-size: 11px; }
.chip button:hover { background: var(--vscode-toolbar-hoverBackground, #8883); }
.chip button:focus-visible { outline: 1px solid var(--accent); }
/* three columns at most (three panels), fewer when narrow: a column is never under 260px nor
   under a third of the width */
.fgrid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, max(260px, (100% - 18px) / 3)), 1fr)); gap: 9px; }
fieldset.panel { display: grid; gap: 4px; margin: 0; min-width: 0; align-content: start; }
/* the title of a panel: in the panel, not on its edge (a floated legend is an ordinary item of the grid) */
legend { float: left; width: 100%; padding: 0; margin: 0 0 3px; }
.fl { display: grid; gap: 2px; font-size: 12px; }
.opt { display: flex; gap: 7px; align-items: flex-start; font-size: 12px; }
.opt input { margin: 2px 0 0; }
/* a Fixed fields row: the field and its value as 2 to 1, at most about 520px and 260px */
.setrow { display: grid; grid-template-columns: minmax(0, 2fr) minmax(90px, 1fr) auto; gap: 6px; max-width: 820px; }
.cmdline { display: flex; gap: 8px; align-items: baseline; font-size: 12px; color: var(--muted); }
.cmdline code { background: var(--vscode-textCodeBlock-background, var(--well)); color: var(--vscode-input-foreground, var(--strong)); padding: 3px 9px; border-radius: 4px; overflow-wrap: anywhere; }
.chhead { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; align-items: baseline; margin-bottom: 6px; }
.chhead .note { font-size: 11.5px; }
.pv #lastSent { margin-bottom: 6px; }
.tablebox { overflow: auto; max-height: 320px; border-radius: 4px; }
table.wc { border-collapse: collapse; width: 100%; font: 12px var(--mono); }
table.wc td, table.wc th { text-align: left; padding: 2px 12px 2px 10px; white-space: nowrap; }
table.wc th { color: var(--strong); font-weight: 600; position: sticky; top: 0; background: var(--well); padding: 3px 12px 3px 10px; }
table.wc tbody tr:nth-child(odd) td { background: color-mix(in srgb, var(--fg) 6%, var(--panel)); }
table.wc tbody tr:hover td { background: var(--soft); }
/* the dialogs: one card, as a modal */
.dialog { display: grid; place-items: start center; padding: 40px 16px; }
.modal { width: min(440px, 100%); background: var(--vscode-editorWidget-background); color: var(--vscode-editorWidget-foreground, inherit);
  border: 1px solid var(--vscode-editorWidget-border, var(--line)); border-radius: 6px; box-shadow: 0 8px 24px var(--vscode-widget-shadow, #0004);
  padding: 14px; display: grid; gap: 9px; }
.modal strong { font-size: 13px; }
.modal label { font-size: 11.5px; color: var(--muted); display: grid; gap: 3px; }
.modal .row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px; }
.modal .field { font-size: 11.5px; color: var(--muted); display: grid; gap: 3px; }
.modal .protos { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.modal .cmd { font: 11px var(--mono); color: var(--muted); border-top: 1px solid var(--line); padding-top: 7px; overflow-wrap: anywhere; }
.acts { display: flex; gap: 8px; justify-content: flex-end; }
`;

/* The page's only script: values up, parts down. Messages to the extension:
   {type: "change", values} after an edit (debounced while typing), {type: "act", act, arg, values}
   for a button ([data-act]); Enter is "ok" in a dialog, Escape is "cancel". From the extension:
   {type: "replace", parts: {id: html}} and {type: "focus", id}. */
const FORM_SCRIPT = `
const vscode = acquireVsCodeApi();
function values() {
  const v = {};
  for (const e of document.querySelectorAll("[data-k]")) {
    const k = e.dataset.k;
    if (e.type === "checkbox") v[k] = e.checked;
    else if (e.type === "radio") { if (e.checked) v[k] = e.value; }
    else v[k] = e.value;
  }
  v.sets = [...document.querySelectorAll("[data-setrow]")].map(r => ({ f: r.querySelector("[data-sf]").value, v: r.querySelector("[data-sv]").value }));
  return v;
}
let timer = null;
const changed = now => { clearTimeout(timer); timer = setTimeout(() => vscode.postMessage({ type: "change", values: values() }), now ? 0 : 250); };
document.addEventListener("input", e => changed(e.target.tagName === "SELECT" || e.target.type === "checkbox" || e.target.type === "radio"));
document.addEventListener("change", e => { if (e.target.tagName === "SELECT" || e.target.type === "checkbox" || e.target.type === "radio") changed(true); });
const markPort = e => { const t = e.value.trim(); e.setAttribute("aria-invalid", String(!(/^[0-9]+$/.test(t) && +t >= 1 && +t <= 65535))); };
document.addEventListener("input", e => { if (e.target.hasAttribute("data-port")) markPort(e.target); });
document.addEventListener("click", e => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  e.preventDefault();
  clearTimeout(timer);
  vscode.postMessage({ type: "act", act: b.dataset.act, arg: b.dataset.arg || "", values: values() });
});
document.addEventListener("keydown", e => {
  if (!document.body.classList.contains("is-dialog")) return;
  if (e.key === "Escape") vscode.postMessage({ type: "act", act: "cancel", values: values() });
  if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); clearTimeout(timer); vscode.postMessage({ type: "act", act: "ok", values: values() }); }
});
window.addEventListener("message", e => {
  const m = e.data || {};
  if (m.type === "replace") for (const [id, html] of Object.entries(m.parts || {})) { const el = document.getElementById(id); if (el) el.innerHTML = html; }
  if (m.type === "focus") { const el = document.getElementById(m.id); if (el) { el.focus(); if (el.select) el.select(); } }
});
const first = document.querySelector("[autofocus]");
if (first) { first.focus(); if (first.select) first.select(); }
`;

/** A whole page: the CSP allows only this page's style and its one script (by nonce). */
function page(title, body, nonce, dialog) {
  return `<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${esc(nonce)}';">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)}</title><style>${STYLE}</style></head>
<body class="${dialog ? "is-dialog" : ""}">${body}<script nonce="${esc(nonce)}">${FORM_SCRIPT}</script></body></html>`;
}

const options = (items, chosen) => items.map(item => {
  const [value, label] = Array.isArray(item) ? item : [item, item];
  return `<option value="${esc(value)}"${value === chosen ? " selected" : ""}>${esc(label)}</option>`;
}).join("");
const rulesOptions = (protocol, names, chosen) =>
  options((names && names.length ? names : [protocol]).map(n => [n, `${n}.rules.ini`]), chosen || protocol);
const acts = ok => `<div class="acts"><button class="btn" data-act="cancel">Cancel</button><button class="btn primary" data-act="ok">${esc(ok)}</button></div>`;

// The dialogs ------------------------------------------------------------------------------

/** "Listen on a port" (and "Add a line to NAME" with `into`): the protocols (none, one or
    several on one port, D-43 point 1: each a chip with ✕, and "+ add a protocol…"), port, rules
    file, and, for a start that is not saved, a saved run to also save the line to. */
function listenParts(d) {
  const chosen = chosenOf(d), choices = listenRulesChoices(d);
  const others = (d.protocols || []).map(p => p.name).filter(name => !chosen.includes(name));
  const chips = chosen.length
    ? chosen.map(name => `<span class="chip">${esc(name)}<button data-act="remove" data-arg="${esc(name)}" aria-label="Remove ${esc(name)}" title="Remove ${esc(name)}">✕</button></span>`).join("")
    : `<span class="note">(none: show the datagrams as bytes)</span>`;
  const add = others.length ? `<select data-k="add" aria-label="Add a protocol">${options([["", "+ add a protocol…"], ...others], "")}</select>` : "";
  return {
    protoBox: `<div class="chips">${chips}</div>${add}`,
    rulesBox: choices.length ? `<label>Rules file<select data-k="rules">${options(choices, d.rules || (chosen.length === 1 ? chosen[0] : ""))}</select></label>` : "",
    cmd: `runs: ${esc(listenCommand(d))}`,
  };
}
function listenForm(d, nonce) {
  const parts = listenParts(d);
  const title = d.into ? `Add a line to ${d.into}` : "Listen on a port";
  const body = `<div class="dialog"><div class="modal" role="dialog" aria-label="${esc(title)}">
    <strong>${esc(title)}</strong>
    <div class="field" role="group" aria-label="Protocols">Protocols<div class="protos" id="protoBox">${parts.protoBox}</div></div>
    <label>Port<input type="text" data-k="port" id="port" value="${esc(d.port)}" placeholder="5007" inputmode="numeric" autofocus></label>
    <div id="rulesBox">${parts.rulesBox}</div>
    ${d.into ? "" : `<label>Also save to a saved run (optional)<input type="text" data-k="save" value="${esc(d.save)}" list="savedNames" placeholder="a name, e.g. lab"><datalist id="savedNames">${(d.savedNames || []).map(n => `<option value="${esc(n)}">`).join("")}</datalist></label>`}
    <div class="cmd" id="cmd">${parts.cmd}</div>
    <div class="error" id="error">${esc(d.error)}</div>
    ${acts(d.into ? "Save and start" : "Start")}</div></div>`;
  return page(title, body, nonce, true);
}

function sendToParts(d) {
  return { cmd: `opens the send form; Start sending runs: ${esc(sendCommand({ protocol: d.protocol || "PROTOCOL", host: d.host, port: d.port, rate: "10" }))}` };
}
function sendToForm(d, nonce) {
  const body = `<div class="dialog"><div class="modal" role="dialog" aria-label="Send to a host and port">
    <strong>Send to a host and port</strong>
    <label>Protocol<select data-k="protocol">${options((d.protocols || []).map(p => p.name), d.protocol)}</select></label>
    <label>Host<input type="text" data-k="host" value="${esc(d.host || "127.0.0.1")}"></label>
    <label>Port<input type="text" data-k="port" id="port" value="${esc(d.port)}" placeholder="6000" inputmode="numeric" autofocus></label>
    <div class="cmd" id="cmd">${sendToParts(d).cmd}</div>
    <div class="error" id="error">${esc(d.error)}</div>
    ${acts("Open")}</div></div>`;
  return page("Send to a host and port", body, nonce, true);
}

/** The dialogs that ask for a name: copy a protocol, a new rules file (a copy), add a protocol
    (the file and its name). Save as a saved run asks in a Quick Pick (savePickItems). */
function nameCommand(d) {
  const name = String(d.name || "").trim() || "NAME";
  if (d.kind === "copyProtocol") return `runs: sirr protocol copy ${d.protocol} ${name} · copies the source, the settings and the rules files; the parser is made again`;
  if (d.kind === "newRules") {
    const from = d.from && d.from !== d.protocol ? ` --from ${d.from}` : "";
    return `runs: sirr rules copy ${d.protocol} ${name}${from} → ${name}.rules.ini; --rules ${name} selects it`;
  }
  const file = String(d.file || "").trim() || "FILE";
  const stem = file.split(/[\\/]/).pop().replace(/\.(hexpat|ksy)$/i, "");
  return `runs: sirr protocol add ${file}${name !== "NAME" && name !== stem ? ` --name ${name}` : ""}`;
}
/** The note of a dialog that asks for a name, in plain words: what the dialog does ("" when the
    command line says enough). */
function nameNote(d) {
  const name = String(d.name || "").trim() || "NAME";
  if (d.kind === "addProtocol") return `SIRR makes the parser and a rules file for ${name}. Nothing listens yet.`;
  return "";
}
/** "Save as a saved run…" in VS Code's box at the top (a Quick Pick): the items for the name
    `typed` (spaces become -, as the dialogs do): the saved runs `files` (/api/saved, kind run) with
    the number of their ports; a typed name that is none of them first, as "NAME · new saved run",
    or, when it is no name (NAME), what a name is. Each item's detail is the command Enter runs
    (`what`: the run's words). `name`: what Enter saves to (null: nothing). Pure. */
function savePickItems(files, typed, what) {
  const name = String(typed || "").trim().replace(/\s+/g, "-");
  const runs = cmd => `Enter runs: sirr saved add ${cmd} run ${what}`;
  const portsOf = f => new Set((f.lines || []).flatMap(l => {
    const args = (l.args || []).map(String), at = args.indexOf("--port");
    return at >= 0 ? String(args[at + 1] || "").split(",").filter(Boolean) : [];
  })).size;
  const known = (files || []).map(f => {
    const n = portsOf(f);
    return { label: f.name, description: f.problem || `${n} port${n === 1 ? "" : "s"}`, detail: runs(f.name), name: f.name };
  });
  if (!name || known.some(k => k.name === name)) return known;
  if (!NAME.test(name)) {
    return [{ label: name, description: "not a name: letters, digits, - and _ only, starting with a letter or digit", alwaysShow: true, name: null }, ...known];
  }
  return [{ label: `${name} · new saved run`, description: "", detail: runs(name), alwaysShow: true, name }, ...known];
}
function nameTitle(d) {
  return { copyProtocol: `Copy protocol ${d.protocol}`,
           newRules: `New rules file of ${d.protocol}`, addProtocol: "Add a protocol" }[d.kind] || "Name";
}
function nameForm(d, nonce) {
  const title = nameTitle(d);
  let fields = "";
  if (d.kind === "addProtocol") {
    fields = `<label>File (.hexpat or .ksy)<span class="row"><input type="text" data-k="file" value="${esc(d.file)}"><button class="btn" data-act="browse">Browse…</button></span></label>
      <label>Name<input type="text" data-k="name" id="name" value="${esc(d.name)}" autofocus></label>
      <span class="note" id="note">${esc(nameNote(d))}</span>`;
  } else {
    fields = `<label>Name of the ${d.kind === "copyProtocol" ? "new protocol" : "new rules file"}<input type="text" data-k="name" id="name" value="${esc(d.name)}" autofocus></label>` +
      (d.kind === "newRules" ? `<label>Copy of<select data-k="from">${rulesOptions(d.protocol, d.rules, d.from)}</select></label>` : "");
  }
  const body = `<div class="dialog"><div class="modal" role="dialog" aria-label="${esc(title)}"><strong>${esc(title)}</strong>${fields}
    <div class="cmd" id="cmd">${esc(nameCommand(d))}</div>
    <div class="error" id="error">${esc(d.error)}</div>
    ${acts(d.kind === "addProtocol" ? "Add" : "Create")}</div></div>`;
  return page(title, body, nonce, true);
}

// The Send panel ---------------------------------------------------------------------------

// D-38: "not saved" in the UI; the state keeps its value "ad hoc".
const originText = o => !o || o === "ad hoc" ? "not saved" : `saved send ${o.file}, line ${o.line}`;

function setRows(s) {
  const fields = s.fields || [];
  const rows = (s.sets || []).map((x, i) => `<div class="setrow" data-setrow="${i}"><select data-sf="${i}">${options(fields.includes(x.f) || !x.f ? fields : [x.f, ...fields], x.f)}</select><input type="text" data-sv="${i}" value="${esc(x.v)}" placeholder="value"><button class="btn" data-act="setdel" data-arg="${i}" aria-label="Remove" title="Remove">×</button></div>`).join("");
  return (rows || `<p class="note">No field is fixed: the values follow the rules file.</p>`) +
    `<div><button class="btn" data-act="setadd"${fields.length ? "" : " disabled"}>+ Fix a field</button></div>`;
}

function previewTable(s) {
  const preview = s.preview || {};
  if (preview.loading && !preview.rows) return `<p class="note">making the messages…</p>`;
  const rows = preview.rows || [];
  if (!rows.length) return `<p class="note ${preview.error ? "bad" : ""}">${esc(preview.error || "no messages")}</p>`;
  const columns = previewColumns(rows, preview.rules, s.sets);
  const cell = (row, path) => row.kind === "truncated" ? "—" : esc(path in (row.values || {}) ? JSON.stringify(row.values[path]).replace(/^"|"$/g, "") : "");
  const mark = row => row.kind === "truncated" ? `<span class="bad">✗ cut short (${esc(row.note)})</span>`
    : row.kind === "invalid" ? `<span class="warn">⚠ breaks ${esc(row.note)}</span>` : row.note ? `<span class="warn">⚠ ${esc(row.note)}</span>` : "";
  const title = row => esc(Object.entries(row.values || {}).map(([k, v]) => `${k} = ${JSON.stringify(v)}`).join("\n") || row.note || "");
  return `<div class="tablebox"><table class="wc"><thead><tr><th>#</th>${columns.map(c => `<th>${esc(c)}</th>`).join("")}<th></th></tr></thead><tbody>${
    rows.map(row => `<tr title="${title(row)}"><td>${row.number}</td>${columns.map(c => `<td>${cell(row, c)}</td>`).join("")}<td>${mark(row)}</td></tr>`).join("")}</tbody></table></div>` +
    (preview.error ? `<p class="note bad">${esc(preview.error)}</p>` : "");
}

const grouped = text => /^\d+$/.test(text) ? text.replace(/^0+(?=\d)/, "").replace(/\B(?=(\d{3})+(?!\d))/g, ",") : text;

/** D-43 point 3: a form opened from a saved line (`savedLine`: the line as
    sendWords wrote it) whose settings are not the line's any more: Save writes them back. */
const sendChanged = s => typeof s.savedLine === "string" && shellJoin(sendWords(s)) !== s.savedLine;

/** The top line's right end: where the form comes from, Save, the state (a pill: green with
    SENDING and the numbers while a send of this form runs, grey "not sending" else) and the
    primary button (Start sending, or Stop sending while it sends). */
function sendHead(s) {
  const adHoc = !s.origin || s.origin === "ad hoc";
  const target = `→ ${String(s.host || "").trim() || "127.0.0.1"}:${String(s.port || "").trim() || "PORT"}`;
  const save = adHoc ? `<button class="btn" data-act="saveto" title="${esc(`Keep this send in the Send tree, under ${target}`)}">Save</button>`
    : sendChanged(s) ? `<button class="btn" data-act="saveto" title="${esc(`Save these settings to its line, under ${target}`)}">Save</button>` : "";
  const why = "Give the port first: a number between 1 and 65535.";
  // the status text of today ("● 3,412 sent · 10.0/s · 41 s", "● sending · waiting for …") after SENDING
  const numbers = s.sending ? String(s.sending.text || "● sending · waiting for the first datagram").replace(/^●\s*/, "").replace(/^sending\s*·\s*/, "") : "";
  const state = s.sending
    ? `<span class="pill on" title="${esc(`${s.sending.command || ""}\nprocess ${s.sending.pid}`.trim())}"><span class="dot"></span><span class="st"><b>sending</b> · ${esc(numbers)}</span></span>`
    : `<span class="pill"><span class="dot"></span>not sending</span>`;
  const run = s.sending ? `<button class="btn primary" data-act="stop">■ Stop sending</button>`
    : isPort(s.port) ? `<button class="btn primary" data-act="start">▷ Start sending</button>`
    : `<span class="wait" title="${esc(why)}"><button class="btn primary" data-act="start" disabled aria-disabled="true" title="${esc(why)}">▷ Start sending</button></span>`;
  return `<span class="sub">${esc(originText(s.origin))}</span>` + save + state + run;
}

/** D-40 point 2: the line above the preview while a send runs: the number of
    the message sent last. With a seed the messages are known by number; the preview shows the
    first ones (/api/send-preview gives the first messages only). */
function lastSentLine(s) {
  const record = s.sending && s.sending.record;
  const sent = record ? Math.floor(Number(record.sent) || 0) : 0;
  if (sent <= 0) return "";
  const seed = /(?:^|\s)--seed[ =]'?([^\s']+)/.exec(String(s.sending.command || ""));
  return esc(`last sent: #${grouped(String(sent))} · ${seed ? `seed ${seed[1]}: the preview shows the first messages of this send`
    : "the messages are random: the preview shows examples"}`);
}

/** The note of where the messages go (destNote, the form's `dest`): nothing listens on that port
    here: an amber row with "Listen on udp/N" (it listens with the form's protocol); the other
    notes as a muted line. */
const NOTHING_LISTENS = /^Nothing on this computer listens on udp\/(\d+)\./;
function destHtml(s) {
  const text = String(s.dest || "");
  const nothing = NOTHING_LISTENS.exec(text);
  if (nothing) {
    return `<div class="warnrow" role="status"><span class="dot"></span><span>${esc(nothing[0])}</span>` +
      `<button class="btn" data-act="listen" data-arg="${esc(nothing[1])}" title="${esc(`sirr run ${s.protocol} --port ${nothing[1]}`)}">Listen on udp/${esc(nothing[1])}</button></div>`;
  }
  return text ? `<p class="note">${esc(text)}</p>` : "";
}

/** The parts of the Send panel the extension refreshes after an edit. */
function sendParts(s) {
  return { head: sendHead(s), cmd: esc(sendCommand(s)), preview: previewTable(s), dest: destHtml(s), lastSent: lastSentLine(s),
           setsBox: setRows(s), error: esc(s.error || "") };
}

/** The send form: the top line, the note of where the
    messages go, then every setting, always in view, in three panels (Rules and amount, Testing,
    Values), Fixed fields, the command line and the preview. */
function sendForm(s, nonce) {
  const parts = sendParts(s);
  const num = (key, label, hint) => `<label class="fl">${label}<input type="text" data-k="${key}" value="${esc(s[key])}" inputmode="numeric"><span class="sub">${hint}</span></label>`;
  const portBad = !isPort(s.port);
  const protocol = (s.protocolNames || []).length > 1
    ? `<select data-k="protocol" aria-label="Protocol"${s.sourceFile ? ` title="${esc(s.sourceFile)}"` : ""}>${options(s.protocolNames, s.protocol)}</select>`
    : `<strong${s.sourceFile ? ` title="${esc(s.sourceFile)}"` : ""}>${esc(s.protocol)}</strong>`;
  const body = `<div class="form">
    <div class="phead panel">
      <div class="topline">${protocol}<span class="muted">→</span>
        <input type="text" class="host" data-k="host" value="${esc(s.host || "127.0.0.1")}" aria-label="Host" title="Host: 127.0.0.1 is this computer">
        <span class="muted">:</span>
        <input type="text" class="port" data-k="port" data-port value="${esc(s.port)}" placeholder="port" inputmode="numeric" aria-label="Port" aria-required="true" aria-invalid="${portBad}" title="Port: needed, a number between 1 and 65535"${String(s.port || "").trim() ? "" : " autofocus"}>
        <span class="muted">at</span>
        <input type="text" class="rate" data-k="rate" value="${esc(s.rate)}" inputmode="decimal" aria-label="Messages per second" title="Messages per second">
        <span class="muted">/s</span></div>
      <span class="sp"></span>
      <div class="headacts" id="head">${parts.head}</div>
    </div>
    <div id="dest">${parts.dest}</div>
    <p class="note" id="ended"></p>
    <div class="error" id="error">${parts.error}</div>
    <div class="fgrid" id="settings">
      <fieldset class="panel"><legend>Rules and amount</legend>
        <label class="fl">Rules file<select data-k="rules">${rulesOptions(s.protocol, s.rulesFiles, s.rules)}</select><span class="sub">the values follow it, as with sirr run</span></label>
        ${num("count", "Stop after", "messages; empty: until Stop")}</fieldset>
      <fieldset class="panel"><legend>Testing</legend>${num("invalid", "Every Nth message breaks one rule", "0: off")}${num("truncate", "Every Nth message is cut short", "0: off")}</fieldset>
      <fieldset class="panel"><legend>Values</legend>
        <label class="opt"><input type="radio" name="values" data-k="wild" value="" ${s.wild ? "" : "checked"}> Steady, as a device sends (counters count, limits kept, the rest changes rarely)</label>
        <label class="opt"><input type="radio" name="values" data-k="wild" value="1" ${s.wild ? "checked" : ""}> Wild: a new random value for every field</label>
        <label class="fl">Seed<input type="text" data-k="seed" value="${esc(s.seed)}" inputmode="numeric"><span class="sub">the same messages every time</span></label>
        <label class="opt"><input type="checkbox" data-k="keep" value="1" ${s.keep ? "checked" : ""}> Also keep every sent message as files (in SIRR-Data/sent/${esc(s.protocol)}@PORT/)</label></fieldset>
    </div>
    <fieldset class="panel"><legend>Fixed fields</legend><div id="setsBox" style="display:grid;gap:6px">${parts.setsBox}</div></fieldset>
    <div class="cmdline">runs: <code id="cmd">${parts.cmd}</code></div>
    <div class="panel pv"><div class="chhead"><span class="ptitle">The next messages (preview)</span><span class="note">the first messages this command makes, from sirr send's own generator; with a seed exactly these</span></div><p class="note" id="lastSent">${parts.lastSent}</p><div id="preview">${parts.preview}</div></div>
  </div>`;
  return page(`send · ${s.protocol} → ${s.port}`, body, nonce, false);
}

/** Where the messages go, said in plain words: another computer, a port nothing
    here listens on, or a port that listens here (its live view shows them). */
function destNote(s, runs) {
  const host = String(s.host || "127.0.0.1").trim(), port = String(s.port || "").trim();
  if (!isPort(port)) return "";
  if (host !== "127.0.0.1" && host !== "localhost") return `To another computer: nothing arrives here. Watch it there with sirr run ${s.protocol} --port ${port}.`;
  const here = (runs || []).filter(r => Number(r.port) === Number(port));
  if (!here.length) return `Nothing on this computer listens on udp/${port}. To watch it here: sirr run ${s.protocol} --port ${port}.`;
  return `udp/${port} listens on this computer (${here.map(r => r.protocol || "no protocol").join(", ")}): the messages arrive in its live view.`;
}

/** The form's values (from the page's script) merged into a send state. */
function mergeSendValues(s, v) {
  const next = { ...s };
  for (const key of ["rules", "host", "port", "rate", "count", "invalid", "truncate", "seed"]) if (key in v) next[key] = v[key];
  if ("wild" in v) next.wild = Boolean(v.wild);
  if ("keep" in v) next.keep = Boolean(v.keep);
  if (Array.isArray(v.sets)) next.sets = v.sets;
  return next;
}

const FORMS = { esc, shellWord, shellJoin, chosenOf, listenRules, listenRulesChoices, mergeListenValues, removeListenProtocol,
                listenWords, listenCommand, listenBody, isPort, NAME, sendBody, sendWords, sendCommand, sendProblem,
                sendStateOfArgs, previewColumns, page, listenForm, listenParts, sendToForm, sendToParts, nameForm,
                nameCommand, nameNote, nameTitle, savePickItems, sendForm, sendParts, mergeSendValues, destNote, destHtml, setRows, previewTable, originText,
                sendHead, lastSentLine, sendChanged };
if (typeof module !== "undefined") module.exports = FORMS;
