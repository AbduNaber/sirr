// @ts-check
/* The Field view (D-34): a webview view in the panel ("SIRR: Field"). It shows a
   field of the active session tab: its chart, every change, What changes. The field chosen is
   kept per session tab. D-38 point 6: a session tab has one selected field (kept by
   SessionTabs): charting a field here selects it in the tab; a click on a field in the tab's message
   panel is followed here only while this view shows a chart of that tab. "Changes as anomalies" sends the messages in which the field changed to the
   session tab, which counts them as anomalies (marks, the Anomalies filter, n/N). */
"use strict";

const vscode = require("vscode");
const { nonce } = require("./formPanel");

const VIEW_ID = "sirr.field";

function fieldHtml(nonceText, cspSource, scriptUri, styleUri) {
  return `<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${cspSource} 'unsafe-inline'; script-src 'nonce-${nonceText}';">
<link rel="stylesheet" href="${styleUri}">
</head><body><div class="app"><div class="tbar" id="bar" data-vscode-context='{"preventDefaultContextMenuItems":true}'></div><div class="main one" id="main"></div></div>
<script nonce="${nonceText}" src="${scriptUri}"></script></body></html>`;
}

class FieldView {
  /** @param {vscode.ExtensionContext} context @param {import("./api").Api} api @param {import("./session").SessionTabs} sessions */
  constructor(context, api, sessions) {
    this.context = context; this.api = api; this.sessions = sessions;
    /** @type {vscode.WebviewView | null} */ this.view = null;
    this.ready = false;  // the view's page has said "ready" (a message before it may be lost)
    /** @type {Map<string, {field: string | null, delta: boolean, back?: string | null}>} the field chosen in
        each session tab; `back`: the Watch path its chart was opened from (the ← button) */
    this.chosen = new Map();
    /** @type {Map<string, string>} D-53 Watch: the path watched in each session tab */
    this.watched = new Map();
    this.mode = "chart";
    /** @type {string | null} */ this.path = null;
    this.state = null;
    /** @type {{text: string, group: boolean} | null} D-53: the What changes filter to give the
        view with its next "show" (What changes here); kept until the view's page is ready */
    this.wcFind = null;
    sessions.stateListeners.push((path, state) => this.onSession(path, state));
    sessions.fieldListeners.push((path, field, explicit) => {
      if (explicit) { this.mode = "chart"; this.choose(path, field, true); return; }
      if (this.follows(path, field)) this.choose(path, field, false);  // The chart follows the click
    });
    // The session tab asks for all the numbers of As anomalies again.
    sessions.deltaAgainListeners.push(path => { if (this.view && path === this.path) this.view.webview.postMessage({ type: "deltaAgain" }); });
    sessions.deltaListeners.push(path => {
      const c = this.chosen.get(path); if (c) c.delta = false;
      if (this.view && path === this.path) this.view.webview.postMessage({ type: "deltaOff" });
    });
    context.subscriptions.push(vscode.window.registerWebviewViewProvider(VIEW_ID, this, { webviewOptions: { retainContextWhenHidden: true } }));
  }

  /** @param {vscode.WebviewView} view */
  resolveWebviewView(view) {
    this.view = view; this.ready = false;
    const media = vscode.Uri.joinPath(this.context.extensionUri, "media");
    view.webview.options = { enableScripts: true, localResourceRoots: [media] };
    view.webview.html = fieldHtml(nonce(), view.webview.cspSource, view.webview.asWebviewUri(vscode.Uri.joinPath(media, "field.js")),
                                  view.webview.asWebviewUri(vscode.Uri.joinPath(media, "field.css")));
    view.webview.onDidReceiveMessage(message => this.onMessage(message));
    // The view does not look while it is not visible; shown again, it looks at once.
    view.onDidChangeVisibility(() => view.webview.postMessage({ type: "visible", visible: view.visible }));
    view.onDidDispose(() => { this.view = null; this.ready = false; });
  }

