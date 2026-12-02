// @ts-check
/* The session tab (D-34): one webview panel per session, recorded or live.
   The page (media/session.js) asks the control API through here: it gets no address or
   token, and makes no request of its own. The extension keeps what the rest of VS Code
   shows about the active session tab: the status bar item (the selected message; click:
   Go to), the Session view in SIRR Details (only what the tab bar does not show), and the
   bytes of the selected message (the Bytes view in SIRR Details, src/bytes.js;
   before VS Code 1.106 a read-only text document). */
"use strict";

const vscode = require("vscode");
// D-38: "demo@5001 · live", "demo@5001 · Nov 24 14:29"; one form for a date.
const { sessionTitle, sessionDate, askOnClose, closeQuestion, portOfRun, jsonMemberText, prettyJson, fieldKeys, fieldValueText, valueFilterLabel, pointText,
        selectedText, sessionInfoRows, sessionPathOf, eventsQuery, eventList, joinEvents, goToRows, goToMore, ruleHitsRows } = require("./helpers");
const { bytesLines } = require("./bytes");
const { iconUris } = require("./icons");

const VIEW_TYPE = "sirr.session";
const BYTES_SCHEME = "sirr-bytes";
/** The keys of the page that run a command of the extension (the rest the page does itself). */
const KEY_COMMANDS = { g: "sirr.session.goTo", p: "sirr.session.showBytes", f: "sirr.session.chartField", t: "sirr.session.together",
                       d: "sirr.session.changesAsAnomalies", w: "sirr.session.whatChanges" };

/** D-41 point 4: s and r of a live tab, as the terminal's (end this session and start the next;
    after a question, the same into the trash). Their commands are registered elsewhere; they
    get the tab's session `{ session: "<run>/<session>" }`, as the other session commands. */
const LIVE_KEY_COMMANDS = { s: "sirr.session.save", r: "sirr.session.reset" };

/** Whether the live tabs send the times of their looks to the SIRR output channel
    (setting sirr.logLookTimes; off by default, and then the pages measure nothing). */
function logLookTimes() { return Boolean(vscode.workspace.getConfiguration("sirr").get("logLookTimes", false)); }

function nonce() { return Math.random().toString(36).slice(2) + Date.now().toString(36); }

/** No right-click menu at all (the timeline and the chips): not even Cut, Copy, Paste. */
const NO_MENU = `data-vscode-context='{"preventDefaultContextMenuItems":true}'`;

/** D-53: the search box of the message panel, under its title, always shown (media/session.js
    finds the fields; the page never draws it again, so it keeps its text and caret). */
const FIND_BOX = `<div class="find" role="search"><input id="find" type="text" placeholder="Find a field" spellcheck="false" autocomplete="off"
          title="Every word in the path of a field, one of them in its name (box status: box_status). Enter: next, Shift+Enter: previous, Esc: empty"
          aria-label="Find a field"><span class="fcount" id="findCount" aria-live="polite"></span><button class="ib" id="findPrev" data-a="findPrev" title="Previous (Shift+Enter)" aria-label="Previous (Shift+Enter)" disabled>↑</button><button class="ib" id="findNext" data-a="findNext" title="Next (Enter)" aria-label="Next (Enter)" disabled>↓</button></div>`;

/** The page of a session tab; `lookUri`: media/look.js, loaded first. */
function sessionHtml(nonceText, cspSource, scriptUri, styleUri, lookUri) {
  return `<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${cspSource} 'unsafe-inline'; script-src 'nonce-${nonceText}';">
<link rel="stylesheet" href="${styleUri}">
</head><body>
<div class="app">
  <div class="bar" id="bar" ${NO_MENU}><span class="mut">Loading…</span></div>
  <canvas class="tl" id="tl" ${NO_MENU} role="img" aria-label="Timeline of the session: warnings, errors and dropped datagrams. Click: the message at that time."></canvas>
  <div class="body">
    <div class="left">
      <div class="head"><span>#</span><span>time</span><span></span><span>warning, error, or the fields that changed</span></div>
      <div class="list" id="list" tabindex="0" role="listbox" aria-label="Messages"><div class="spacer" id="spacer"></div></div>
      <button class="pill" id="pill" hidden>↓ latest</button>
      <div class="toast" id="note" role="status" hidden></div>
    </div>
    <div class="split" id="split" title="Drag to resize"></div>
    <div class="right">
      <div class="hits" id="hits"></div>
      <div class="sec"><span id="msgTitle">Message</span><span class="r">
        <button class="ib" id="cmpBtn" data-a="compare" title="Compare: marks this message; select another one (or Ctrl+click a row) to see what differs. Again: end it" aria-label="Compare with another message">⇄</button><button class="ib" data-a="expand" title="Expand all (e)" aria-label="Expand all (e)">${uiIconInline("expand-all")}</button><button class="ib" data-a="collapse" title="Collapse all (c)" aria-label="Collapse all (c)">${uiIconInline("collapse-all")}</button></span>
        ${FIND_BOX}</div>
      <div class="msg" id="msg"></div>
    </div>
  </div>
</div>
<script nonce="${nonceText}" src="${lookUri}"></script>
<script nonce="${nonceText}" src="${scriptUri}"></script>
</body></html>`;
}

/** D-44: a UI icon inline in a page (media/icons/ui/NAME.svg, and its "-light" file for a light
    theme; the page's CSS shows the one that fits the theme: .uic .lt / .dk). */
