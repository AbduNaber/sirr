// @ts-check
/* The rules preview: a rules file of a protocol as decision tables, beside the
   editor, as Markdown's preview is. The tables are `sirr rules check PROTOCOL --rules NAME
   --table --json`: one per field, one column per condition field, one row per alternative of
   a rule, and one row per gap (condition values no rule covers: "not checked"). Saved text is
   checked from the file; while you type, the editor's text (`--stdin`, 500 ms after the last
   change). A click on a row goes to its rule's line; the field the cursor is in is marked.

   The page is `previewHtml()`; what it shows is `renderPreview()`, a pure function that the
   page's script carries too, so that both can be checked without VS Code. */
"use strict";

const vscode = require("vscode");
const path = require("path");
const { iconUris } = require("./icons");
const { ruleSection, isRulesDocument } = require("./helpers");  // One reading of a section header

const DEBOUNCE_MS = 500;

/** HTML text. Pure. */
function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/** The page's content for one answer of `sirr rules check --table --json`. Pure (it runs in the
    page too, so it uses nothing from outside but escapeHtml).
    @param {{answer: any, title: string, command: string, unsaved: boolean, current: string | null}} model */
function renderPreview(model) {
  const esc = escapeHtml;
  const answer = model.answer || {};
  const tables = Array.isArray(answer.tables) ? answer.tables : null;
  const problems = Array.isArray(answer.problems) ? answer.problems : [];
  const errors = problems.filter(p => p.severity === "error");
  const ruleName = (id, field) => id.indexOf("#") >= 0 ? "#" + id.slice(id.indexOf("#") + 1) : field;
  const number = value => value === null || value === undefined ? "" : String(value);
  let summary;
  // D-54: the state is a pill at the start of the line, green "OK" or red with the problem
  if (answer.error) summary = `<span class="state bad">${esc(answer.error)}</span>`;
  else if (errors.length) summary = `<span class="state bad">${errors.length} problem${errors.length === 1 ? "" : "s"} found</span>`;
  else summary = `<span class="state ok">OK</span> ${answer.rules || 0} rule${answer.rules === 1 ? "" : "s"} active`;
  const counted = [["warning", problems.filter(p => p.severity === "warning").length], ["note", problems.filter(p => p.severity === "info").length]]
    .filter(([, n]) => n).map(([word, n]) => `${n} ${word}${n === 1 ? "" : "s"}`);
  if (!answer.error && counted.length) summary += ` <span class="muted">(${counted.join(", ")}: see Problems after a save)</span>`;
  const head = `<header><div class="title">Decision tables · ${esc(model.title)}</div>
    <div class="sub"><span class="muted">Made by</span> <code>${esc(model.command)}</code>${model.unsaved ? ' <span class="tag">unsaved text</span>' : ""}</div>
    <div class="sub">${summary}</div></header>`;
  if (!tables) {
    const list = errors.length ? `<ul class="problems">${errors.map(p => `<li data-line="${Number(p.line) || 1}"><span class="ln">line ${Number(p.line) || 1}</span> ${p.section ? `[${esc(p.section)}] ` : ""}${esc(p.message)}</li>`).join("")}</ul>` : "";
    return `${head}<p class="note">No tables: the file cannot be read as rules.</p>${list}`;
  }
  if (!tables.length) {
    return `${head}<p class="note">No rules are switched on in this file yet. Remove the <code>;</code> before a
      <code>[section]</code> and the keys it uses, then save or keep typing: the tables appear here.</p>`;
  }
  const gapCount = table => (table.gaps ? table.gaps.length : 0) + (table.gaps_more || 0);
  const nav = `<nav class="fields" aria-label="Fields">${tables.map((table, index) => {
    const gaps = gapCount(table);
    return `<button class="chip${model.current === table.field ? " current" : ""}" data-jump="${index}" title="${esc(table.field)}${gaps ? `: ${gaps} gap${gaps === 1 ? "" : "s"}` : ""}">${esc(table.field)}${gaps ? ` <span class="badge">${gaps}</span>` : ""}</button>`;
  }).join("")}</nav>`;
  const sections = tables.map((table, index) => {
    const rows = table.rows || [];
    const checks = [["expected", rows.some(r => r.expected && r.expected.length)], ["min", rows.some(r => r.min !== null && r.min !== undefined)],
                    ["max", rows.some(r => r.max !== null && r.max !== undefined)], ["never_decreases", rows.some(r => r.never_decreases)]]
      .filter(([, used]) => used).map(([name]) => name);
    const raw = rows.some(r => r.when);
    const columns = table.columns || [];
    const header = `<tr><th>rule</th>${columns.map(c => `<th>${esc(c)}</th>`).join("")}${raw ? "<th>when</th>" : ""}${checks.map(c => `<th>${esc(c)}</th>`).join("")}</tr>`;
    const value = (row, name) => name === "expected" ? (row.expected || []).join(", ") : name === "never_decreases" ? (row.never_decreases ? "yes" : "") : number(row[name]);
    const body = rows.map(row => `<tr class="rule" data-line="${row.line || ""}" title="${row.line ? `line ${row.line}: ` : ""}[${esc(row.rule.replace("#", " #"))}]">
        <td class="name">${esc(ruleName(row.rule, table.field))}</td>${columns.map(c => `<td>${row.when ? "" : esc(row.cells && row.cells[c] !== undefined ? row.cells[c] : "-")}</td>`).join("")}${raw ? `<td>${esc(row.when || "")}</td>` : ""}${checks.map(c => `<td>${esc(value(row, c) || "-")}</td>`).join("")}</tr>`).join("");
    const firstLine = (rows.find(r => r.line) || {}).line || "";
    const gaps = (table.gaps || []).map(gap => `<tr class="gap" data-line="${firstLine}" title="no rule of ${esc(table.field)} applies here">
        <td class="name">gap</td>${columns.map(c => `<td>${esc(gap[c] !== undefined ? gap[c] : "-")}</td>`).join("")}${raw ? "<td></td>" : ""}<td colspan="${Math.max(1, checks.length)}">not checked</td></tr>`).join("");
    const more = table.gaps_more ? `<tr class="gap"><td colspan="${1 + columns.length + (raw ? 1 : 0) + Math.max(1, checks.length)}">… and ${table.gaps_more} more gaps</td></tr>` : "";
    const unknown = table.gaps === null && columns.length
      ? `<p class="note">Gaps not looked for: the schema is not readable, or there are too many combinations of condition values.</p>` : "";
    return `<section class="dt${model.current === table.field ? " current" : ""}" id="t${index}" data-field="${esc(table.field)}">
      <h2>Decision table · <span class="mono">${esc(table.field)}</span>${gapCount(table) ? ` <span class="warn">⚠ ${gapCount(table)} gap${gapCount(table) === 1 ? "" : "s"}</span>` : ""}</h2>
      <div class="wrap frame"><table><thead>${header}</thead><tbody>${body}${gaps}${more}</tbody></table></div>${unknown}</section>`;
  }).join("");
  return `${head}${nav}<p class="note">One column per condition field, one row per alternative of a rule; a gap is a
    combination no rule covers. Click a row to go to its rule.</p>${sections}`;
}