  async onMessage(m) {
    if (!m || !this.view) return;
    const web = this.view.webview;
    if (m.type === "ready") { this.ready = true; web.postMessage({ type: "visible", visible: this.view.visible }); this.push(true); return; }
    if (m.type === "call") {
      // `as: "text"` (/api/message for the value at the selected message): the page
      // reads it with parseExactJson, so that integers beyond 2^53 stay exact as in the session tab
      try { web.postMessage({ type: "reply", id: m.id, ok: true, data: m.as === "text" ? await this.api.getText(m.name, m.query || {}) : await this.api.get(m.name, m.query || {}) }); }
      catch (error) { web.postMessage({ type: "reply", id: m.id, ok: false, error: String(error && error.message || error) }); }
      return;
    }
    if (m.type === "pick") { await this.pick(m.path || this.path); return; }
    if (m.type === "view") { this.mode = m.view === "wc" || (m.view === "watch" && this.watched.has(this.path || "")) ? m.view : "chart"; return; }
    // A field chosen in the Watch list: its chart has ← back to that list
    if (m.type === "choose") { this.mode = "chart"; this.choose(m.path, m.field, true, m.from === "watch" ? this.watched.get(m.path) || null : null); return; }
    if (m.type === "selectTs") { this.sessions.tell(m.path, "selectTs", m.ts); return; }
    if (m.type === "selectN") { this.sessions.tell(m.path, "select", m.n); return; }
    if (m.type === "delta") {
      const c = this.chosen.get(m.path) || { field: m.field, delta: false };
      c.delta = Boolean(m.on); this.chosen.set(m.path, c);
      this.sessions.tell(m.path, "delta", c.delta ? { field: m.field, changed: m.changed || [], total: m.total, first: m.first } : null);
      return;
    }
    if (m.type === "changed") {  // a new chart: the session tab's marks follow it while As anomalies is on
      const c = this.chosen.get(m.path);
      if (c && c.delta && c.field === m.field) this.sessions.tell(m.path, "delta", { field: m.field, changed: m.changed || [], total: m.total, after: m.after, first: m.first });
    }
  }

  onSession(path, state) {
    if (!path) return;  // another editor: the view keeps the last session
    const changed = path !== this.path;
    this.path = path; this.state = state;
    if (changed) this.push(true);
    else if (this.view && state) this.view.webview.postMessage({ type: "selection", ts: state.ts, n: state.sel, running: state.running, first: state.first });
  }

  push(reload) {
    if (!this.view) return;
    if (!this.path) { this.view.webview.postMessage({ type: "none" }); return; }
    const c = this.chosen.get(this.path) || { field: null, delta: false };
    const s = this.state || {};
    const watch = this.watched.get(this.path) || null;
    if (this.mode === "watch" && !watch) this.mode = "chart";
    const back = c.back && c.back === watch ? c.back : null;  // the chart was opened from this Watch list
    const find = this.ready ? this.wcFind : null;  // given once, to a page that is ready
    if (find) this.wcFind = null;
    this.view.webview.postMessage({ type: "show", path: this.path, field: c.field, delta: c.delta, view: this.mode, running: s.running,
                                    title: this.path, selTs: s.ts, selN: s.sel, reload, first: s.first, watch, back,
                                    ...(find ? { wcFind: find.text, ...(find.group ? { wcGroup: true } : {}) } : {}) });
    this.view.description = this.mode === "watch" ? `Watch: ${watch}` : c.field || "";
  }

  /** Whether a click on `field` in the message panel of `path` changes the chart:
      only while this view shows a chart of that tab, and not while Changes as anomalies is on
      (its marks would go with a click). */
  follows(path, field) {
    const c = this.chosen.get(path);
    return Boolean(this.view && this.path === path && this.mode === "chart" && c && c.field && c.field !== field && !c.delta);
  }

  /** Show a field of a session in the view (and the view); it becomes the tab's selected field.
      `back`: the Watch path the field was chosen from, else null (no ← button). */
  async choose(path, field, reveal, back = null) {
    if (!path) return;
    this.sessions.selectField(path, field);
    const old = this.chosen.get(path);
    if (old && old.delta && old.field !== field) this.sessions.tell(path, "delta", null);  // As anomalies follows the field
    this.chosen.set(path, { field, delta: false, back });
    this.path = path;
    if (reveal) await this.reveal();
    this.push(true);
  }

  async reveal() {
    if (this.view) { this.view.show(true); return; }
    await vscode.commands.executeCommand(`${VIEW_ID}.focus`);
    const tab = this.sessions.current();
    if (tab) tab.panel.reveal(undefined, false);
  }

  /** Chart a field (f): a quick pick of the session's fields and structures, the tab's selected
      field active. */
  async pick(path) {
    path = path || (this.sessions.current() || {}).path;
    if (!path) { vscode.window.showInformationMessage("SIRR: open a session first."); return; }
    let found;
    try { found = await this.api.get("fields", { path }); } catch (error) { vscode.window.showErrorMessage(`SIRR: ${error && error.message || error}`); return; }
    const items = (found.fields || []).map(f => ({ label: `${"  ".repeat(f.depth || 0)}${f.path}`, description: f.struct ? `structure · ${f.fields} fields` : "", path: f.path }));
    const selected = this.sessions.selectedField(path), active = items.find(item => item.path === selected);
    if (active) active.description = active.description ? `${active.description} · selected` : "selected";
    const choice = await pickOne(items, { title: `Chart a field of ${path}`, placeHolder: "Type a part of the path, for example weight" }, active);
    if (choice) { this.mode = "chart"; await this.choose(path, choice.path, true); }
  }

  async whatChanges() {
    const tab = this.sessions.current(); if (!tab) { vscode.window.showInformationMessage("SIRR: open a session first."); return; }
    this.path = tab.path; this.mode = "wc";
    await this.reveal(); this.push(true);
  }

