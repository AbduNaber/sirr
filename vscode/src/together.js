// @ts-check
/* Together (D-34): the sessions of one start side by side, in a webview tab
   (media/together.js). For a recorded session: the sessions of the other protocols and
   ports that overlap it (/api/together). Live: every session of a saved run that listens
   now ("Together (live)" on a saved run, or the setting sirr.liveTabs = "together"). */
"use strict";

const vscode = require("vscode");
const { nonce } = require("./formPanel");
const { logLookTimes, uiIconInline } = require("./session");

/** No right-click menu (the bar, the timeline, the header of the columns): not even Cut, Copy, Paste. */
const NO_MENU = `data-vscode-context='{"preventDefaultContextMenuItems":true}'`;
const { sessionDate, savedNameOf, portOfRun } = require("./helpers");
const { runningSession, reusableView } = require("./live");
const { iconUris } = require("./icons");

function togetherHtml(nonceText, cspSource, uri) {
  return `<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${cspSource} 'unsafe-inline'; script-src 'nonce-${nonceText}';">
<link rel="stylesheet" href="${uri("session.css")}"><link rel="stylesheet" href="${uri("together.css")}">
</head><body><div class="app">
  <div class="bar" id="bar" data-vscode-context='{"preventDefaultContextMenuItems":true}'><span class="mut">Loading…</span></div>
  <canvas class="tl" id="tl" data-vscode-context='{"preventDefaultContextMenuItems":true}' role="img" aria-label="One lane for each session. Click: that moment."></canvas>
  <div class="tbody"><div class="tleft" id="left"><div class="head"><span>time</span><span>session</span><span>#</span><span></span></div>
    <div class="list" id="list" tabindex="0"><div class="spacer" id="spacer"></div></div></div>
    <div class="tright"><div class="sec" ${NO_MENU}><span>Messages</span><span class="r">
      <button class="ib" data-a="expand" title="Expand all (e)" aria-label="Expand all (e)">${uiIconInline("expand-all")}</button><button class="ib" data-a="collapse" title="Collapse all (c)" aria-label="Collapse all (c)">${uiIconInline("collapse-all")}</button></span></div>
    <div class="cols" id="cols"></div></div></div>
</div><script nonce="${nonceText}" src="${uri("look.js")}"></script><script nonce="${nonceText}" src="${uri("together.js")}"></script></body></html>`;
}

/** What g takes in Together; the page reads it (parseTogetherGoTo in media/together.js). */
const TOGETHER_GO_TO = /^\d{1,2}:\d{2}(?::\d{2}(?:\.\d{1,3})?)?$|^[+-]\s*\d[\d,]*$|^[+-]\s*\d+(?:\.\d+)?\s*s$/i;
function togetherGoToValid(text) { return TOGETHER_GO_TO.test(String(text || "").trim()); }

class TogetherTabs {
  /** @param {vscode.ExtensionContext} context @param {import("./api").Api} api @param {import("./session").SessionTabs} sessions */
  constructor(context, api, sessions) {
    this.context = context; this.api = api; this.sessions = sessions;
    /** @type {Map<string, vscode.WebviewPanel>} */ this.panels = new Map();
    /** @type {Map<string, string[]>} the session paths of each Together tab that is live */ this.live = new Map();
    /** @type {Map<string, {paths: string[], title: string}>} what each live Together tab was opened with */ this.opened = new Map();
    /** @type {Map<vscode.WebviewPanel, boolean>} whether a tab's page was told to send its selected message to the Bytes view */
    this.bytesTold = new Map();
    /** @type {Map<vscode.WebviewPanel, string[]>} the session paths of each tab */ this.panelPaths = new Map();
    /** @type {Map<vscode.WebviewPanel, {paths: string[], title: string, live: boolean, moment: any, loading: boolean}>}
        what each tab's page is told to show; a live tab can show new sessions (showIn) */
    this.shown = new Map();
    sessions.togetherTabs = this;
  }