/** The preview page: the styles (VS Code's theme variables), the script that draws what the
    extension sends, and nothing from the network. Rendered without VS Code too, with a stub
    `acquireVsCodeApi` (vscode/TESTING.md). */
function previewHtml(nonce, cspSource) {
  return `<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}';">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rules preview</title>
<style>
  /* D-54: the page reads as before; the look of D-52 in the session tab's
     measure: a state pill, each table in a thin frame with a dark bold head row and no lines between
     rows. Colours from the theme only (as vscode/media/session.css and src/forms.js): --strong is
     the most contrast to the editor background, --deep the least; in a high-contrast theme
     --vscode-contrastBorder draws the edges. */
  :root { --mono: var(--vscode-editor-font-family, ui-monospace, Menlo, Consolas, monospace); --ui: var(--vscode-font-family, system-ui, sans-serif);
          --bg: var(--vscode-editor-background); --fg: var(--vscode-foreground);
          --strong: var(--vscode-editor-foreground, var(--fg)); --deep: var(--vscode-input-background);
          --edge: var(--vscode-contrastBorder, transparent); --acc: var(--vscode-focusBorder, #007fd4);
          --bd: var(--vscode-panel-border, var(--vscode-widget-border, #8884)); --hov: var(--vscode-list-hoverBackground, #8882);
          --ok: var(--vscode-testing-iconPassed, var(--vscode-charts-green, #388a34)); --err: var(--vscode-errorForeground, #f14c4c); }
  @supports (color: rgb(from red r g b)) {
    /* white on a dark background, black on a light one (and the other way round for --deep) */
    :root { --strong: rgb(from var(--vscode-editor-background) clamp(0, (128 - r) * 8 + 128, 255) clamp(0, (128 - g) * 8 + 128, 255) clamp(0, (128 - b) * 8 + 128, 255));
            --deep: rgb(from var(--vscode-editor-background) clamp(0, (r - 128) * 8 + 128, 255) clamp(0, (g - 128) * 8 + 128, 255) clamp(0, (b - 128) * 8 + 128, 255)); }
  }
  body { margin: 0; padding: 12px 20px 24px; background: var(--vscode-editor-background); color: var(--vscode-editor-foreground, var(--vscode-foreground));
         font: var(--vscode-font-size, 13px)/1.45 var(--ui); }
  code, .mono { font-family: var(--mono); font-size: var(--vscode-editor-font-size, 12px); }
  header { margin-bottom: 8px; }
  .title { font-weight: 600; font-size: 1.15em; font-family: var(--mono); }
  .sub { margin-top: 2px; }
  .muted, .note { color: var(--vscode-descriptionForeground); }
  .note { margin: 6px 0 10px; }
  .state { display: inline-block; margin-right: 4px; padding: 0 8px; border-radius: 10px; border: 1px solid var(--edge); font-size: 11px; font-weight: 600; line-height: 17px; }
  .state.ok { background: color-mix(in srgb, var(--ok) 22%, var(--bg)); color: color-mix(in srgb, var(--ok) 55%, var(--strong)); letter-spacing: .03em; }
  .state.bad { background: color-mix(in srgb, var(--err) 20%, var(--bg)); color: color-mix(in srgb, var(--err) 60%, var(--strong)); }
  .warn { color: var(--vscode-editorWarning-foreground); font-weight: normal; font-size: 0.9em; }
  .tag { padding: 0 6px; border-radius: 2px; background: var(--vscode-badge-background); color: var(--vscode-badge-foreground); font-size: 0.85em; }
  nav.fields { display: flex; flex-wrap: wrap; gap: 4px; margin: 10px 0 4px; }
  .chip { font: 12px var(--mono); color: var(--vscode-foreground); background: var(--vscode-button-secondaryBackground, transparent);
          border: 1px solid var(--vscode-panel-border, transparent); border-radius: 4px; padding: 2px 8px; cursor: pointer; }
  .chip:hover { background: var(--hov); }
  .chip.current { border-color: var(--acc); box-shadow: inset 0 0 0 1px var(--acc); }
  .badge { display: inline-block; min-width: 14px; padding: 0 4px; border-radius: 8px; text-align: center; font-size: 10px;
           background: var(--vscode-editorWarning-foreground); color: var(--vscode-editor-background); }
  section.dt { margin: 14px 0 0; }
  h2 { margin: 0 0 6px; font-size: 1em; font-weight: 600; }
  .frame { border: 1px solid var(--bd); border-radius: 5px; }
  section.dt.current .frame { border-color: var(--acc); box-shadow: 0 0 0 1px var(--acc); }
  table { border-collapse: collapse; font: var(--vscode-editor-font-size, 12px) var(--mono); width: 100%; }
  th, td { text-align: left; padding: 3px 10px; white-space: nowrap; }
  th { color: var(--strong); font: 600 11.5px var(--ui); background: color-mix(in srgb, var(--deep) 45%, var(--bg)); border-bottom: 1px solid var(--edge); }
  tr.rule[data-line]:not([data-line=""]), tr.gap[data-line]:not([data-line=""]) { cursor: pointer; }
  tr.rule:hover td { background: var(--hov); }
  /* high contrast: the hover is an outline (no colour there), as VS Code's lists do */
  tr.rule:hover, .chip:hover { outline: 1px dashed var(--vscode-contrastActiveBorder, transparent); outline-offset: -1px; }
  td.name { color: var(--vscode-symbolIcon-propertyForeground, var(--vscode-textLink-foreground)); }
  tr.gap td { background: var(--vscode-inputValidation-warningBackground, rgba(204, 167, 0, 0.12)); color: var(--vscode-editorWarning-foreground); }
  tr.gap td.name { color: var(--vscode-editorWarning-foreground); font-weight: 600; }
  ul.problems { padding-left: 18px; } ul.problems li { cursor: pointer; margin: 2px 0; } .ln { color: var(--vscode-descriptionForeground); font-family: var(--mono); }
  .wrap { overflow-x: auto; }
</style></head>
<body><main id="root"><p class="note">Checking the rules…</p></main>
<script nonce="${nonce}">
  ${escapeHtml.toString()}
  ${renderPreview.toString()}
  const vscode = acquireVsCodeApi();
  const root = document.getElementById("root");
  let model = (vscode.getState() || {}).model || null;
  const draw = () => {
    if (!model) return;
    root.innerHTML = renderPreview(model);
    vscode.setState({ model });
  };
  const mark = (field, scroll) => {
    model = model && { ...model, current: field };
    for (const element of document.querySelectorAll("[data-field]")) element.classList.toggle("current", element.dataset.field === field);
    for (const element of document.querySelectorAll(".chip")) element.classList.toggle("current", element.title.split(":")[0] === field);
    const section = [...document.querySelectorAll("section.dt")].find(s => s.dataset.field === field);
    if (section && scroll) section.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };
  window.addEventListener("message", event => {
    const message = event.data || {};
    if (message.type === "update") { model = { ...message.model, current: message.model.current ?? (model && model.current) ?? null }; draw(); mark(model.current, false); }
    if (message.type === "field") mark(message.field, true);
  });
  document.addEventListener("click", event => {
    const target = event.target instanceof Element ? event.target : null;
    const jump = target && target.closest("[data-jump]");
    if (jump) { const section = document.getElementById("t" + jump.getAttribute("data-jump")); if (section) { section.scrollIntoView({ block: "start", behavior: "smooth" }); mark(section.dataset.field, false); } return; }
    const row = target && target.closest("[data-line]");
    const line = row ? Number(row.getAttribute("data-line")) : 0;
    if (line) vscode.postMessage({ type: "reveal", line });
  });
  draw();
  vscode.postMessage({ type: "ready" });
</script>
</body></html>`;
}