  /** D-53 point 3, What changes here (the menu of a field in the message panel, also of a row of
      the protocol's structure when the session has no message): What changes of that tab, the
      field's path in its filter box instead of what was there; a path with [*] turns Group [*] on
      (else the user's Group [*] stays). */
  async whatChangesHere(ctx) {
    if (!ctx || !ctx.session || !ctx.field) return this.whatChanges();
    const tab = this.sessions.tabs.get(String(ctx.session)); if (!tab) return this.whatChanges();
    const field = String(ctx.field);
    this.path = tab.path; this.mode = "wc";
    this.wcFind = { text: field, group: field.includes("[*]") };
    await this.reveal(); this.push(true);
  }

  /** D-53 Watch, the menu of a field or a structure in the session tab (in a
      message and in the protocol's structure): one field (a leaf whose path has no [*]) opens its
      chart, as Chart this field; a structure or a [*] path (all its items) opens the Watch list of
      the fields in it that changed. The path watched is kept per session tab. */
  async watch(ctx) {
    if (!ctx || !ctx.session || !ctx.field) return;
    const tab = this.sessions.tabs.get(String(ctx.session)); if (!tab) return;
    const field = String(ctx.field);
    if (watchOpens(field, Boolean(ctx.branch)) === "chart") { this.mode = "chart"; await this.choose(tab.path, field, true); return; }
    this.watched.set(tab.path, field);
    this.path = tab.path; this.mode = "watch";
    await this.reveal(); this.push(true);
  }

  /** Changes as anomalies (d) of the tab's selected field: the view knows the
      field's changes (it charts the field first when it shows another); it answers with "delta".
      From a menu (a field of the message panel, a row of What changes), `ctx`
      names the tab and the field, which becomes its selected field first. */
  async toggleDelta(ctx) {
    const tab = ctx && ctx.session ? this.sessions.tabs.get(String(ctx.session)) : this.sessions.current(); if (!tab) return;
    if (ctx && ctx.field) this.sessions.selectField(tab.path, String(ctx.field));
    const field = this.sessions.selectedField(tab.path);
    if (!field) { vscode.window.showInformationMessage("SIRR: choose a field first (click it in the message panel, or f): Changes as anomalies counts the messages in which it changed."); return; }
    const c = this.chosen.get(tab.path);
    if (!c || c.field !== field) { this.mode = "chart"; await this.choose(tab.path, field, true); }
    else if (this.mode !== "chart" || this.path !== tab.path) { this.mode = "chart"; this.path = tab.path; await this.reveal(); this.push(true); }
    if (this.view) this.view.webview.postMessage({ type: "toggleDelta" });
  }
}

/** What Watch opens for a path of the field menu: "chart" for one field (a leaf
    whose path has no [*]), "watch" for a structure (`branch`) or a [*] path. */
function watchOpens(field, branch) { return !branch && !String(field).includes("[*]") ? "chart" : "watch"; }

/** A quick pick of one item with `active` the active one (showQuickPick cannot set it). */
function pickOne(items, options, active) {
  if (!active) return vscode.window.showQuickPick(items, { ...options, matchOnDescription: false });
  return new Promise(resolve => {
    const quick = vscode.window.createQuickPick();
    quick.title = options.title; quick.placeholder = options.placeHolder; quick.items = items; quick.activeItems = [active];
    let done = false;
    quick.onDidAccept(() => { done = true; resolve(quick.selectedItems[0] || quick.activeItems[0]); quick.hide(); });
    quick.onDidHide(() => { if (!done) resolve(undefined); quick.dispose(); });
    quick.show();
    quick.activeItems = [active];
  });
}

module.exports = { FieldView, fieldHtml, watchOpens, VIEW_ID };

/** The commands of the Field view (f, w, d in the session tab; the field menu's Watch). */
function registerFieldCommands(context, field) {
  context.subscriptions.push(
    vscode.commands.registerCommand("sirr.session.chartField", () => field.pick()),
    vscode.commands.registerCommand("sirr.session.whatChanges", () => field.whatChanges()),
    vscode.commands.registerCommand("sirr.session.changesAsAnomalies", ctx => field.toggleDelta(ctx)),
    // Chart this field (f), the menu of a field of the message panel: as its ∿.
    vscode.commands.registerCommand("sirr.session.chartThisField", ctx => {
      if (!ctx || !ctx.session || !ctx.field) return field.pick();
      field.mode = "chart";
      return field.choose(String(ctx.session), String(ctx.field), true);
    }),
    // D-53 point 3: What changes here, the menu of a field of the message panel or the structure
    vscode.commands.registerCommand("sirr.session.whatChangesHere", ctx => field.whatChangesHere(ctx)),
    // D-53 Watch: a field's chart, or the list of the fields of a structure that changed
    vscode.commands.registerCommand("sirr.session.watch", ctx => field.watch(ctx)));
}
module.exports.registerFieldCommands = registerFieldCommands;
