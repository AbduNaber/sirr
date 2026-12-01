// @ts-check
/* SIRR for VS Code (docs/DECISIONS.md, D-31): a thin view over the control API of `sirr
   report --serve` (D-30). Plain JavaScript, no bundler, no dependency but the VS Code API.
   Every action's command line goes to the Output channel "SIRR" (D-25 rule 1); the status
   bar item shows what listens (D-25 rule 3). */
"use strict";

const vscode = require("vscode");
const { SirrServer, checkVersion, pythonCommand, notFoundHint } = require("./src/server");
const { Api } = require("./src/api");
const { registerCommands } = require("./src/commands");
const { MonitorView, PendingPorts } = require("./src/views/monitor");
const { SendView } = require("./src/views/send");
const { SendsWatch } = require("./src/sendsWatch");
const { RecordingsView } = require("./src/views/recordings");
const { ProtocolsView } = require("./src/views/protocols");
const { ProtocolsDragController, ProtocolsDropController } = require("./src/dnd");
const { RulesChecker } = require("./src/rules");
const { listeningText, originText, isRulesDocument } = require("./src/helpers");
const { localOutline } = require("./src/views/details");
// Hover, completion, Quick Fix and CodeLens for rules files.
const { RulesLanguage } = require("./src/language");
// D-34: the session tab, its commands, and the Session view in SIRR Details.
const { SessionTabs, SessionInfoView, RuleHitsView, registerSessionCommands } = require("./src/session");
// D-38 point 12: the bytes of the selected message in SIRR Details (1.106 and later).
const { BytesView, VIEW_ID: BYTES_VIEW, registerBytesCommands } = require("./src/bytes");
// The Field view in the panel.
const { FieldView, registerFieldCommands } = require("./src/field");
// Together of a recorded session, and live for a saved run.
const { TogetherTabs } = require("./src/together");
// Outlines (SIRR Details and VS Code's own) and the rules preview.
const { OutlineSource, registerSymbols } = require("./src/outline");
const { RulesPreviews } = require("./src/preview");

const EXTENSION_VERSION = require("./package.json").version;
const POLL_MS = 2000;
// The `secondarySidebar` view container needs a recent VS Code: 1.106 is the first version
// with the secondary side bar API used here.
// Older versions get the same views in an activity bar container instead.
const SECONDARY_SIDEBAR_SINCE = [1, 106];

/** @type {SirrServer | null} */
let server = null;
/** The session tabs, told when the window closes (deactivate). */
let sessionTabs = null;
/** @type {RulesPreviews | null} the rules previews, once SIRR runs */
let previews = null;