function uiIconInline(name) {
  const fs = require("fs"), path = require("path");
  const dir = path.join(__dirname, "..", "media", "icons", "ui");
  const dark = fs.readFileSync(path.join(dir, `${name}.svg`), "utf8");
  const lightFile = path.join(dir, `${name}-light.svg`);
  const light = fs.existsSync(lightFile) ? fs.readFileSync(lightFile, "utf8") : dark;
  const tag = (svg, cls) => svg.replace("<svg ", `<svg class="${cls}" width="16" height="16" aria-hidden="true" `);
  return `<span class="uic">${tag(dark, "dk")}${tag(light, "lt")}</span>`;
}

class SessionInfoView {
  constructor() { /** @type {any} */ this.state = null; this._change = new vscode.EventEmitter(); this.onDidChangeTreeData = this._change.event; }
  /** Drawn again only when what it shows changed (not at each selected message). */
  show(state) {
    const key = state ? JSON.stringify([state.path, state.info || null]) : "";
    this.state = state;
    if (key !== this.key) { this.key = key; this._change.fire(undefined); }
  }
  getTreeItem(item) { return item; }
  /** D-38 point 12: only what the tab bar does not show (sessionInfoRows): the
      name, the state, the counts and the start are in the bar and the status bar item. */
  getChildren() {
    const s = this.state;
    if (!s) { const item = new vscode.TreeItem("Open a session"); item.description = "Recordings, or a live view"; return [item]; }
    return sessionInfoRows(s.info).map(row => {
      const item = new vscode.TreeItem(row.label);
      item.description = row.value; item.tooltip = row.tooltip;
      if (row.open) item.command = { command: "sirr.openRules", title: "Open the rules file", arguments: [{ session: s.path }] };
      if (row.copy) item.command = { command: "sirr.copyText", title: "Copy", arguments: [row.value] };
      return item;
    });
  }
}

/** The Rule hits view of SIRR Details: the rules broken in the active session tab, as its list
    was (ruleHitsRows); a click on a rule filters the tab to its messages (sirr.ruleHits.filter),
    the rule that filters is marked; the menu of a rule opens it in the rules file. The tab sends
    its list ("hits") each time it changes; the tab keeps one line that shows this view. */
class RuleHitsView {
  constructor() {
    /** @type {any} the active tab's last "hits" message, or null */ this.state = null;
    this._change = new vscode.EventEmitter(); this.onDidChangeTreeData = this._change.event;
    /** @type {vscode.TreeView<any> | null} set when the view is made (extension.js) */ this.tree = null;
    /** @type {string} its view id (sirr.ruleHits, or sirr.ruleHitsSide without a secondary side bar) */ this.viewId = "sirr.ruleHits";
  }
  /** Drawn again only when what it shows changed. */
  show(state) {
    const key = state ? JSON.stringify([state.path, state.hits, state.info, state.rule, state.noRules]) : "";
    this.state = state || null;
    if (key !== this.key) { this.key = key; this._change.fire(undefined); }
  }
  getTreeItem(item) { return item; }
  getChildren() {
    const path = this.state && this.state.path;
    return ruleHitsRows(this.state).map((row, i) => {
      const item = new vscode.TreeItem(row.label);
      item.id = `${i}:${row.hit || row.label}`;  // a rule keeps its row while its count (in the label) grows
      if (row.description) item.description = row.description;
      if (row.tooltip) item.tooltip = row.tooltip;
      if (row.icon) item.iconPath = iconOfRow(row.icon);
      if (row.context) item.contextValue = row.context;
      if (row.hit) {
        item.command = { command: "sirr.ruleHits.filter", title: "Show only its messages", arguments: [path, row.hit] };
        // the menu's "Open the rule in the rules file" takes {session, field, message}, as the tab's menu gave it
        Object.assign(item, { session: path, field: row.field, message: row.message });
      }
      return item;
    });
  }
  /** The line of the rule hits in a tab: the view comes forward, the tab keeps the focus (as p
      brings Bytes). Shown already: nothing. */
  async reveal(back) {
    if (this.tree && this.tree.visible) return;
    await vscode.commands.executeCommand(`${this.viewId}.focus`);
    back();
  }
}

/** A row's icon: a UI icon of media/icons/ui/ (D-44). */
function iconOfRow(name) {
  const { uiIconUris } = require("./icons");
  return uiIconUris(vscode, vscode.Uri.file(require("path").join(__dirname, "..")), name) || new vscode.ThemeIcon(name);
}