  /** As the session tab's tellBytes: while the Bytes view of SIRR Details is shown,
      the active Together tab sends its selected message, as the active session tab does; the
      other tabs do not. A tab that is no more the active one leaves the view empty, as a session
      tab does (activate). */
  tellBytes() {
    const view = this.sessions.bytesView, wanted = Boolean(view && view.wanted);
    for (const panel of this.panels.values()) {
      const on = wanted && panel.active;
      if (Boolean(this.bytesTold.get(panel)) === on) continue;
      this.bytesTold.set(panel, on);
      panel.webview.postMessage({ type: "bytesWanted", on });
      if (!on && wanted && view && !this.sessions.activeNow) view.set(null);
    }
  }

  /** The active Together tab and, for a menu (`ctx.session`), only when the
      message is one of its sessions; else null. */
  activeFor(ctx) {
    for (const [panel, paths] of this.panelPaths.entries()) {
      if (panel.active) return !ctx || !ctx.session || paths.includes(String(ctx.session)) ? panel : null;
    }
    return null;
  }

  /** p and Show bytes (p) in Together (the session tab's showBytes): the Bytes view comes forward
      and follows Together's selected row (`ctx` of a menu: that message is selected first); the
      tab keeps the keys. Before VS Code 1.106: the bytes document of that message. */
  async showBytes(panel, ctx) {
    if (ctx && ctx.session && ctx.n >= 0) panel.webview.postMessage({ type: "select", path: String(ctx.session), n: Number(ctx.n) });
    const view = this.sessions.bytesView;
    if (view) {
      await view.reveal(() => { if ([...this.panels.values()].includes(panel)) { panel.reveal(panel.viewColumn, false); panel.webview.postMessage({ type: "focus" }); } });
      return;
    }
    if (ctx && ctx.session && ctx.n >= 0) await this.sessions.bytesDocument({ path: String(ctx.session) }, Number(ctx.n));
    else vscode.window.showInformationMessage("SIRR: right-click a message in Together: Show bytes (p) shows its bytes.");
  }

  /** After a save or a reset (s, r) a live Together tab with an ended session opens
      again in its place with the next sessions (`moves`: ended path → next path). */
  follow(moves) {
    for (const [key, shown] of [...this.opened.entries()]) {
      if (!shown.paths.some(p => moves.has(p))) continue;
      const panel = this.panels.get(key);
      const column = panel ? { viewColumn: panel.viewColumn, preserveFocus: !panel.active } : undefined;
      if (panel) { this.panels.delete(key); this.live.delete(key); this.opened.delete(key); panel.dispose(); }
      this.open(key, shown.paths.map(p => moves.get(p) || p), shown.title, { live: true, column });
    }
  }

  /** The live Together tabs with a session of `port` stop (or start again) asking
      the server while a reset moves the ended sessions (SIRR's live.js `quiet`). */
  quiet(port, on) {
    for (const [key, shown] of this.opened.entries()) {
      const panel = this.panels.get(key);
      if (panel && shown.paths.some(p => portOfRun(String(p).split("/")[0]) === port)) panel.webview.postMessage({ type: "visible", visible: on ? false : panel.visible });
    }
  }

