// @ts-check
/* The live view: a run's session being recorded now, in a session tab
   (D-38: "demo@5001 · live"). A start from VS Code opens one tab per port (setting sirr.openLiveOnStart); a
   click on a port that listens in Monitor opens it; the status bar item opens it
   (a pick list when several run). D-43 point 2: the tab of a port with several
   protocols is one live Together tab of them. A port that starts again
   shows its new session in its ended live tab (liveViewToReuse), not in a new tab. */
"use strict";

const vscode = require("vscode");
const { uiIconUris } = require("./icons");
/** D-44: a UI icon (media/icons/ui/) for a Quick Pick item. */
const uiIcon = name => uiIconUris(vscode, vscode.Uri.file(require("path").join(__dirname, "..")), name);
const { liveTabsPlan, portOfRun, sessionTitle, originText, sessionMoves } = require("./helpers");

/* The longest wait for the session of a run matches the control API's longest wait
   for a start (START_WAIT_SECONDS, 30 s). After LISTEN_MS (the whole wait before) it goes on only
   while the run's port listens, so that a run that ended is told at once; after PROGRESS_MS the
   status bar shows that SIRR waits. */
const WAIT_MS = 30000, LISTEN_MS = 3000, PROGRESS_MS = 1000, STEP_MS = 200;

/** Whether the port of a run listens now (a run of it has a running file).
    @param {import("./api").Api} api */
async function portListens(api, run) {
  const port = portOfRun(run);
  if (port === null) return false;
  try { return ((await api.get("running")).runs || []).some(r => Number(r.port) === port); }
  catch (error) { return false; }  // the server is gone
}

/** The session a run records now: its folder may come a moment after its running file.
    @param {import("./api").Api} api */
async function runningSession(api, run, waitMs = WAIT_MS) {
  let done = () => {};
  const finished = new Promise(resolve => { done = resolve; });
  let shown = false;
  try {
    for (let waited = 0; ; waited += STEP_MS) {
      let sessions = [];
      try { sessions = (await api.get("list", { path: run })).sessions || []; } catch (error) { /* not there yet */ }
      const running = sessions.find(s => s.running);
      if (running) return `${run}/${running.name}`;
      if (waited >= waitMs) return null;
      if (waited >= LISTEN_MS && !(await portListens(api, run))) return null;
      if (waited >= PROGRESS_MS && !shown) {
        shown = true;
        vscode.window.withProgress({ location: vscode.ProgressLocation.Window, title: `SIRR: waiting for the session of ${run}…` }, () => finished);
      }
      await new Promise(resolve => setTimeout(resolve, STEP_MS));
    }
  } finally { done(); }
}

const runOfPath = path => String(path).split("/")[0];

/** One live tab for each port: the open view in which a start (or a click
    on a port) shows its new live sessions, instead of a new tab. `views`: the open views, each
    {id, liveView, paths}: `liveView` when it was opened as a live view (by a start, a click on a
    port or the status bar item, New session or Reset), not from Recordings. `next`: the new
    live session paths ("meter@5005/2026…"). `listed`: the sessions of each run of `next`, newest
    first, as /api/list answers them ({"meter@5005": [{name}, …]}). A view is reused only when it
    is a live view of the same runs and shows, for each run, its last session before the new one
    (never an older one), or a session that ended without a message and so is gone, when it is
    newer than every session kept. That session has ended: a run records one session at a time (so a tab
    that does not look, hidden behind another, need not have seen the end yet). The first such
    view's id, else null. Pure. */
function liveViewToReuse(views, next, listed) {
  const nextPaths = (next || []).map(String), runs = nextPaths.map(runOfPath);
  if (!runs.length || new Set(runs).size !== runs.length) return null;
  const rows = run => ((listed || {})[run] || []).filter(s => s && s.name);
  const before = run => {
    const now = nextPaths[runs.indexOf(run)];
    const row = rows(run).find(s => `${run}/${s.name}` !== now);
    return row ? `${run}/${row.name}` : null;
  };
  /* The run's last session before the new one; or a session that is gone (SIRR keeps no session
     that ended without a message) and is newer than every other kept session of the run (the
     names are start times: their order is the time order). */
  const last = path => {
    const run = runOfPath(path), previous = before(run);
    if (path === previous) return true;
    if (path === nextPaths[runs.indexOf(run)] || rows(run).some(s => `${run}/${s.name}` === path)) return false;
    return previous === null || String(path).split("/")[1] > previous.split("/")[1];
  };
  for (const view of views || []) {
    if (!view || !view.liveView) continue;
    const paths = (view.paths || []).map(String), mine = paths.map(runOfPath);
    if (paths.length !== runs.length || new Set(mine).size !== mine.length || !mine.every(run => runs.includes(run))) continue;
    if (paths.every(last)) return view.id;
  }
  return null;
}

/** The view to reuse for the new live sessions `next` (liveViewToReuse); the server is asked for
    the sessions of the runs only when a live view of the same runs, not of `next`, is open. Null
    when none (or the server does not answer).
    @param {import("./api").Api} api */
async function reusableView(api, views, next) {
  const runs = next.map(runOfPath);
  const maybe = views.filter(v => v.liveView && v.paths.length === runs.length && v.paths.every(p => runs.includes(runOfPath(p)) && !next.includes(p)));
  if (!maybe.length) return null;
  const listed = {};
  try {
    await Promise.all(runs.map(async run => { listed[run] = (await api.get("list", { path: run })).sessions || []; }));
  } catch (error) { return null; }  // the server is gone: a new tab, as before
  return liveViewToReuse(maybe, next, listed);
}