class SessionTabs {
  /** @param {vscode.ExtensionContext} context @param {import("./api").Api} api @param {vscode.OutputChannel} output
      @param {import("./bytes").BytesView | null} [bytesView] the Bytes view in SIRR
      Details (VS Code 1.106 and later); null: the bytes document instead
      @param {RuleHitsView | null} [ruleHits] the Rule hits view in SIRR Details */
  constructor(context, api, output, info, bytesView = null, ruleHits = null) {
    this.context = context; this.api = api; this.output = output;
    this.ruleHits = ruleHits;
    this.bytesView = bytesView;
    if (bytesView) {
      bytesView.onWanted = () => this.tellBytes();
      // Where the fields of the message it shows are (the hover of its dump)
      bytesView.askRanges = (path, n) => this.api.get("field-ranges", { path, n });
      // the card under its dump: the decoded value (the tab's own /api/message, as text for 64-bit
      // values) and the type (/api/schema), asked only when the mouse is on a field
      bytesView.askMessage = (path, n) => this.api.getText("message", { path, n });
      bytesView.askSchema = protocol => this.api.get("schema", { protocol });
    }
    /** @type {Map<string, {panel: vscode.WebviewPanel, state: any, path: string, live: boolean, field: string | null}>}
        `field` is the tab's one selected field (D-38 point 6). */
    this.tabs = new Map();
    /** @type {string | null} the active tab, or the last one (the Field panel follows it) */ this.active = null;
    /** Whether a session tab is the active editor now (the title icons, Bytes) */ this.activeNow = false;
    /** The window closes; a live tab closed now does not ask "Stop recording?". */ this.closing = false;
    /** @type {((path: string, field: string, explicit: boolean) => void)[]} a field selected in the
        message panel (explicit: charted with ∿, else a click on its row) */ this.fieldListeners = [];
    /** @type {((path: string | null, state: any) => void)[]} */ this.stateListeners = [];
    /** @type {((path: string) => void)[]} */ this.deltaListeners = [];
    /** @type {((path: string) => void)[]} */ this.deltaAgainListeners = [];
    this.info = info || new SessionInfoView();
    this.status = vscode.window.createStatusBarItem("sirr.session", vscode.StatusBarAlignment.Right, 200);
    this.status.name = "SIRR: the selected message";
    this.status.command = "sirr.session.goTo";
    this.bytes = new Map();
    const change = new vscode.EventEmitter();
    this.bytesChange = change;
    /** @type {Map<number, (data: any) => void>} the questions asked to the pages (ask) */
    this.asked = new Map(); this.askNo = 0;
    /** @type {Set<vscode.Webview>} the live pages that measure their looks (session tabs, Together) */
    this.timedViews = new Set();
    context.subscriptions.push(vscode.workspace.onDidChangeConfiguration(event => {
      if (!event.affectsConfiguration("sirr.logLookTimes")) return;
      const on = logLookTimes();
      this.output.appendLine(`# look times ${on ? "on: about every 5 s a line for each live view that is shown" : "off"}`);
      for (const web of this.timedViews) web.postMessage({ type: "lookTimes", on });
    }));
    context.subscriptions.push(this.status, change,
      vscode.workspace.registerTextDocumentContentProvider(BYTES_SCHEME, { onDidChange: change.event, provideTextDocumentContent: uri => this.bytes.get(uri.toString()) || "" }));
  }

  /** Open (or reveal) the tab of a session path ("meter@5005/20261119-091200"). */
  open(path, title, { live = false, column, select } = {}) {
    const open = this.tabs.get(path);
    if (open) {
      if (!live && !isLive(open)) open.liveView = false;  // an ended session the user asked for (Recordings): kept as it is
      open.panel.reveal(); if (select != null) this.tell(path, "select", select); return open.panel;
    }
    const media = vscode.Uri.joinPath(this.context.extensionUri, "media");
    const panel = vscode.window.createWebviewPanel(VIEW_TYPE, title || sessionTitle(path), column || vscode.ViewColumn.Active,
      { enableScripts: true, retainContextWhenHidden: true, enableFindWidget: true, localResourceRoots: [media] });
    // SIRR's own icons; a session recorded now has the recording icon, an ended one the session icon.
    panel.iconPath = iconUris(vscode, this.context.extensionUri, live ? "recording" : "session");
    const web = panel.webview;
    this.loadPage(web);
    /* `liveView`: opened as a live view (a start, a click on a port, New
       session, Reset), not from Recordings; only such a tab shows the next session of its run
       (showIn). The tab's `path` can change (showIn): the handlers read it from the tab. */
    const tab = { panel, state: null, path, live, liveView: live, select: select == null ? null : select, field: null };
    this.tabs.set(path, tab);
    this.timedViews.add(web);
    web.onDidReceiveMessage(message => this.onMessage(tab, message));
    panel.onDidChangeViewState(event => {
      // A tab that is not visible does not look; shown again, it looks at once.
      web.postMessage({ type: "visible", visible: event.webviewPanel.visible });
      if (event.webviewPanel.active) this.activate(tab.path); else if (this.active === tab.path) this.activate(null);
    });
    panel.onDidDispose(() => {
      if (this.tabs.get(tab.path) === tab) this.tabs.delete(tab.path);
      this.timedViews.delete(web); if (this.active === tab.path) this.activate(null);
      this.closedLive(tab).then(undefined, () => {});
    });
    this.activate(path);
    return panel;
  }

  /** The page of a session tab, loaded (again) in its webview. */
  loadPage(web) {
    const media = vscode.Uri.joinPath(this.context.extensionUri, "media");
    web.html = sessionHtml(nonce(), web.cspSource, web.asWebviewUri(vscode.Uri.joinPath(media, "session.js")), web.asWebviewUri(vscode.Uri.joinPath(media, "session.css")),
                           web.asWebviewUri(vscode.Uri.joinPath(media, "look.js")));
  }

  /** The open session tabs as live.js's liveViewToReuse takes them. */
  liveViews() {
    return [...this.tabs.values()].map(tab => ({ id: tab.path, liveView: Boolean(tab.liveView), paths: [tab.path] }));
  }