  open(key, paths, title, { live = false, moment, column, reuse = false } = {}) {
    const old = this.panels.get(key);
    // The live tab whose sessions are the last ones before the new ones
    // (`reuse`, from reusable) shows the new ones in its place.
    if (old && live && reuse && this.shown.has(old)) { this.showIn(key, old, paths, title); return; }
    // An open tab of the same sessions is shown again; but a tab whose run ended is not the live
    // view of a run that started again on the same port: that one gets a new tab.
    if (old && (!live || this.live.has(key))) { old.reveal(); return; }
    const media = vscode.Uri.joinPath(this.context.extensionUri, "media");
    const panel = vscode.window.createWebviewPanel("sirr.together", title, column || vscode.ViewColumn.Active,
      { enableScripts: true, retainContextWhenHidden: true, enableFindWidget: true, localResourceRoots: [media] });
    panel.iconPath = iconUris(vscode, this.context.extensionUri, live ? "recording" : "session");
    const web = panel.webview;
    const shown = { paths, title, live, moment, loading: false };
    this.shown.set(panel, shown);
    this.loadPage(web);
    this.panels.set(key, panel);
    if (live) this.live.set(key, paths);
    if (live) this.opened.set(key, { paths, title });
    this.sessions.timedViews.add(web);  // Its look times (setting sirr.logLookTimes)
    this.panelPaths.set(panel, paths);
    panel.onDidDispose(() => {
      this.panelPaths.delete(panel); this.bytesTold.delete(panel); this.shown.delete(panel);
      if (this.panels.get(key) !== panel) { this.sessions.timedViews.delete(web); return; }  // Opened again (follow)
      this.panels.delete(key); this.live.delete(key); this.opened.delete(key); this.sessions.timedViews.delete(web);
    });
    // A tab that is not visible does not look; shown again, it looks at once.
    panel.onDidChangeViewState(event => { web.postMessage({ type: "visible", visible: event.webviewPanel.visible }); this.tellBytes(); });
    web.onDidReceiveMessage(async m => {
      if (!m) return;
      // showIn: until the new page is ready, what the old page still sends is not of the new sessions
      if (shown.loading && (m.type === "ended" || m.type === "message")) return;
      if (m.type === "ready") {
        shown.loading = false;
        web.postMessage({ type: "visible", visible: panel.visible });
        if (logLookTimes()) web.postMessage({ type: "lookTimes", on: true });
        web.postMessage({ type: "open", paths: shown.paths, title: shown.title, live: shown.live, moment: shown.moment });
        this.bytesTold.delete(panel); this.tellBytes();
        return;
      }
      // The selected message for the Bytes view (sent only while it is wanted), and p
      if (m.type === "message") { const view = this.sessions.bytesView; if (view && this.bytesTold.get(panel)) view.set({ path: String(m.path), n: Number(m.n), record: m.record }); return; }
      if (m.type === "showBytes") { await this.showBytes(panel, m.session ? { session: m.session, n: m.n } : null); return; }
      if (m.type === "lookTimes") { this.sessions.output.appendLine(String(m.line)); return; }
      if (m.type === "call") {
        try {
          const q = m.query || {};
          const data = m.as === "bytes" ? await this.api.getBytes(m.name, q) : m.as === "text" ? await this.api.getText(m.name, q) : await this.api.get(m.name, q);
          web.postMessage({ type: "reply", id: m.id, ok: true, data });
        } catch (error) { web.postMessage({ type: "reply", id: m.id, ok: false, error: String(error && error.message || error) }); }
        return;
      }
      if (m.type === "openIn") { this.sessions.open(m.path, undefined, { select: m.n }); return; }
      // docs/KEYS.md: g asks here, the page goes there; a jump that finds nothing says so.
      if (m.type === "info") { vscode.window.setStatusBarMessage(`SIRR: ${m.text}`, 3000); return; }
      if (m.type === "goTo") {
        const text = await vscode.window.showInputBox({ title: `Go to a moment of ${panel.title}`, value: "",
          prompt: "A time of day such as 09:12:14, or from the selected row: +5 / -5 rows, +10s / -10s seconds",
          validateInput: v => togetherGoToValid(v) ? null : "Write 09:12:14, +5, -5, +10s or -10s" });
        if (text) web.postMessage({ type: "goto", text });
        return;
      }
      if (m.type === "ended") { this.live.delete(key); panel.title = shown.title.replace(" · live", ""); panel.iconPath = iconUris(vscode, this.context.extensionUri, "session"); }
    });
  }

  /** The page of a Together tab, loaded (again) in its webview. */
  loadPage(web) {
    const media = vscode.Uri.joinPath(this.context.extensionUri, "media");
    web.html = togetherHtml(nonce(), web.cspSource, name => web.asWebviewUri(vscode.Uri.joinPath(media, name)).toString());
  }

  /** One live tab for each port: whether the live tab of `key` shows, for
      each run, its last session before the new live sessions `paths` (live.js's reusableView):
      then it shows them in its place (open's `reuse`). */
  async reusable(key, paths) {
    const panel = this.panels.get(key), shown = panel ? this.shown.get(panel) : null;
    if (!shown || !shown.live) return false;
    return (await reusableView(this.api, [{ id: key, liveView: true, paths: shown.paths }], paths)) === key;
  }