/** @param {vscode.ExtensionContext} context */
async function activate(context) {
  const output = vscode.window.createOutputChannel("SIRR");
  context.subscriptions.push(output);
  const secondary = atLeast(vscode.version, SECONDARY_SIDEBAR_SINCE);
  await vscode.commands.executeCommand("setContext", "sirr.secondarySidebar", secondary);
  const outlines = new OutlineSource(localOutline);
  const sessionInfo = new SessionInfoView();
  const ruleHits = new RuleHitsView();
  // Before 1.106 no Bytes view: the bytes document instead (not in the activity bar container).
  const bytesView = secondary ? new BytesView() : null;
  registerDetails(context, secondary ? "" : "Side", sessionInfo, bytesView, ruleHits);
  registerSymbols(context, outlines);
  context.subscriptions.push(vscode.commands.registerCommand("sirr.openRulesPreview", uri => {
    if (previews) return previews.open(uri);
    vscode.window.showWarningMessage("SIRR: the rules preview needs SIRR running (see the SIRR item in the status bar).");
  }));
  const python = pythonCommand(vscode.workspace.getConfiguration("sirr").get("python", ""));
  const dataFolder = vscode.workspace.getConfiguration("sirr").get("dataFolder", "");
  const env = { ...process.env, ...(dataFolder ? { SIRR_DATA: dataFolder } : {}) };

  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  status.name = "SIRR";
  status.command = "sirr.showOutput";  // sirr.openLive once the server answers
  status.text = "SIRR · starting…";
  status.show();
  context.subscriptions.push(status);

  // D-31 rule 4: the extension's version is SIRR's; the first two numbers must agree.
  const found = await checkVersion(python, env);
  if (found.error) {
    status.text = "SIRR · not found";
    vscode.window.showErrorMessage(`SIRR: ${found.error}. ${notFoundHint(python)}`, "Open Settings")
      .then(choice => { if (choice) vscode.commands.executeCommand("workbench.action.openSettings", "sirr.python"); });
    return;
  }
  if (!sameMinor(found.version, EXTENSION_VERSION)) {
    status.text = `SIRR · version ${found.version}`;
    vscode.window.showErrorMessage(
      `SIRR ${found.version} is installed but this extension is ${EXTENSION_VERSION}: ` +
      `install the extension of SIRR ${found.version} (or SIRR ${EXTENSION_VERSION}).`);
    return;
  }

  server = new SirrServer(python, env, output);
  let info;
  try {
    info = await server.start();
  } catch (error) {
    status.text = "SIRR · server failed";
    vscode.window.showErrorMessage(`SIRR: ${error.message || error}`);
    return;
  }
  const api = new Api(info.url, info.token);
  context.subscriptions.push({ dispose: () => api.close() });  // its kept connections
  output.appendLine(`# sirr report --serve: ${info.url}`);

  // One look at /api/sends for the Send tree and the send forms, every second
  // while something sends, none when nothing sends.
  const sendsWatch = new SendsWatch(api);
  context.subscriptions.push(sendsWatch);
  const pending = new PendingPorts(context.workspaceState);  // the ports kept in Monitor (Open a port…, not saved and stopped)
  const views = {
    monitor: new MonitorView(api, pending),  // + Open a port…
    send: new SendView(api, sendsWatch, context.workspaceState),
    recordings: new RecordingsView(api),
    protocols: new ProtocolsView(api, pending),  // its "ports" are the ports with a row
  };
  const refresh = () => { for (const view of Object.values(views)) view.refresh(); };
  const rules = new RulesChecker(api, { python, env }, output);
  context.subscriptions.push(rules);
  outlines.attach(api);
  previews = new RulesPreviews(context, rules, output);
  const sessions = new SessionTabs(context, api, output, sessionInfo, bytesView, ruleHits);
  sessionTabs = sessions;
  // The tabs a closing window disposes do not ask "Stop recording?".
  context.subscriptions.push({ dispose: () => { sessions.closing = true; } });
  registerSessionCommands(context, sessions);
  registerFieldCommands(context, new FieldView(context, api, sessions));
  new TogetherTabs(context, api, sessions);
  const language = new RulesLanguage(context, api, rules, sessions);
  context.subscriptions.push(vscode.workspace.onDidSaveTextDocument(document => { if (isRulesDocument(document)) language.refresh(); }));
  const drops = registerCommands(context, api, views, output, refresh, { python, env }, rules, sessions);
  views.send.forms = drops.sendPanels;  // the Send tree lists the open send forms
  drops.sendPanels.watch = sendsWatch;  // and the forms follow the same look at /api/sends
  sendsWatch.onSends(sends => drops.sendPanels.onSends(sends));
  sendsWatch.want(() => drops.sendPanels.anySending());
  status.command = "sirr.openLive";
  const controllers = {
    monitor: new ProtocolsDropController(drops.dropOnMonitor),
    send: new ProtocolsDropController(drops.dropOnSend),
    protocols: new ProtocolsDragController(),
  };
  for (const [id, view] of Object.entries(views)) {
    // D-43 point 1: several protocols can be selected, so that a drag takes them all.
    // Several rows in every tree (Shift and Ctrl+click), for Delete and the remove items.
    // D-48: collapse all is SIRR's own title button (sirr.ID.collapseAll), in every tree.
    const options = { treeDataProvider: view, canSelectMany: true };
    if (controllers[id]) options.dragAndDropController = controllers[id];
    view.tree = vscode.window.createTreeView(`sirr.${id}`, options);  // its selection: sirr.removeSelected
    context.subscriptions.push(view.tree);
  }
  // D-48: collapse all in the four trees, with SIRR's own icon (the tree's own option draws its
  // codicon): the view takes the focus, then VS Code's own List: Collapse All.
  const collapseAll = id => async () => {
    await vscode.commands.executeCommand(`sirr.${id}.focus`);
    await vscode.commands.executeCommand("list.collapseAll");
  };
  const collapseCommands = { "sirr.protocols.collapseAll": "protocols", "sirr.monitor.collapseAll": "monitor",
                             "sirr.send.collapseAll": "send", "sirr.recordings.collapseAll": "recordings" };
  for (const [command, id] of Object.entries(collapseCommands)) {
    context.subscriptions.push(vscode.commands.registerCommand(command, collapseAll(id)));
  }
  // D-49: Expand All beside it (VS Code has none for a tree: the view gives its rows new ids).
  const expandCommands = { "sirr.protocols.expandAll": "protocols", "sirr.monitor.expandAll": "monitor",
                           "sirr.send.expandAll": "send", "sirr.recordings.expandAll": "recordings" };
  for (const [command, id] of Object.entries(expandCommands)) {
    context.subscriptions.push(vscode.commands.registerCommand(command, () => views[id].expandAll()));
  }
  // A saved rules file of a protocol is checked, its problems go to Problems.
  context.subscriptions.push(vscode.workspace.onDidSaveTextDocument(document => rules.onSaved(document)));

  // What listens, every POLL_MS: the status bar; the trees follow when it changes.
  let lastText = null;
  const poll = async () => {
    try {
      const running = await api.get("running");
      const some = running.runs && running.runs.length > 0;
      // D-38: the words of the UI ("not saved"), not the server's text ("ad hoc").
      status.text = some ? `SIRR ● ${listeningText(running.runs)}` : "SIRR · nothing listens";
      status.tooltip = some ? running.runs.map(r => `${r.name} (${originText(r)})`).join("\n") +
        "\nClick: open the live view" : "Nothing listens on this computer (sirr status)";
      const text = JSON.stringify(running);
      if (text !== lastText) { lastText = text; refresh(); }
    } catch (error) {
      status.text = "SIRR · server?";
    }
  };
  await poll();
  const timer = setInterval(poll, POLL_MS);
  context.subscriptions.push({ dispose: () => clearInterval(timer) });
  context.subscriptions.push({ dispose: () => { if (server) server.stop(); server = null; } });
}