  /** One live tab for each port: the ended live tab of `from` shows the new
      live session `to` in its place, as a new live tab would: its title, the recording icon, its
      page loaded again (nothing of the old session kept: no selected field, no rule hits), and it
      comes forward and is the active tab (the views of SIRR Details, the Field panel and the
      status bar item follow it). The panel, or null when `from` is not open or `to` is. */
  showIn(from, to, title) {
    const tab = this.tabs.get(from);
    if (!tab || this.tabs.has(to)) return null;
    this.tabs.delete(from); this.tabs.set(to, tab);
    Object.assign(tab, { path: to, live: true, liveView: true, state: null, hits: null, field: null, select: null, bytesTold: undefined, loading: true });
    if (this.bytesView && this.bytesView.content && this.bytesView.content.path === from) this.bytesView.set(null);
    tab.panel.title = title;
    tab.panel.iconPath = iconUris(vscode, this.context.extensionUri, "recording");
    this.loadPage(tab.panel.webview);
    this.output.appendLine(`# ${from}: its tab shows the live session ${to}`);
    tab.panel.reveal();
    this.activate(to);
    return tab.panel;
  }

  async onMessage(tab, message) {
    if (!message) return;
    const web = tab.panel.webview;
    // showIn: until the new page is ready, what the old page still sends is not of the tab's session
    if (tab.loading && ["state", "ended", "hits", "message", "field", "fieldFocus"].includes(message.type)) return;
    if (message.type === "ready") {
      tab.loading = false;
      web.postMessage({ type: "visible", visible: tab.panel.visible });
      if (logLookTimes()) web.postMessage({ type: "lookTimes", on: true });
      web.postMessage({ type: "open", path: tab.path, date: sessionDate(String(tab.path).split("/")[1] || "") });
      if (tab.select != null) { web.postMessage({ type: "command", name: "select", arg: tab.select }); tab.select = null; }
      if (tab.field) web.postMessage({ type: "command", name: "selectField", arg: tab.field });
      tab.bytesTold = undefined; this.tellBytes();
      return;
    }
    if (message.type === "call") {
      try {
        const query = { ...(message.query || {}) };
        const data = message.as === "bytes" ? await this.api.getBytes(message.name, query)
          : message.as === "text" ? await this.api.getText(message.name, query) : await this.api.get(message.name, query);
        web.postMessage({ type: "reply", id: message.id, ok: true, data });
      } catch (error) {
        web.postMessage({ type: "reply", id: message.id, ok: false, error: String(error && error.message || error) });
      }
      return;
    }
    if (message.type === "state" || message.type === "ended") {
      tab.state = message;
      if (message.type === "ended") {
        tab.live = false;
        tab.panel.title = sessionTitle(tab.path, { start: message.info && message.info.start });
        tab.panel.iconPath = iconUris(vscode, this.context.extensionUri, "session");
        this.output.appendLine(`# ${tab.path}: the run ended; the session is kept`);
      }
      if (this.active === tab.path) { this.draw(); this.liveContext(); }
      for (const listen of this.stateListeners) listen(tab.path, message);
      return;
    }
    if (message.type === "lookTimes") { this.output.appendLine(String(message.line)); return; }
    // the rule hits of the tab, for the Rule hits view; its line in the tab shows the view
    if (message.type === "hits") { tab.hits = message; if (this.ruleHits && this.activeNow && this.active === tab.path) this.ruleHits.show(message); return; }
    if (message.type === "ruleHits") {
      if (this.ruleHits) await this.ruleHits.reveal(() => tab.panel.reveal(tab.panel.viewColumn, false));
      return;
    }
    if (message.type === "answer") { const answer = this.asked.get(message.id); if (answer) answer(message.data); return; }
    if (message.type === "deltaAgain") { for (const listen of this.deltaAgainListeners) listen(tab.path); return; }
    if (message.type === "deltaOff") { for (const listen of this.deltaListeners) listen(tab.path); return; }
    if (message.type === "info") { vscode.window.setStatusBarMessage(`SIRR: ${message.text}`, 3000); return; }
    if (message.type === "copy") { await vscode.env.clipboard.writeText(String(message.text)); vscode.window.setStatusBarMessage("SIRR: copied", 2000); return; }
    // The part of its message the Bytes view draws (sent only while it is shown)
    if (message.type === "message") { if (this.bytesView && this.activeNow && tab.path === this.active) this.bytesView.set({ path: tab.path, n: Number(message.n), record: message.record, field: tab.field }); return; }
    if (message.type === "field" || message.type === "fieldFocus") {
      this.selectField(tab.path, String(message.path), false);  // the page marked it already
      for (const listen of this.fieldListeners) listen(tab.path, String(message.path), message.type === "field");
      return;
    }
    if (message.type === "key") {
      if (LIVE_KEY_COMMANDS[message.key]) { this.liveKey(tab, message.key); return; }
      const command = KEY_COMMANDS[message.key];
      if (command) vscode.commands.executeCommand(command).then(undefined, () => {});
    }
  }

  activate(path) {
    if (path) this.active = path;
    else if (this.active && !this.tabs.has(this.active)) this.active = null;
    this.activeNow = Boolean(path);
    vscode.commands.executeCommand("setContext", "sirr.sessionActive", Boolean(path));
    if (this.ruleHits) { const tab = path ? this.tabs.get(path) : null; this.ruleHits.show(tab && tab.hits ? tab.hits : null); }
    this.liveContext();
    this.tellBytes();
    if (!path) { this.status.hide(); if (this.bytesView) this.bytesView.set(null); for (const listen of this.stateListeners) listen(null, null); return; }
    this.draw();
    const tab = this.tabs.get(path);
    for (const listen of this.stateListeners) listen(path, tab && tab.state);
  }