/** @param {import("./api").Api} api @param {vscode.OutputChannel} output @param {import("./session").SessionTabs} sessions */
function createLive(api, output, sessions) {
  const runningOf = (run, waitMs = WAIT_MS) => runningSession(api, run, waitMs);

  /** Open the live session of a run name (meter@5005, port-5005-unmatched):
      the run's ended live tab that shows its last session shows the new one instead (one live
      tab for each port); a tab opened from Recordings is never changed. */
  async function openRun(run) {
    const session = await runningOf(run);
    if (!session) { vscode.window.showInformationMessage(`SIRR: ${run} records no session now (it may have ended).`); return; }
    // D-38: the run's name (demo@5001 · live): two protocols on a shared port get two titles.
    const title = sessionTitle(session, { live: true });
    if (!sessions.tabs.has(session)) {
      const reuse = await reusableView(api, sessions.liveViews(), [session]);
      if (reuse && sessions.showIn(reuse, session, title)) return;
    }
    sessions.open(session, title, { live: true });
  }

  /** The live views of a plan of liveTabsPlan: a run's own, or a live Together view (`title`:
      its name when the plan has none). */
  async function openPlan(plan, title) {
    for (const tab of plan) {
      if (tab.run) await openRun(tab.run);
      else if (sessions.togetherTabs) await sessions.togetherTabs.ofRuns(tab.runs, tab.title || title, run => runningOf(run));
      else await openRun(tab.runs[0]);
    }
  }

  /** After a start from VS Code: the live tab of each port, when the setting says so. */
  async function openStarted(answer) {
    if (!answer || !Array.isArray(answer.runs)) return;
    if (!vscode.workspace.getConfiguration("sirr").get("openLiveOnStart", true)) return;
    // D-34 rule 6: one live tab per port (D-43 point 2: a port with several
    // protocols is one live Together tab of them), or (setting) one live Together tab for the start.
    const together = vscode.workspace.getConfiguration("sirr").get("liveTabs", "perPort") === "together";
    await openPlan(liveTabsPlan(answer.runs, together), answer.saved || [...new Set(answer.runs.map(portOfRun))].join(", "));
  }

  /** D-43 point 2: a click on a port row: one live view of the port, its
      protocols together ("Together · udp/5005 · live"); a port with one protocol its own, one
      without a protocol its unmatched session (D-23). */
  async function openPort(port) {
    let runs = [];
    try { runs = (await api.get("running")).runs || []; } catch (error) { /* the server is gone */ }
    const names = runs.filter(r => Number(r.port) === Number(port)).map(r => r.name);
    if (!names.length) { vscode.window.showInformationMessage(`SIRR: udp/${port} does not listen now.`); return; }
    await openPlan(liveTabsPlan(names), `udp/${port}`);
  }

  /** The status bar item (D-34): what listens, each run to open or to stop. */
  async function pick() {
    let runs = [];
    try { runs = (await api.get("running")).runs || []; } catch (error) { /* the server is gone */ }
    if (!runs.length) {
      const choice = await vscode.window.showQuickPick([{ label: "Listen on a port…", iconPath: uiIcon("add"), run: null }], { placeHolder: "Nothing listens on this computer" });
      if (choice) vscode.commands.executeCommand("sirr.start");
      return;
    }
    const items = runs.flatMap(run => [
      { label: `${run.name}`, iconPath: uiIcon("broadcast"), description: `${run.rules_file ? `${run.rules_file} · ` : ""}${originText(run)} · open the live view`, detail: run.command, run, stop: false },
      { label: `Stop udp/${run.port}`, iconPath: uiIcon("debug-stop"), description: `sirr stop --port ${run.port}; the session is kept`, run, stop: true }]);
    const choice = await vscode.window.showQuickPick(items, { placeHolder: "What listens on this computer" });
    if (!choice) return;
    if (choice.stop) vscode.commands.executeCommand("sirr.stop", { data: choice.run });
    else await openRun(choice.run.name);
  }

  /** After a save or a reset (s, r) the live views of the ended sessions show the
      next ones: each session tab is opened again on its next session in its place (its selected
      field kept) and the old tab closes; a live Together tab follows too (TogetherTabs.follow).
      The active tab is moved last, so that it keeps the focus. */
  async function follow(answer) {
    const moves = sessionMoves(answer);
    const open = moves.filter(([from]) => sessions.tabs.has(from));
    open.sort(([a], [b]) => Number(sessions.tabs.get(a).panel.active) - Number(sessions.tabs.get(b).panel.active));
    for (const [from, to] of open) {
      const tab = sessions.tabs.get(from);
      if (!tab) continue;
      const column = { viewColumn: tab.panel.viewColumn, preserveFocus: !tab.panel.active };
      sessions.open(to, sessionTitle(to, { live: true }), { live: true, column });
      if (tab.field) sessions.selectField(to, tab.field);
      tab.panel.dispose();  // the next session's tab is open: closing this one asks nothing
    }
    if (sessions.togetherTabs && moves.length) sessions.togetherTabs.follow(new Map(moves));
  }

  /** The live views of a port stop (or start again) asking the server, so that no
      file of an ended session is open while a reset moves it into the trash (Windows refuses
      to move a folder with an open file). */
  function quiet(port, on) {
    for (const tab of sessions.tabs.values()) {
      if (portOfRun(String(tab.path).split("/")[0]) === port) tab.panel.webview.postMessage({ type: "visible", visible: on ? false : tab.panel.visible });
    }
    if (sessions.togetherTabs) sessions.togetherTabs.quiet(port, on);
  }

  return { openRun, openStarted, openPort, pick, follow, quiet, runningSession: runningOf };
}

module.exports = { createLive, runningSession, liveViewToReuse, reusableView };