/** The field whose [section] holds the 0-based `line` of a rules file's text, or null. Pure. */
function fieldAtLine(text, line) {
  const lines = String(text).split(/\r?\n/);
  for (let index = Math.min(line, lines.length - 1); index >= 0; index--) {
    const header = ruleSection(lines[index]);
    if (header) return header.path;
  }
  return null;
}

/** The previews: one panel per rules file, refreshed on save and while typing. */
class RulesPreviews {
  /** @param {vscode.ExtensionContext} context @param {import("./rules").RulesChecker} rules @param {vscode.OutputChannel} output */
  constructor(context, rules, output) {
    this.context = context;
    this.rules = rules;
    this.output = output;
    /** @type {Map<string, {panel: vscode.WebviewPanel, document: vscode.TextDocument, target: {protocol: string, name: string}, timer: any, asked: number, current: string | null}>} */
    this.previews = new Map();
    context.subscriptions.push(
      vscode.workspace.onDidSaveTextDocument(document => this.refresh(document, false)),
      vscode.workspace.onDidChangeTextDocument(event => this.changed(event.document)),
      vscode.window.onDidChangeTextEditorSelection(event => this.follow(event.textEditor)),
      { dispose: () => { for (const preview of this.previews.values()) preview.panel.dispose(); } });
  }