  draw() {
    const tab = this.active ? this.tabs.get(this.active) : null;
    const s = tab && tab.state;
    this.info.show(s ? { ...s, path: tab.path } : null);
    if (!s) { this.status.hide(); return; }
    // "#N · time" and the counts in the signs of the rows and the trees (SIGNS)
    this.status.text = selectedText(s, s.sel >= 0 && s.ts != null ? timeOfDay(s.ts) : "");
    this.status.tooltip = `${tab.path}${s.live ? " (live)" : ""}\nClick: go to a message number or a time`;
    this.status.show();
  }

  /** The context key of the editor title icons of a live tab (Stop, Open in a terminal). */
  liveContext() {
    const tab = this.activeNow ? this.current() : null, live = Boolean(tab && isLive(tab));
    if (live !== this.liveSet) { this.liveSet = live; vscode.commands.executeCommand("setContext", "sirr.sessionLive", live); }
  }

  /** While the Bytes view is shown, the active tab's page sends the bytes of its
      selected message (a "message" message) each time it has a new one; the other pages do not. */
  tellBytes() {
    const wanted = Boolean(this.bytesView && this.bytesView.wanted);
    for (const tab of this.tabs.values()) {
      const on = wanted && this.activeNow && tab.path === this.active;
      if (tab.bytesTold === on) continue;
      tab.bytesTold = on;
      tab.panel.webview.postMessage({ type: "command", name: "bytesWanted", arg: on });
    }
    if (this.togetherTabs) this.togetherTabs.tellBytes();  // The active Together tab, the same way
  }

  /** The runs the open live views show: the live session tabs and the live Together tabs. */
  liveRuns() {
    const runs = [...this.tabs.values()].filter(isLive).map(t => String(t.path).split("/")[0]);
    return this.togetherTabs ? [...runs, ...this.togetherTabs.liveRuns()] : runs;
  }

  /** D-38 point 2: a live tab was closed (VS Code tells only after it is
      closed). While its run still records and no other view of it is open, a modal question
      asks whether to stop recording; "Keep recording" is its close button (Esc keeps). Not asked
      when the run has ended, when the window closes (`closing`, or the server is gone) or with
      the setting sirr.askOnCloseLive off. "Stop recording" stops the run's port as ■ does. */
  async closedLive(tab) {
    const run = String(tab.path).split("/")[0];
    const enabled = Boolean(vscode.workspace.getConfiguration("sirr").get("askOnCloseLive", true));
    if (!enabled || this.closing || !isLive(tab)) return;
    let runs;
    try { runs = (await this.api.get("running")).runs || []; } catch (error) { return; }  // the server is gone
    if (!askOnClose({ enabled, closing: this.closing, live: isLive(tab), run, running: runs.map(r => r.name), open: this.liveRuns() })) return;
    const port = portOfRun(run);
    const count = tab.state && Number.isFinite(tab.state.count) ? tab.state.count : undefined;
    const ask = closeQuestion(run, count, runs.filter(r => r.port === port).map(r => r.name));
    const stop = { title: "Stop recording" }, keep = { title: "Keep recording", isCloseAffordance: true };
    const choice = await vscode.window.showWarningMessage(ask.message, { modal: true, detail: ask.detail }, stop, keep);
    if (choice === stop) await vscode.commands.executeCommand("sirr.stop", { data: { port } });
  }

  /** s and r of a page (D-41 point 4): only in a live view; the command gets the tab's session. */
  liveKey(tab, key) {
    if (!isLive(tab)) { vscode.window.showInformationMessage("SIRR: s and r work in a live view."); return; }
    vscode.commands.executeCommand(LIVE_KEY_COMMANDS[key], { session: tab.path }).then(undefined, () => {});
  }

  /** D-38 point 6: the selected field of a session tab (null: none yet). */
  selectedField(path) { const tab = this.tabs.get(path); return tab ? tab.field || null : null; }
  /** Select a field in a tab (a click in its message panel, or charted in SIRR Field); the page
      moves its mark unless it told it (`tellPage` false). */
  selectField(path, field, tellPage = true) {
    const tab = this.tabs.get(path); if (!tab || !field) return;
    const changed = tab.field !== field;
    tab.field = field;
    if (changed && tellPage) this.tell(path, "selectField", field);
    if (changed && this.bytesView) this.bytesView.selectField(path, field);  // its bytes in full colour there
  }

  /** The active tab, or null. */
  current() { return this.active ? this.tabs.get(this.active) || null : null; }

  /** Whether a tab of the session is open (its own tab, or a Together tab with it). */
  isOpen(path) { return this.tabs.has(path) || Boolean(this.togetherTabs && this.togetherTabs.withSession(path).length); }

  /** The session went to the trash: its tab and the Together tabs with it close. */
  closeSession(path) {
    const tab = this.tabs.get(path);
    if (tab) tab.panel.dispose();
    if (this.togetherTabs) for (const panel of this.togetherTabs.withSession(path)) panel.dispose();
  }
  /** Send a command to the active session tab. */
  command(name, arg) { const tab = this.current(); if (tab) tab.panel.webview.postMessage({ type: "command", name, arg }); return Boolean(tab); }
  /** Send a command to the tab of a path. */
  tell(path, name, arg) { const tab = this.tabs.get(path); if (tab) tab.panel.webview.postMessage({ type: "command", name, arg }); }
  /** A question to the page of a path (`arg` gets the id of the answer); resolves
      with its answer, or null when the tab is not open or does not answer within 5 s. */
  ask(path, name, arg = {}) {
    const tab = this.tabs.get(path); if (!tab) return Promise.resolve(null);
    const id = ++this.askNo;
    return new Promise(resolve => {
      const timer = setTimeout(() => { this.asked.delete(id); resolve(null); }, 5000);
      this.asked.set(id, data => { clearTimeout(timer); this.asked.delete(id); resolve(data === undefined ? null : data); });
      tab.panel.webview.postMessage({ type: "command", name, arg: { ...arg, id } });
    });
  }
  /** The tab of a menu's context (`ctx.session`), else the active tab. */
  tabOf(ctx) { return ctx && ctx.session ? this.tabs.get(ctx.session) || null : this.current(); }