  /** The live tab `panel` of `key` shows the new live sessions `paths` in its place, as a new live
      Together tab would: its title, the recording icon, its page loaded again; it comes forward. */
  showIn(key, panel, paths, title) {
    const shown = this.shown.get(panel);
    if (!shown) return;
    const view = this.sessions.bytesView;
    if (view && view.content && shown.paths.includes(view.content.path)) view.set(null);
    Object.assign(shown, { paths, title, live: true, moment: undefined, loading: true });
    this.live.set(key, paths); this.opened.set(key, { paths, title }); this.panelPaths.set(panel, paths); this.bytesTold.delete(panel);
    panel.title = title;
    panel.iconPath = iconUris(vscode, this.context.extensionUri, "recording");
    this.loadPage(panel.webview);
    this.sessions.output.appendLine(`# ${title}: the tab shows the new live sessions`);
    panel.reveal();
  }

  /** The runs the live Together tabs show (a closed live session tab does not ask
      while one of them shows its run). */
  liveRuns() { return [...this.live.values()].flatMap(paths => paths.map(p => String(p).split("/")[0])); }

  /** The Together tabs of recorded sessions that show the session `path`. */
  withSession(path) {
    return [...this.panels.entries()].filter(([key]) => key.startsWith("rec:") && key.slice(4).split("|").includes(path)).map(([, panel]) => panel);
  }

  /** Together of a recorded (or running) session: it and the sessions that overlap it. */
  async ofSession(path, moment) {
    let found;
    try { found = await this.api.get("together", { path }); } catch (error) { vscode.window.showErrorMessage(`SIRR: ${error && error.message || error}`); return; }
    const paths = (found || []).map(s => s.path);
    if (paths.length < 2) { vscode.window.showInformationMessage(`SIRR: no other session was recorded at the same time as ${path}.`); return; }
    const name = String(path).split("/")[1] || path;  // D-38: "Together · Nov 24 14:29"
    this.open(`rec:${paths.join("|")}`, paths, `Together · ${sessionDate(name)}`, { moment: moment || undefined });
  }

  /** D-38 point 15: Together of a session, wherever it is asked (SessionTabs.together).
      `live`: the session is recorded now; then its start, when it is a saved run that listens,
      gives Together (live) of that saved run. Else Together of the session (`moment`: the time
      to show first). */
  async forSession(path, { live = false, moment } = {}) {
    if (live) {
      let runs = [];
      try { runs = (await this.api.get("running")).runs || []; } catch (error) { /* the server is gone */ }
      const saved = savedNameOf(runs.find(r => r.name === String(path).split("/")[0]));
      if (saved) { await this.ofSavedRun(saved, run => runningSession(this.api, run)); return; }
    }
    await this.ofSession(path, moment);
  }

  /** Together (live) of a saved run that listens now: every session of its lines. */
  async ofSavedRun(name, runSession) {
    let runs = [];
    try { runs = (await this.api.get("running")).runs || []; } catch (error) { /* the server is gone */ }
    const mine = runs.filter(r => savedNameOf(r) === name);
    if (!mine.length) { vscode.window.showInformationMessage(`SIRR: ${name} does not listen now. Start it first (▶).`); return; }
    const paths = (await Promise.all(mine.map(r => runSession(r.name)))).filter(Boolean);
    if (!paths.length) { vscode.window.showInformationMessage(`SIRR: ${name} records no session yet.`); return; }
    const key = `live:${name}`;
    this.open(key, paths, `Together · ${name} · live`, { live: true, reuse: await this.reusable(key, paths) });
  }

  /** The same for the run names a start answered (setting sirr.liveTabs = "together"), and for a
      port with several protocols. */
  async ofRuns(names, title, runSession) {
    const paths = (await Promise.all(names.map(n => runSession(n)))).filter(Boolean);
    const key = `live:${names.join("|")}`;
    if (paths.length) this.open(key, paths, `Together · ${title} · live`, { live: true, reuse: await this.reusable(key, paths) });
  }
}

module.exports = { TogetherTabs, togetherHtml, togetherGoToValid };