  /** "SIRR: Open Rules Preview to the Side" for the active rules file (or the one given). */
  async open(uri) {
    const editor = vscode.window.activeTextEditor;
    const document = uri instanceof vscode.Uri ? await vscode.workspace.openTextDocument(uri) : editor && editor.document;
    if (!isRulesDocument(document)) {
      vscode.window.showInformationMessage("SIRR: open a rules file (*.rules.ini) of a protocol first.");
      return;
    }
    const key = document.uri.toString();
    const open = this.previews.get(key);
    if (open) { open.panel.reveal(vscode.ViewColumn.Beside, true); return; }
    const target = await this.rules.rulesFileOf(document.fileName);
    if (!target) {
      vscode.window.showWarningMessage(`SIRR: ${path.basename(document.fileName)} is not a rules file of a protocol in the data folder: ` +
                                       "the preview checks it against the protocol's schema (protocols/<p>/<name>.rules.ini).");
      return;
    }
    const panel = vscode.window.createWebviewPanel("sirr.rulesPreview", `Preview ${path.basename(document.fileName)}`,
                                                   { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true },
                                                   { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: [] });
    panel.iconPath = iconUris(vscode, this.context.extensionUri, "rules");
    const nonce = Math.random().toString(36).slice(2) + Date.now().toString(36);
    panel.webview.html = previewHtml(nonce, panel.webview.cspSource);
    const preview = { panel, document, target, timer: null, asked: 0, current: null };
    this.previews.set(key, preview);
    panel.webview.onDidReceiveMessage(message => {
      if (message && message.type === "reveal") this.reveal(preview, Number(message.line) - 1);
      if (message && message.type === "ready") this.refresh(preview.document, preview.document.isDirty);
    });
    panel.onDidDispose(() => { clearTimeout(preview.timer); this.previews.delete(key); });
    this.output.appendLine(`sirr ${commandOf(target).join(" ")}   (rules preview; while typing with --stdin)`);
  }