  /** Together: the sessions of a start side by side. D-38 point 15: one function
      for t, the menu of a row (at the time of that row), the title icon, the
      palette and a session in Recordings (`arg.data`). A session recorded now whose start is a
      saved run: Together (live) of that saved run; else Together of the session. */
  async together(arg) {
    const path = sessionPathOf(arg, this.active);
    if (!path) { vscode.window.showInformationMessage("SIRR: open a session first."); return; }
    const tab = this.tabs.get(path) || null;
    const live = tab ? isLive(tab) : Boolean(arg && arg.data && arg.data.running);
    const moment = arg && Number.isFinite(arg.ts) ? arg.ts : tab && tab.state ? tab.state.ts : undefined;
    if (this.togetherTabs) await this.togetherTabs.forSession(path, { live, moment });
  }

  /** Copy message as JSON: all the decoded fields of a message (/api/message), as
      the server wrote them (64-bit numbers exact). The session of the menu's
      context (Together: its tab need not be open), else the active tab's. */
  async copyJson(ctx) {
    const current = this.current();
    const path = ctx && ctx.session ? String(ctx.session) : current && current.path;
    if (!path || !ctx || !(ctx.n >= 0)) return;
    try {
      const text = await this.api.getText("message", { path, n: ctx.n });
      const fields = jsonMemberText(text, ["record", "fields"]) ?? jsonMemberText(text, ["record", "partial_fields"]);
      if (fields === undefined || fields === "null") { vscode.window.showInformationMessage(`SIRR: message #${ctx.n + 1} has no decoded fields.`); return; }
      await vscode.env.clipboard.writeText(prettyJson(fields));
      vscode.window.setStatusBarMessage(`SIRR: copied the fields of message #${ctx.n + 1}`, 2000);
    } catch (error) { vscode.window.showErrorMessage(`SIRR: message #${ctx.n + 1}: ${error && error.message || error}`); }
  }

  /** Copy #N = value of a point of the chart in SIRR Field: the message a click
      there selects (the session tab finds it), its time and the field's value in it. */
  async copyPoint(ctx) {
    if (!ctx || !ctx.session || !ctx.field) return;
    if (!this.tabs.has(ctx.session)) { vscode.window.showInformationMessage(`SIRR: open the tab of ${ctx.session} first: its messages give the point.`); return; }
    const at = await this.ask(ctx.session, "pointAt", { ts: ctx.ts });
    if (!at) return;
    try {
      const text = await this.api.getText("message", { path: ctx.session, n: at.n });
      const value = fieldValueText(jsonMemberText(text, ["record", "fields"]) ?? jsonMemberText(text, ["record", "partial_fields"]), ctx.field);
      await vscode.env.clipboard.writeText(pointText(at.n, timeOfDay(at.ts), ctx.field, value));
      vscode.window.setStatusBarMessage(`SIRR: copied #${at.n + 1}`, 2000);
    } catch (error) { vscode.window.showErrorMessage(`SIRR: message #${at.n + 1}: ${error && error.message || error}`); }
  }

  /** D-38 point 11: Show only messages with this value, from the menu of a field:
      the tab's list shows only the messages in which that field (its path, as clicked) has the
      value it has in the message shown. The value is its JSON text in /api/message (cut, not
      parsed: 64-bit numbers stay exact); the page asks /api/value-matches with it and shows it
      in the rule chip ("status.mode = fault ✕"): one filter at a time, Esc clears it. */
  async valueFilter(ctx) {
    const tab = this.tabOf(ctx);
    if (!tab || !ctx || !ctx.field || !(ctx.n >= 0)) { vscode.window.showInformationMessage("SIRR: right-click a field in the message panel of a session tab."); return; }
    const field = String(ctx.field);
    try {
      const text = await this.api.getText("message", { path: tab.path, n: ctx.n });
      const fields = jsonMemberText(text, ["record", "fields"]) ?? jsonMemberText(text, ["record", "partial_fields"]);
      const raw = fields === undefined ? undefined : jsonMemberText(fields, fieldKeys(field));
      if (raw === undefined) { vscode.window.showInformationMessage(`SIRR: ${field} is not in message #${ctx.n + 1}.`); return; }
      this.selectField(tab.path, field);
      this.tell(tab.path, "valueFilter", { field, value: raw, label: valueFilterLabel(field, raw) });
    } catch (error) { vscode.window.showErrorMessage(`SIRR: message #${ctx.n + 1}: ${error && error.message || error}`); }
  }