/* SIRR Details (D-34: extra information only): the Bytes view (only in the
   secondary side bar), the active session tab's Rule hits and its Session view. `suffix` picks
   the view id of the container in use. */
function registerDetails(context, suffix, sessionInfo, bytesView, ruleHits) {
  if (bytesView) context.subscriptions.push(vscode.window.registerWebviewViewProvider(BYTES_VIEW, bytesView));
  if (bytesView) registerBytesCommands(context, bytesView);  // Copy as
  ruleHits.viewId = `sirr.ruleHits${suffix}`;
  ruleHits.tree = vscode.window.createTreeView(ruleHits.viewId, { treeDataProvider: ruleHits });
  context.subscriptions.push(ruleHits.tree);
  context.subscriptions.push(vscode.window.createTreeView(`sirr.sessionInfo${suffix}`, { treeDataProvider: sessionInfo }));
}

/** `version` ("1.106.2") is at least [major, minor]. */
function atLeast(version, [major, minor]) {
  const [a, b] = String(version).split(".").map(Number);
  return a > major || (a === major && b >= minor);
}

function deactivate() {
  if (sessionTabs) sessionTabs.closing = true;  // No question while the window closes
  if (server) { server.stop(); server = null; }
}

/** The first two numbers of two versions agree (0.20.1 and 0.20.0 do; 0.21.0 does not). */
function sameMinor(a, b) {
  const [a1, a2] = String(a).split("."), [b1, b2] = String(b).split(".");
  return a1 === b1 && a2 === b2;
}

module.exports = { activate, deactivate, sameMinor, atLeast };