  changed(document) {
    const preview = this.previews.get(document.uri.toString());
    if (!preview) return;
    clearTimeout(preview.timer);
    preview.timer = setTimeout(() => this.refresh(document, true), DEBOUNCE_MS);
  }

  /** Check again: the file (`unsaved` false) or the editor's text. */
  async refresh(document, unsaved) {
    const preview = this.previews.get(document.uri.toString());
    if (!preview) return;
    clearTimeout(preview.timer);
    preview.document = document;
    const asked = ++preview.asked;
    const answer = await this.rules.tables(preview.target.protocol, preview.target.name, unsaved ? document.getText() : null);
    if (asked !== preview.asked) return; // a newer check was asked for meanwhile
    const command = `sirr ${commandOf(preview.target).join(" ")}${unsaved ? " --stdin" : ""}`;
    const editor = vscode.window.visibleTextEditors.find(e => e.document === document);
    const current = editor ? fieldAtLine(document.getText(), editor.selection.active.line) : preview.current;
    preview.panel.webview.postMessage({ type: "update", model: { answer, title: path.basename(document.fileName), command,
                                                                  unsaved, current } });
  }

  /** The cursor moved in a previewed rules file: mark the field it is in. */
  follow(editor) {
    const preview = editor && this.previews.get(editor.document.uri.toString());
    if (!preview) return;
    const field = fieldAtLine(editor.document.getText(), editor.selection.active.line);
    if (field && field !== preview.current) { preview.current = field; preview.panel.webview.postMessage({ type: "field", field }); }
  }

  /** The Outline's field was clicked: show its table in the preview of that file. */
  showField(uri, field) {
    const preview = this.previews.get(String(uri));
    if (preview && field) { preview.current = field; preview.panel.webview.postMessage({ type: "field", field }); }
  }

  /** A row was clicked: the rule's line in the editor beside the preview. */
  async reveal(preview, line) {
    if (!(line >= 0)) return;
    const visible = vscode.window.visibleTextEditors.find(e => e.document === preview.document);
    const column = visible ? visible.viewColumn : preview.panel.viewColumn === vscode.ViewColumn.One ? vscode.ViewColumn.Two : vscode.ViewColumn.One;
    const editor = await vscode.window.showTextDocument(preview.document, { viewColumn: column, preserveFocus: false });
    const position = new vscode.Position(line, 0);
    editor.selection = new vscode.Selection(position, new vscode.Position(line, editor.document.lineAt(line).text.length));
    editor.revealRange(new vscode.Range(position, position), vscode.TextEditorRevealType.InCenterIfOutsideViewport);
  }
}

/** The words after `sirr` of the check behind the preview. Pure. */
function commandOf(target) {
  return ["rules", "check", target.protocol, ...(target.name !== target.protocol ? ["--rules", target.name] : []), "--table", "--json"];
}

module.exports = { RulesPreviews, renderPreview, previewHtml, escapeHtml, fieldAtLine, commandOf, DEBOUNCE_MS };