  /** g, Go to (D-41 point 4: the events in the same list;
      D-45 point 1: every warned message, in a list that grows). One Quick Pick: what is typed
      (a number, a time, +5 / -5, +10s / -10s) as before, and under the empty input the events of
      the session around the selected message (/api/events gives a window; the event at or before
      the selected message is active). A Quick Pick gives no scroll event: when the active item
      comes within 15 items of the first or last event (onDidChangeActive), the next window in
      that direction is loaded and its items added; the active item stays (set again after the
      items change). "Show earlier events…" and "Show later events…" load the next window when
      chosen (for the mouse). Other text filters the events loaded. An event goes to its message,
      as its number typed. A live session: the list grows at its end. At most GO_TO_EMPTY loads in
      a row that add no event (a long part of the session without events) are made alone. */
  async goTo() {
    const tab = this.current(); if (!tab) return;
    const s = tab.state || {};
    const pick = vscode.window.createQuickPick();
    pick.title = `Go to a message of ${tab.path}`;
    pick.placeholder = `#1 to #${Number(s.count || 0).toLocaleString("en-US")}, a time of day such as 09:12:14, +5 / -5 messages, +10s / -10s; or choose an event`;
    pick.matchOnDescription = false;
    let list = null, failed = null, open = true, loading = false, empty = 0, timer = null, sel = s.sel >= 0 ? s.sel : Infinity;
    const hint = { label: "Write #1200, 09:12:14, +5, -5, +10s or -10s", description: "or a word of an event", n: -1, alwaysShow: true };
    const show = () => {
      if (!open) return;
      const value = pick.value.trim();
      if (failed && !list) {
        pick.items = [{ label: "The events are not known", description: String(failed && failed.message || failed), n: -1, alwaysShow: true }];
      } else if (!value) {
        const before = pick.activeItems[0], view = goToRows(list, sel);
        pick.items = view.rows;
        const keep = before && view.rows.includes(before) ? before : view.rows[view.active];
        if (keep) pick.activeItems = [keep];  // again after the items changed: the active item stays
      } else if (goToValid(value)) {
        const typed = { label: `Go to ${value}`, typed: value, alwaysShow: true };
        pick.items = [typed]; pick.activeItems = [typed];
      } else pick.items = [...goToRows(list, sel).rows.filter(item => item.n >= 0 || item.more), hint];  // VS Code filters the events by the text
    };
    const check = () => {  // the next window when the active item is near an end (after the events of a change settle)
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (!open || loading || pick.value.trim() || empty >= GO_TO_EMPTY) return;
        const side = goToMore(list, pick.activeItems[0]);
        if (side) load(side);
      }, 50);
    };
    const load = async side => {
      if (loading || !open || (side !== "around" && !list)) return;
      loading = true; pick.busy = true;
      let again = false;
      try {
        const answer = await this.api.get("events", eventsQuery(tab.path, side, list, sel));
        if (side === "around") list = eventList(answer, timeOfDay);
        else if (answer.removed > 0 || answer.reset) {
          // the oldest data files were removed for the disk limit: new numbers, the list starts again
          const active = pick.activeItems[0];
          if (active && active.n >= 0) sel = Math.max(0, active.n - (answer.removed || 0));
          list = null; again = true;
        } else {
          const count = list.items.length;
          list = joinEvents(list, answer, side, timeOfDay);
          empty = list.items.length > count ? 0 : empty + 1;
        }
      } catch (error) {
        if (!list) failed = error;
        else vscode.window.showWarningMessage(`SIRR: the events of ${tab.path}: ${error && error.message || error}`);
      } finally { loading = false; }
      if (!open) return;
      if (again) { load("around"); return; }
      pick.busy = false; show(); check();
    };
    pick.onDidChangeValue(show);
    pick.onDidChangeActive(check);
    pick.onDidAccept(() => {
      const item = pick.activeItems[0], value = pick.value.trim();
      if (item && item.more) { empty = 0; load(item.more); return; }  // "Show earlier / later events…": the list stays open
      const text = item && item.typed ? item.typed : item && item.n >= 0 ? `#${item.n + 1}` : !item && goToValid(value) ? value : null;
      if (text === null) return;  // the note items: the list stays open
      pick.hide();
      if (this.tabs.get(tab.path) === tab) this.tell(tab.path, "goto", text);
    });
    pick.onDidHide(() => { open = false; clearTimeout(timer); pick.dispose(); });
    show(); pick.show();
    await load("around");
  }

  /** p, Show bytes (D-38 point 12): the Bytes view in SIRR Details comes forward
      and follows the selected message (`n`, from a row's menu, is selected first); the tab keeps
      the keys. Before VS Code 1.106: the bytes document of that message. */
  async showBytes(tab, n) {
    if (!tab) { vscode.window.showInformationMessage("SIRR: open a session first (Recordings, or a live view)."); return; }
    const sel = tab.state ? tab.state.sel : -1;
    if (n >= 0 && n !== sel) this.tell(tab.path, "select", n);
    if (this.bytesView) {
      // the tab keeps the keys: the focus goes back to it (also after the view's page has loaded)
      await this.bytesView.reveal(() => { if (this.tabs.get(tab.path) === tab) { tab.panel.reveal(tab.panel.viewColumn, false); this.tell(tab.path, "focus"); } });
      return;
    }
    await this.bytesDocument(tab, n >= 0 ? n : sel);
  }

  /** The bytes of message `n` as a read-only document beside the tab (before VS Code 1.106);
      the tab keeps the focus and so the keys. */
  async bytesDocument(tab, n) {
    if (!tab || !(n >= 0)) return;
    try {
      const answer = JSON.parse(await this.api.getText("message", { path: tab.path, n }));
      const uri = vscode.Uri.from({ scheme: BYTES_SCHEME, path: `/${tab.path}/#${n + 1}.hex` });
      this.bytes.set(uri.toString(), bytesLines(n, answer.record || {}).join("\n") + "\n");
      this.bytesChange.fire(uri);
      const document = await vscode.workspace.openTextDocument(uri);
      await vscode.window.showTextDocument(document, { viewColumn: vscode.ViewColumn.Beside, preview: true, preserveFocus: true });
    } catch (error) {
      vscode.window.showErrorMessage(`SIRR: the bytes of message #${n + 1}: ${error && error.message || error}`);
    }
  }
}

/** A tab that shows a session recorded now: opened as a live view, or a session of
    Recordings that the page found running (its state says live until the run ends). */
function isLive(tab) { return Boolean(tab.live || (tab.state && tab.state.type !== "ended" && tab.state.live)); }

/** What Go to (g) takes; the page reads it (parseGoTo in media/session.js). */
const GO_TO = /^#?\s*\d[\d,\s]*$|^\d{1,2}:\d{2}|^[+-]\s*\d[\d,]*$|^[+-]\s*\d+(?:\.\d+)?\s*s$/i;
function goToValid(text) { const t = String(text || "").trim(); return GO_TO.test(t) && !/^#?\s*0[0,\s]*$/.test(t); }
/** Loads of Go to's events in a row that add no event, made without a choice of the user. */
const GO_TO_EMPTY = 8;

function timeOfDay(us) {
  const d = new Date(us / 1000), p = (x, n = 2) => String(x).padStart(n, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

/** The commands of the session tab (D-34 rule 4); the keys are handled in the page. */
function registerSessionCommands(context, tabs) {
  const need = name => () => { if (!tabs.command(name)) vscode.window.showInformationMessage("SIRR: open a session first (Recordings, or a live view)."); };
  /** From the menu of a field (`ctx`): that field of that tab first (the page
      selected it already on the right-click); from the palette or a key: the active tab. */
  const onField = name => ctx => {
    if (!ctx || !ctx.session || !tabs.tabs.has(ctx.session)) { need(name)(); return; }
    if (ctx.field) tabs.selectField(ctx.session, String(ctx.field));
    tabs.tell(ctx.session, name);
  };
  const commands = {
    // a rule of the Rule hits view: the tab shows only its messages (again: all), as a click in its
    // list did; the focus goes back to the tab, so that its keys keep working
    "sirr.ruleHits.filter": (path, id) => {
      const tab = path ? tabs.tabs.get(path) : null;
      if (!tab) return;
      tabs.tell(path, "hit", id);
      tab.panel.reveal(tab.panel.viewColumn, false);
    },
    "sirr.session.next": need("next"),
    "sirr.session.previous": need("prev"),
    "sirr.session.nextChange": onField("nextChange"),  // ] (also from a field's menu)
    "sirr.session.previousChange": onField("prevChange"),  // [
    "sirr.session.toggleAnomalies": need("toggleAnomalies"),
    "sirr.session.follow": need("follow"),
    "sirr.session.expandAll": need("expandAll"),
    "sirr.session.collapseAll": need("collapseAll"),
    "sirr.session.goTo": () => tabs.goTo(),
    "sirr.session.together": ctx => tabs.together(ctx),  // Also from a row's menu
    // p, the menu of a row, the title icon and the palette: one function
    "sirr.session.showBytes": ctx => {
      // From the menu of the active Together tab (a row, a column's header, a field): Together's
      const together = ctx && ctx.session && tabs.togetherTabs ? tabs.togetherTabs.activeFor(ctx) : null;
      if (together) return tabs.togetherTabs.showBytes(together, ctx);
      return tabs.showBytes(tabs.tabOf(ctx), ctx && ctx.n >= 0 ? Number(ctx.n) : -1);
    },
    "sirr.copyText": text => { if (text) vscode.env.clipboard.writeText(String(text)); },
    // The copy items of the menus (a field, a row of What changes, a row of the list and of Together)
    "sirr.session.copyValue": ctx => { if (ctx && ctx.value !== undefined) vscode.env.clipboard.writeText(String(ctx.value)); },
    "sirr.session.copyPath": ctx => { if (ctx && ctx.field) vscode.env.clipboard.writeText(String(ctx.field)); },
    "sirr.copyRow": ctx => { if (ctx && ctx.row) vscode.env.clipboard.writeText(String(ctx.row)); },
    "sirr.session.copyJson": ctx => tabs.copyJson(ctx),
    // Select for compare (a row's menu): that message is compared with the selected one
    "sirr.session.compare": ctx => { if (ctx && ctx.session && ctx.n >= 0) tabs.tell(String(ctx.session), "compare", Number(ctx.n)); },
    "sirr.session.showOnlyValue": ctx => tabs.valueFilter(ctx),  // The value filter
    "sirr.field.copyPoint": ctx => tabs.copyPoint(ctx),
    "sirr.openInSessionTab": ctx => {  // a row of Together (its ↗); a field of a column, that field selected too
      if (!ctx || !ctx.session) return;
      tabs.open(String(ctx.session), undefined, { select: ctx.n });
      if (ctx.field) tabs.selectField(String(ctx.session), String(ctx.field));  // a tab that opens new gets it when ready
    },
  };
  for (const [id, run] of Object.entries(commands)) context.subscriptions.push(vscode.commands.registerCommand(id, run));
}

module.exports = { logLookTimes, KEY_COMMANDS, LIVE_KEY_COMMANDS, goToValid, SessionTabs, SessionInfoView, RuleHitsView, registerSessionCommands, sessionHtml, bytesLines, sessionTitle, isLive, VIEW_TYPE,
  uiIconInline };  // Also Together's Expand all, Collapse all
