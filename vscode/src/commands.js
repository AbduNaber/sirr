// @ts-check
/* The sirr.* commands: each opens the form the command line needs (src/forms.js), posts to the control API, writes the answered command line to the
   Output channel and refreshes the trees. A run started here opens its live view (src/live.js). */
"use strict";

const vscode = require("vscode");
const path = require("path");
const { uiIconUris } = require("./icons");
/** D-44: a UI icon (media/icons/ui/) for a Quick Pick item or button. */
const uiIcon = name => uiIconUris(vscode, vscode.Uri.file(path.join(__dirname, "..")), name);
const { execFile } = require("child_process");
const F = require("./forms");
const { parseRunArgs, startBodyOf, runWords, nextPort, portOfRun, samePathText, buildTarget, stopAllQuestion, trashSessionQuestion,
        replayRange, replayArgs, sessionPathOf, resetQuestion, sessionSwitchText, andList, restartQuestion,
        pendingWith, pendingWithout, pendingRemove, REMOVE_KINDS, removalPlan, removalQuestion, nothingToRemove, refusedText,
        sendLineParts, targetText, sameTarget, fileTarget, targetFileOf, targetFileName, sendWordsKey, sendCommandWords, shellWords,
        startingTitle, progressAfter, stopNothingText, addedText, addToPortItems } = require("./helpers");
const { isLive } = require("./session");

// How long the live views of a port rest before a reset moves their sessions.
const QUIET_MS = 300;
const { newRuleSection, findRuleSection, whenOfHit } = require("./language");
const { showDialog, nonce } = require("./formPanel");
const { SendPanels } = require("./sendPanel");
const { createLive } = require("./live");

/**
 * @param {vscode.ExtensionContext} context
 * @param {import("./api").Api} api
 * @param {{monitor: any, send: any, recordings: any, protocols: any}} views
 * @param {vscode.OutputChannel} output
 * @param {() => void} refresh
 * @param {{python: string, env: object}} tools
 * @param {import("./rules").RulesChecker} rules
 * @returns {{dropOnMonitor: Function, dropOnSend: Function, sendPanels: SendPanels, live: any}}
 */
function registerCommands(context, api, views, output, refresh, tools, rules, sessions) {
  /** POST and log the command line the server answered with; refresh. Throws the server's text.
      Every start (/api/start) goes through here, with its progress (starting). */
  async function call(name, body) {
    try {
      const answer = await (name === "start" ? starting(body) : api.post(name, body));
      if (answer.command) output.appendLine(answer.command);
      for (const line of answer.lines || []) output.appendLine(`# ${line}`);
      if (answer.message && !(answer.lines || []).includes(answer.message)) output.appendLine(`# ${answer.message}`);
      return answer;
    } catch (error) {
      output.appendLine(`# error: ${String(error.message || error)}`);
      throw error;
    } finally {
      refresh();
    }
  }
  /** /api/start, with a progress notification ("SIRR: starting udp/5005…") from
      1 s on until the answer comes: a first start of large schemas on a shared port checks them
      before it listens (D-08), which can take long on Windows. */
  function starting(body) {
    return progressAfter(vscode.window, vscode.ProgressLocation.Notification, startingTitle(body), api.post("start", body));
  }
  /** call, an error shown as a message; null then. */
  async function act(name, body) {
    try { return await call(name, body); }
    catch (error) { vscode.window.showErrorMessage(`SIRR: ${String(error.message || error)}`); return null; }
  }

  const live = createLive(api, output, sessions);
  const protocolsNow = async () => ((await api.get("protocols")).protocols || []).map(p => ({ ...p, rules: p.rules || [] }));
  const savedNow = async kind => ((await api.get("saved")).saved || []).filter(f => !kind || f.kind === kind);
  const errorText = error => String(error && error.message || error);

  /** A start: the command line, then the live view of every port it started. */
  async function start(body) {
    const answer = await act("start", body);
    if (answer) await live.openStarted(answer);
    return answer;
  }

  // The dialogs -----------------------------------------------------------------------------

  /** "+ listen on a port…" (and, with `into`, "+ add a line" of a saved run): the protocols
      (none, one or several on one port: D-43 point 1; `preset.protocols`: a drop of several),
      port, rules file; Start runs sirr run, with --save when a saved run is named. A refusal of
      the server (D-08: two protocols it cannot tell apart) is shown in the form, as other errors. */
  async function listenDialog(preset = {}) {
    const [protocols, saved, running] = await Promise.all([
      protocolsNow(), savedNow("run"), api.get("running").then(a => a.runs || [])]);
    const chosen = preset.protocols || (preset.protocol ? [preset.protocol] : []);
    const d = { protocols, savedNames: saved.map(f => f.name), chosen: [...new Set(chosen.map(String))], rules: "",
                port: preset.port || String(nextPort(running, saved)), into: preset.into || null, save: "", error: "" };
    const merge = values => F.mergeListenValues(d, values);
    showDialog(d.into ? `Add a line to ${d.into}` : "Listen on a port", nonce => F.listenForm(d, nonce), {
      parts: values => { merge(values); return F.listenParts(d); },
      acts: { remove: (name, values) => { merge(values); F.removeListenProtocol(d, name); return { ...F.listenParts(d), error: "" }; } },
      submit: async values => {
        merge(values);
        if (!F.isPort(d.port)) return "Port: give a number between 1 and 65535.";
        const save = d.into || d.save.trim();
        if (save && !F.NAME.test(save)) return "Saved run: letters, digits, - and _ only.";
        try { await live.openStarted(await call("start", F.listenBody(d))); }
        catch (error) { return errorText(error); }
        return "";
      },
    });
  }

  /** A dialog that asks for a name (src/forms.js nameForm); `submit(d)` answers an error or "". */
  function nameDialog(d, submit, browse) {
    d.error = "";
    return showDialog(F.nameTitle(d), nonce => F.nameForm(d, nonce), {
      parts: values => { Object.assign(d, values); return { cmd: F.esc(F.nameCommand(d)), note: F.esc(F.nameNote(d)) }; },
      submit: async values => {
        Object.assign(d, values);
        d.name = String(d.name || "").trim().replace(/\s+/g, "-");
        if (!F.NAME.test(d.name)) return "Name: letters, digits, - and _ only, starting with a letter or digit.";
        try { return (await submit(d)) || ""; } catch (error) { return errorText(error); }
      },
      browse,
    });
  }

  // D-43 point 3: Send is a tree of targets; a target is one saved send file.

  /** The saved send file of a target: the file whose lines all go to it, else a new name made
      of its host and port ("203-0-113-7-5005"). `files`: every saved file of /api/saved. */
  const targetFile = (files, target) =>
    targetFileOf(files.filter(f => f.kind === "send"), target) || targetFileName(target, files.map(f => f.name));

  /** The words of a protocol dropped on a target: sirr send's defaults (10/s), as the form writes them. */
  const dropWords = (protocol, target) => F.sendWords({ protocol, rules: protocol, host: target.host, port: String(target.port), rate: "10" });

  /** Protocols dropped on a target: each one a line of the target's saved send file; a protocol
      the target has already is not added twice. `name`: the target's file, when it has one. */
  async function addToTarget(target, names, name) {
    const files = await savedNow();
    const file = name || targetFile(files, target);
    const known = files.find(f => f.name === file && f.kind === "send");
    const have = new Set((known ? known.lines : []).map(l => sendLineParts(l.args).protocol));
    const twice = names.filter(protocol => have.has(protocol));
    let added = 0;
    for (const protocol of names.filter((p, i) => !have.has(p) && names.indexOf(p) === i)) {
      if (await act("saved-add", { name: file, kind: "send", args: dropWords(protocol, target) })) added++;
    }
    if (twice.length) vscode.window.showInformationMessage(`SIRR: ${twice.join(", ")} ${twice.length === 1 ? "is" : "are"} under → ${targetText(target)} already.`);
    if (added) views.send.forgetPending(target);
  }

  /** host:port in one input box ("203.0.113.7:5005"); {host, port} or null. */
  async function askTarget(title) {
    const text = await vscode.window.showInputBox({ title, value: "127.0.0.1:",
      prompt: "host:port, for example 203.0.113.7:6000. Nothing is sent before ▷.",
      validateInput: v => /^[^\s:]+:\d+$/.test(v.trim()) && F.isPort(v.trim().split(":").pop()) ? null : "Write host:port; the port is a number between 1 and 65535." });
    if (!text) return null;
    const at = text.trim().lastIndexOf(":");
    return { host: text.trim().slice(0, at), port: Number(text.trim().slice(at + 1)) };
  }

  /** Save of a send form: its words become a line of the saved send of its target (found or
      made). A form of a saved line saves its changes back: the new line is added, then the old
      one is removed (D-21 point 9: the UI does both with one Save), so it is the last line of
      its target. The saved line {name, line}, or null. */
  async function saveSend(state) {
    const words = F.sendWords(state);
    const target = { host: String(state.host || "").trim() || "127.0.0.1", port: Number(String(state.port).trim()) };
    try {
      const files = await savedNow();
      const origin = state.origin && typeof state.origin === "object" ? state.origin : null;
      const from = origin ? files.find(f => f.name === origin.file && f.kind === "send") : null;
      // its own file keeps it when the file is this target, or a file of several targets
      const name = from && (!fileTarget(from) || sameTarget(fileTarget(from), target)) ? from.name : targetFile(files, target);
      const added = await call("saved-add", { name, kind: "send", args: words });
      if (from && from.lines.some(l => l.line === origin.line)) await call("saved-remove", { name: from.name, line: origin.line });
      const after = (await savedNow("send")).find(f => f.name === name);
      const last = after && after.lines.length ? after.lines[after.lines.length - 1].line : added.line;
      views.send.forgetPending(target);
      return { name, line: last };
    } catch (error) {
      vscode.window.showErrorMessage(`SIRR: ${errorText(error)}`);
      return null;
    }
  }

  // listen: "Listen on udp/N" of a send form (the start of "+ listen on a port…": its live view opens)
  const sendPanels = new SendPanels(api, { call, saveSend, listen: body => start(body), changed: () => views.send.refresh() });

  /** D-40: ▶ of a send form's row in the Send tree, the same as its Start sending. */
  async function startSendForm(key) {
    const entry = sendPanels.forms.get(key);
    if (!entry || entry.state.sending) return;
    const problem = F.sendProblem(entry.state);
    if (problem) { entry.form.reveal(); entry.form.error(problem); return; }
    const answer = await act("send", F.sendBody(entry.state));
    if (!answer) return;
    sendPanels.started(key, answer);  // Its status in the form's top line
  }

  /** The sends whose end is waited for (whenSendEnds): pid → {stopped: its ■ stopped it}. */
  const ending = new Map();
  /** `done(stopped)` once the send or replay `pid` is no more in /api/sends (the look Send
      shares, src/sendsWatch.js); `stopped`: its ■ stopped it. */
  function whenSendEnds(pid, done) {
    const watch = views.send.watch;
    if (!watch || pid === undefined || pid === null) return;
    const end = { stopped: false };
    ending.set(pid, end);
    const off = watch.onSends(sends => {
      if (sends.some(send => send.pid === pid)) return;
      off();
      ending.delete(pid);
      done(end.stopped);
    });
    watch.kick();
  }

  /** One send of a row's ■ ({pid, key}): every form that shows it goes back to Start sending
      at once, as its own Stop sending does (whoever started the send). */
  async function stopSendOf(stop, run = act) {
    if (ending.has(stop.pid)) ending.get(stop.pid).stopped = true;
    const answer = await run("send-stop", { pid: stop.pid });
    if (answer) sendPanels.stopped(stop.pid);
  }

  async function pickFile(title) {
    const picked = await vscode.window.showOpenDialog({ canSelectMany: false, openLabel: title,
                                                        filters: { "ImHex pattern or Kaitai schema": ["hexpat", "ksy"] } });
    return picked && picked.length ? picked[0].fsPath : null;
  }
  const stemOf = file => path.basename(file).replace(/\.(hexpat|ksy)$/i, "");

  /** The answer of protocol-add: a draft shows its report; otherwise the next step, as one
      button: "Listen on a port…" (the protocol's "Listen on a port with this protocol…"). An
      ordinary information message, not awaited: it goes away by itself as every other one. */
  async function afterAdd(answer) {
    if (answer.ok) {
      const listen = "Listen on a port…";
      vscode.window.showInformationMessage(addedText(answer.name), listen).then(choice => {
        if (choice === listen) portInput(answer.name, null).then(undefined, () => {});
      });
      return;
    }
    output.show(true);
    if (answer.report) await vscode.commands.executeCommand("markdown.showPreview", vscode.Uri.file(answer.report));
    vscode.window.showWarningMessage(`SIRR: ${answer.name} is a draft, not a parser yet: ${(answer.lines || [])[0] || "see the report"}`);
  }

  // D-36, Build protocol ------------------------------------------------------------------
  const buildProblems = vscode.languages.createDiagnosticCollection("sirr-build");
  context.subscriptions.push(buildProblems);
  const samePath = (a, b) => samePathText(a, b, process.platform, process.platform === "win32" ? path.win32.resolve : path.resolve);

  /** The button on a .hexpat or .ksy (and its right-click in Explorer): save it,
      then sirr protocol update (or add) from it.
      Problems show where Kaitai or the converter found something; a successful build
      clears them. Nothing is built without this click (D-36: the user builds). */
  async function buildProtocol(uri) {
    const editor = vscode.window.activeTextEditor;
    const target = uri instanceof vscode.Uri ? uri : editor && editor.document.uri;
    if (!target || !/\.(hexpat|ksy)$/i.test(target.fsPath)) {
      vscode.window.showWarningMessage("SIRR: Build protocol works on a .hexpat or .ksy file: open one first.");
      return;
    }
    const file = target.fsPath, stem = path.basename(file).replace(/\.(hexpat|ksy)$/i, "");
    const protocols = await protocolsNow();
    let choice = buildTarget(protocols, file, stem, samePath);
    if (choice.ask) {
      const items = [{ label: `Add a new protocol ${stem}`, iconPath: uiIcon("add"), description: "sirr protocol add", target: choice },
        ...protocols.filter(p => p.parser === "ok").map(p => ({ label: `Update ${p.name}`, iconPath: uiIcon("sync"), description: "sirr protocol update",
                                                                  target: { name: p.name, update: true } }))];
      const picked = await vscode.window.showQuickPick(items, { title: `Build ${path.basename(file)}`,
        placeHolder: "No protocol was built from this file yet: add it, or update one with it" });
      if (!picked) return;
      choice = picked.target;
    }
    await buildFrom(target, choice);
  }

  /** D-38 point 15: the one flow of Build protocol and of "Update from a file…":
      sirr protocol update (or add) from `target` (a .hexpat or .ksy Uri) into `choice` ({name,
      update}); the problems in Problems; when it worked, the restart of the ports that listen
      with the protocol is offered; when it did not, Problems and the report. */
  async function buildFrom(target, choice) {
    const document = vscode.workspace.textDocuments.find(d => d.uri.toString() === target.toString());
    if (document && document.isDirty && !(await document.save())) return;  // an open file is built as it is shown
    const file = target.fsPath;
    const answer = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `SIRR: building ${choice.name}…` },
      () => act("protocol-add", { file, name: choice.name, update: choice.update }));
    if (!answer) { buildProblems.delete(target); return; }
    showBuildProblems(answer.problems || [], target);
    views.protocols.refresh();
    if (answer.ok) {
      const runs = ((await api.get("running").catch(() => ({ runs: [] }))).runs || []).filter(r => r.protocol === answer.name);
      const ports = [...new Set(runs.map(r => r.port))];
      const note = (answer.problems || []).length ? ` (${answer.problems.length} to review in Problems)` : "";
      if (!ports.length) { vscode.window.showInformationMessage(`SIRR: built ${answer.name}${note}.`); return; }
      const restart = await vscode.window.showInformationMessage(
        `SIRR: built ${answer.name}${note}. udp/${ports.join(", ")} still decode${ports.length === 1 ? "s" : ""} with the old parser until restarted.`,
        `Restart udp/${ports.join(", ")}`);
      if (restart) for (const port of ports) {
        const on = ((await api.get("running")).runs || []).filter(r => Number(r.port) === Number(port)).map(r => r.protocol).filter(Boolean);
        if (await act("stop", { port })) await start({ protocols: on, ports: [port] });
      }
      return;
    }
    output.show(true);
    const count = (answer.problems || []).filter(p => p.severity === "error").length;
    const pick = await vscode.window.showErrorMessage(
      `SIRR: ${answer.name} was not built: ${count || "a"} problem${count === 1 ? "" : "s"}; the installed protocol is unchanged.`,
      "Show Problems", ...(answer.report ? ["Open the report"] : []));
    if (pick === "Show Problems") vscode.commands.executeCommand("workbench.actions.view.problems");
    if (pick === "Open the report" && answer.report) vscode.commands.executeCommand("markdown.showPreview", vscode.Uri.file(answer.report));
  }

  /** The build's problems in Problems, on the files they name (the file built, as a rule).
      Only those files' problems are replaced: another file keeps the problems of its build. */
  function showBuildProblems(problems, built) {
    const byFile = new Map([[built.toString(), { uri: built, list: [] }]]);
    for (const problem of problems) {
      const uri = samePath(problem.file, built.fsPath) ? built : vscode.Uri.file(problem.file);
      if (!byFile.has(uri.toString())) byFile.set(uri.toString(), { uri, list: [] });
      const line = Math.max(0, (problem.line || 1) - 1);
      const open = vscode.workspace.textDocuments.find(d => d.uri.toString() === uri.toString());
      const indent = open && line < open.lineCount ? open.lineAt(line).firstNonWhitespaceCharacterIndex : 0;
      const column = Math.max(indent, (problem.column || 1) - 1);  // from the first character, not the indent
      const diagnostic = new vscode.Diagnostic(new vscode.Range(line, column, line, 1000), problem.message,
        problem.severity === "warning" ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Error);
      diagnostic.source = "sirr build";
      byFile.get(uri.toString()).list.push(diagnostic);
    }
    for (const { uri, list } of byFile.values()) buildProblems.set(uri, list);
  }

  /** The folder of a session path on this computer (for the commands that take a folder). */
  async function folderOf(sessionPath) {
    const root = await api.get("list", { path: "" });
    return path.join(root.folder, ...String(sessionPath).split("/"));
  }
  /** A CLI command whose output goes to Output · SIRR; resolves with its exit code and stdout. */
  function runCli(args) {
    output.appendLine(`sirr ${args.map(a => /\s/.test(a) ? `"${a}"` : a).join(" ")}`);
    return new Promise(resolve => {
      execFile(tools.python, ["-m", "sirr", ...args], { env: tools.env, maxBuffer: 16 * 1024 * 1024 }, (error, stdout, stderr) => {
        if (stdout) output.appendLine(String(stdout).trimEnd());
        if (stderr) output.appendLine(`# ${String(stderr).trim()}`);
        resolve({ code: error ? (error.code || 1) : 0, stdout: String(stdout), stderr: String(stderr) });
      });
    });
  }
  /** Replay (D-34): the range in one input box; a port that does not listen is offered a start.
      Replay from #N… (the menu of a row) is the same input with the range from
      message `from` (from 0) to the last. */
  async function replay(sessionPath, from = 0) {
    let summary;
    try { summary = await api.get("session", { path: sessionPath }); } catch (error) { vscode.window.showErrorMessage(`SIRR: ${errorText(error)}`); return; }
    const run = String(sessionPath).split("/")[0], port = portOfRun(run), protocol = run.includes("@") ? run.split("@")[0] : null;
    const range = await vscode.window.showInputBox({ title: `Replay ${sessionPath} to udp/${port}`, value: replayRange(from, summary.count),
      prompt: "The messages to send again, byte for byte, with their recorded timing: #FROM-#UNTIL",
      validateInput: v => /^#?\d+\s*-\s*#?\d+$/.test(v.trim()) ? null : "Write #1-#1200" });
    if (!range) return;
    const [, , , first, , until] = replayArgs("", range);
    const runs = (await api.get("running").catch(() => ({ runs: [] }))).runs || [];
    if (protocol && !runs.some(r => Number(r.port) === Number(port) && r.protocol === protocol)) {
      const choice = await vscode.window.showWarningMessage(`SIRR: nothing listens on udp/${port} with ${protocol}: the replayed messages are not recorded here.`,
                                                           `Listen with ${protocol}, then replay`, "Replay anyway");
      if (!choice) return;
      if (choice.startsWith("Listen")) { if (!(await start({ protocols: [protocol], ports: [Number(port)] }))) return; }
    }
    vscode.window.setStatusBarMessage(`SIRR: replaying ${sessionPath} ${first}–${until}`, 5000);
    // The server runs it (/api/replay): Send shows it as a send that runs, its ■ stops it; the
    // message comes when it is no more in /api/sends. A server without /api/replay: the CLI, as before.
    let started = null;
    try {
      started = await call("replay", { path: sessionPath, first: Number(first.slice(1)), until: Number(until.slice(1)) });
    } catch (error) {
      if (!/unknown action/i.test(errorText(error))) { vscode.window.showErrorMessage(`SIRR: replay: ${errorText(error)}`); return; }
    }
    if (started) {
      whenSendEnds(started.pid, stopped => vscode.window.showInformationMessage(stopped
        ? `SIRR: the replay of ${sessionPath} was stopped.` : `SIRR: replayed ${sessionPath} ${first}–${until}.`));
      return;
    }
    const result = await runCli(replayArgs(await folderOf(sessionPath), range));
    if (result.code) vscode.window.showErrorMessage(`SIRR: replay: ${(result.stderr || result.stdout).trim().split("\n").pop()}`);
    else vscode.window.showInformationMessage(`SIRR: replayed ${sessionPath} ${first}–${until}.`);
  }

  /** The rules file a session uses: the protocol's file in the data folder
      (/api/protocols gives its path; session.json names it). A session recorded without rules:
      the protocol's own rules file. `problem`: why there is none. */
  async function rulesFileOfSession(sessionPath) {
    const info = (await api.get("session", { path: sessionPath })).info || {};
    const protocol = info.protocol;
    if (!protocol) return { problem: `${sessionPath} has the datagrams no protocol read: it has no rules file.` };
    const found = ((await api.get("protocols")).protocols || []).find(p => p.name === protocol);
    const name = info.rules_file ? String(info.rules_file).replace(/\.rules\.ini$/, "") : protocol;
    const file = ((found && found.rules_files) || []).find(f => f.name === name);
    if (!file) {
      return { problem: info.rules_file ? `the rules file ${info.rules_file} of ${sessionPath} is not in the protocol ${protocol} any more.`
        : `the protocol ${protocol} has no rules file ${protocol}.rules.ini. Make one with "New rules file (a copy)…" in Protocols.` };
    }
    return { data: { path: file.path, protocol, name } };
  }
  /** Opens a rules file (as a click on it in Protocols) and checks it; `place(document)` gives
      the line to show and select, or edits it first (Add a rule). */
  async function openRulesFile(data, place) {
    const document = await vscode.workspace.openTextDocument(vscode.Uri.file(data.path));
    const editor = await vscode.window.showTextDocument(document, { preview: false });
    if (place) {
      const line = await place(document, editor);
      if (line !== undefined && line >= 0) {
        const at = new vscode.Position(line, 0);
        editor.selection = new vscode.Selection(at, at);
        editor.revealRange(new vscode.Range(at, at), vscode.TextEditorRevealType.InCenterIfOutsideViewport);
      }
    }
    await rules.check(data.protocol, data.name, document.uri);
  }
  /** The rules file of a session for the menus of its tab, or null (said why). */
  async function sessionRules(sessionPath) {
    let found;
    try { found = await rulesFileOfSession(sessionPath); } catch (error) { vscode.window.showErrorMessage(`SIRR: ${errorText(error)}`); return null; }
    if (found.problem) { vscode.window.showInformationMessage(`SIRR: ${found.problem}`); return null; }
    return found.data;
  }
  /** Export (D-34, D-19): one quick pick; the file goes into the exports folder. */
  async function exportSession(sessionPath) {
    const choice = await vscode.window.showQuickPick([
      { label: "JSONL", description: "one object per message, all decoded fields", args: ["--jsonl"] },
      { label: "JSONL, anomalies only", description: "messages with warnings or decoding errors", args: ["--jsonl", "--only-anomalies"] },
      { label: "CSV…", description: "one row per message; choose the columns", args: ["--csv"] },
      { label: "CSV of the anomalies…", description: "choose the columns", args: ["--csv", "--only-anomalies"] }],
      { title: `Export ${sessionPath} into the exports folder` });
    if (!choice) return;
    const args = ["export", await folderOf(sessionPath), ...choice.args];
    if (choice.args.includes("--csv")) {
      const fields = ((await api.get("fields", { path: sessionPath })).fields || []).filter(f => !f.struct).map(f => ({ label: f.path, picked: false }));
      const columns = await vscode.window.showQuickPick(fields, { canPickMany: true, title: "The CSV columns" });
      if (!columns || !columns.length) return;
      args.push("--fields", columns.map(c => c.label).join(","));
    }
    const result = await runCli(args);
    if (result.code) { vscode.window.showErrorMessage(`SIRR: export: ${(result.stderr || result.stdout).trim().split("\n").pop()}`); return; }
    const wrote = (result.stdout.match(/\S+\.(?:jsonl|csv)/) || [""])[0];
    const open = await vscode.window.showInformationMessage(`SIRR: wrote ${wrote ? path.basename(wrote) : "the export"}.`, "Open folder");
    if (open) vscode.commands.executeCommand("sirr.openExports");
  }
  /** "Open in a terminal…" (D-34): the background run stops, the same command runs in a terminal.
      `data`: a run (/api/running: its process's ports stop, its command runs) or
      a line of a saved run (its ports stop, `sirr run` with its words runs). */
  async function openInTerminal(data) {
    let ports, words;
    if (data.args) {
      ports = parseRunArgs(data.args).ports;
      words = ["run", ...data.args.map(String)];
    } else {
      const runs = (await api.get("running").catch(() => ({ runs: [] }))).runs || [];
      ports = [...new Set([data.port, ...runs.filter(r => data.pid && r.pid === data.pid).map(r => r.port)].map(Number))].sort((a, b) => a - b);
      words = shellWords(data.command);  // a quoted path stays one word
      if (words[0] === "sirr") words.shift();
    }
    const where = `udp/${ports.join(", ")}`;
    const choice = await vscode.window.showWarningMessage(`Run ${where} in a terminal?`, {
      modal: true, detail: `SIRR stops the background run and starts the same command in a terminal, with the terminal screen. A new session starts.\n\n${F.shellJoin(["sirr", ...words])}` }, "Run in a terminal");
    if (choice !== "Run in a terminal") return;
    for (const port of ports) if (!(await act("stop", { port }))) return;
    const terminal = vscode.window.createTerminal({ name: `SIRR ${where}`, shellPath: tools.python, shellArgs: ["-m", "sirr", ...words], env: tools.env });
    terminal.show();
    output.appendLine(`# terminal: sirr ${words.join(" ")}`);
  }

  /** D-38 points 9, 15: the session of an action from a tree row, a menu of a tab,
      a title icon or the Command Palette (sessionPathOf); said when there is none. */
  function sessionFor(arg) {
    const found = sessionPathOf(arg, sessions.active);
    if (!found) vscode.window.showInformationMessage("SIRR: open a session first (Recordings, or a live view).");
    return found;
  }
  /** The run of /api/running that the active live tab records (Stop, Open in a terminal from its
      title icons or the palette), or null (said why). */
  /** D-41 point 4: the terminal's s and r in a live tab. `ctx.session` (a session
      path, meter@5005/20261129-101500, or a run name) or, from the palette or a key, the active
      tab: its run's port ends its sessions (every protocol on it and its unmatched session) and
      starts the next; the live views move to the next sessions (live.follow). Reset asks first
      in a modal question; the ended sessions go to the trash. */
  async function switchSessions(action, ctx) {
    const tab = sessions.tabOf(ctx);
    const path = ctx && ctx.session ? String(ctx.session) : tab ? String(tab.path) : null;
    if (!path) { vscode.window.showInformationMessage("SIRR: open a live view first (a port that listens in Monitor)."); return null; }
    const run = path.split("/")[0], port = portOfRun(run);
    if (tab && tab.path === path && !isLive(tab)) {
      vscode.window.showInformationMessage(`SIRR: this session of ${run} has ended. New session (s) and Reset (r) work in a live view.`);
      return null;
    }
    if (port === null) return null;
    if (action === "reset") {
      let onPort = [];
      try { onPort = ((await api.get("running")).runs || []).filter(r => Number(r.port) === port).map(r => r.name); } catch (error) { /* asked without the list */ }
      const count = tab && tab.state && Number.isFinite(tab.state.count) ? tab.state.count : undefined;
      const ask = resetQuestion(run, count, onPort);
      const yes = await vscode.window.showWarningMessage(ask.message, { modal: true, detail: ask.detail }, ask.button);
      if (yes !== ask.button) return null;
      live.quiet(port, true);  // no file of the ending sessions is read while it moves
      await new Promise(resolve => setTimeout(resolve, QUIET_MS));
    }
    const answer = await act(action === "reset" ? "session-reset" : "session-save", { port });
    if (!answer) { if (action === "reset") live.quiet(port, false); return null; }
    await live.follow(answer);
    if (action === "reset") live.quiet(port, false);  // the tabs that stay (another session of the run)
    vscode.window.setStatusBarMessage(`SIRR: ${sessionSwitchText(answer, action)}`, 5000);
    if (answer.ok === false) vscode.window.showWarningMessage(`SIRR: ${sessionSwitchText(answer, action)}`);
    return answer;
  }

  async function runOfActiveTab() {
    const tab = sessions.current();
    if (!tab) { vscode.window.showInformationMessage("SIRR: open a live view first."); return null; }
    const name = String(tab.path).split("/")[0];
    const run = ((await api.get("running").catch(() => ({ runs: [] }))).runs || []).find(r => r.name === name);
    if (!run) vscode.window.showInformationMessage(`SIRR: ${name} does not listen now.`);
    return run || null;
  }

  // The commands ----------------------------------------------------------------------------

  async function openInViewer(data, external) {
    let target = data.path || null;
    try {
      if (!target && data.run) target = await live.runningSession(data.run, 0) || await latestSessionOf(data.run);
      if (!target) { vscode.window.showInformationMessage(`SIRR: ${data.run} has no session yet.`); return; }
      if (external) { await vscode.env.openExternal(vscode.Uri.parse(api.pageUrl(target))); return; }
      await api.get("running");  // the server answers: the page can load
    } catch (error) {
      const url = api.pageUrl(target || "");
      const choice = await vscode.window.showErrorMessage(`SIRR: the SIRR server did not answer (${errorText(error)}). ${url}`,
                                                          "Open in the browser");
      if (choice) vscode.env.openExternal(vscode.Uri.parse(url));
      return;
    }
    sessions.open(target);
  }
  async function latestSessionOf(run) {
    const sessions = (await api.get("list", { path: run })).sessions || [];
    return sessions.length ? `${run}/${sessions[0].name}` : null;
  }

  /** ▶ of a line of a saved run, and of a row of Recent (its run name). Of a port
      row (a line's port: that port only; a port opened with "+ Open a port…": its protocols, or
      none, D-23; the opened port goes once it listens). */
  async function startLine(item) {
    const data = item && item.data;
    if (!data) return;
    const body = data.args ? bodyOfRunWords(data.args) : startBodyOf(data.name);
    if (data.args && data.port !== undefined) body.ports = [Number(data.port)];
    await start(body);  // a kept port's row stays (pendingKeep): hidden while it listens, back after it stops
  }

  /* D-43 point 4: the ports opened with "+ Open a port…", in the workspace state. */
  const pendingNow = () => views.monitor.pending ? views.monitor.pending.list() : [];
  async function setPending(list) {
    if (views.monitor.pending) await views.monitor.pending.set(list);
    views.monitor.refresh();
    views.protocols.refresh();  // a protocol's row names the ports held by a row
  }

  /** "+ Open a port…": only the port is asked (as portInput); it makes a port row that does not
      listen ("no protocol yet"; `names`: the protocols dropped on "+ Open a port…"). A port
      that listens is refused: a drop on its row restarts it. */
  async function openPortRow(names = []) {
    const [saved, running] = await Promise.all([savedNow("run").catch(() => []), api.get("running").then(a => a.runs || []).catch(() => [])]);
    const opened = pendingNow().map(p => ({ lines: [{ args: ["--port", String(p.port)] }] }));
    const value = await vscode.window.showInputBox({ title: names.length ? `Open a port for ${andList(names)}` : "Open a port",
      value: String(nextPort(running, [...saved, ...opened])), placeHolder: "Port, for example 5007",
      prompt: "Drop protocols on its row, then ▷ starts it. Nothing listens before ▷.",
      validateInput: v => !F.isPort(v) ? "Give a port between 1 and 65535."
        : running.some(r => Number(r.port) === Number(v.trim())) ? `udp/${v.trim()} listens already: drop protocols on its row (a restart).` : null });
    if (!value) return;
    await setPending(pendingWith(pendingNow(), Number(value.trim()), names));
  }

  function bodyOfRunWords(words) {
    const parsed = parseRunArgs(words);
    const body = { protocols: parsed.protocols, ports: parsed.ports };
    if (parsed.rules) body.rules = parsed.rules;
    return body;
  }

  /* The remove of each kind of row, without its question: the single action asks
     and calls it with `act`; a remove of several rows asks once and calls it with a `run` that
     collects the refusals. */
  const removeDo = {
    protocol: (data, run) => run("protocol-delete", { name: data.name }),
    // its open tabs (the session tab, a Together tab with it) close after the move: their files are gone
    session: async (data, run) => {
      const answer = await run("session-delete", { path: data.path });
      if (answer) sessions.closeSession(data.path);
      return answer;
    },
    // What sends of a target or of its protocol stops first; an emptied target stays
    fromTarget: async (line, run) => {
      for (const stop of line.stop || []) await stopSendOf(stop, run);
      const answer = await run("saved-remove", { name: line.file, line: line.line });
      if (answer && line.last && line.inTarget && line.target) views.send.addPending(line.target);  // the target stays, empty
      return answer;
    },
    target: async (data, run) => {
      for (const stop of data.stop || []) await stopSendOf(stop, run);
      if (data.name) await run("saved-remove", { name: data.name });
      if (data.target) views.send.forgetPending(data.target);
    },
    port: data => setPending(pendingRemove(pendingNow(), data.port)),
    fromPort: data => setPending(pendingWithout(pendingNow(), Number(data.port), data.protocol)),  // a port that does not listen
    line: (line, run) => run("saved-remove", { name: line.file, line: line.line }),
    saved: (file, run) => run("saved-remove", { name: file.name }),
  };

  /** Several rows (`rows`: tree items; `kinds`: only these kinds, from a menu
      item). One removable row and nothing skipped: its single action, with today's question.
      Else one question for all (helpers.js removalQuestion), then each with its own action; a
      protocol of a port that listens: one restart of the port without all of them. What is
      refused is listed in one message at the end. */
  async function removeRows(rows, kinds) {
    const plan = removalPlan(rows, { kinds });
    if (!plan.items.length) { if (plan.skipped.length) vscode.window.setStatusBarMessage(nothingToRemove(plan), 5000); return; }
    if (plan.items.length === 1 && !plan.skipped.length) { await singleRemove[plan.items[0].kind](plan.items[0].row); return; }
    const openTabs = plan.items.filter(i => i.kind === "session" && sessions.isOpen(i.data.path)).length;
    const ask = removalQuestion(plan, { openTabs });
    const yes = await vscode.window.showWarningMessage(ask.message, { modal: true, detail: ask.detail }, ask.button);
    if (yes !== ask.button) return;
    const failures = [];
    const collect = name => async (what, body) => {
      try { return await call(what, body); } catch (error) { failures.push(`${name}: ${errorText(error)}`); return null; }
    };
    const restarted = new Set();
    let done = 0;
    for (const item of plan.items) {
      const before = failures.length;
      if (item.kind === "fromPort" && !item.data.pending) {
        const port = Number(item.data.port);
        if (restarted.has(port)) continue;
        restarted.add(port);
        const names = plan.items.filter(i => i.kind === "fromPort" && !i.data.pending && Number(i.data.port) === port).map(i => i.data.protocol);
        const onPort = await protocolsOnPort(port);
        const here = names.filter(n => onPort.includes(n));
        for (const name of names.filter(n => !onPort.includes(n))) failures.push(`${name} from udp/${port}: it does not listen on udp/${port} now`);
        if (here.length) await restartNow(port, onPort.filter(p => !names.includes(p)), collect(`udp/${port}`));
        if (failures.length === before + names.length - here.length) done += here.length;
        continue;
      }
      await removeDo[item.kind](item.data, collect(item.name));
      if (failures.length === before) done += 1;
    }
    if (failures.length) vscode.window.showErrorMessage(refusedText(failures, plan.items.length - done, plan.items.length));
    if (done > 0) vscode.window.setStatusBarMessage(`SIRR: ${done} ${ask.button === "Remove" ? "removed" : "moved to the trash"}.`, 5000);
  }

  let schemaHintShown = false;

  const commands = {
    "sirr.start": async () => { await listenDialog(); },
    // D-41 point 4: s and r of the terminal; the tab's "…" menu, the palette, the keys
    "sirr.session.save": async ctx => { await switchSessions("save", ctx); },
    "sirr.session.reset": async ctx => { await switchSessions("reset", ctx); },
    "sirr.openRecordingExternal": async item => { if (item && item.data) await openInViewer(item.data, true); },
    "sirr.openRules": async item => {
      // From the Session view ({session}): that session's rules file, as Add a rule
      const data = item && item.data ? item.data : item && item.session ? await sessionRules(String(item.session)) : null;
      if (!data) return;
      await openRulesFile(data);
    },
    // Add a rule for FIELD… (the menu of a field in a session tab): the session's
    // rules file, at its end a new section of the field's path ([*] for each index), the cursor
    // below it; the user writes the rule.
    "sirr.session.addRule": async ctx => {
      if (!ctx || !ctx.session || !ctx.field) return;
      const data = await sessionRules(String(ctx.session)); if (!data) return;
      await openRulesFile(data, async (document, editor) => {
        const add = newRuleSection(document.getText().split(/\r?\n/), String(ctx.field));
        const end = document.lineAt(document.lineCount - 1).range.end;
        if (!(await editor.edit(edit => edit.insert(end, add.text)))) return undefined;
        return add.line;
      });
    },
    // Open the rule in the rules file (the menu of a rule hit): its section.
    "sirr.session.openRule": async ctx => {
      if (!ctx || !ctx.session || !ctx.field) return;
      const data = await sessionRules(String(ctx.session)); if (!data) return;
      await openRulesFile(data, async document => {
        const line = findRuleSection(document.getText().split(/\r?\n/), String(ctx.field), whenOfHit(String(ctx.message || "")));
        if (line < 0) vscode.window.showInformationMessage(`SIRR: no section of ${ctx.field} in ${path.basename(data.path)} now.`);
        return line;
      });
    },
    "sirr.openSchema": async item => {
      const data = item && item.data;
      if (!data) return;
      const document = await vscode.workspace.openTextDocument(vscode.Uri.file(data.path));
      await vscode.window.showTextDocument(document, { preview: true });
      if (data.report && data.path.endsWith(".hexpat")) {
        const count = rules.reportProblems(document.uri, data.report);
        if (count) output.appendLine(`# ${count} unsupported construct(s) of ${data.path} in Problems (from ${data.report})`);
      }
      if (!schemaHintShown) {
        schemaHintShown = true;
        vscode.window.showInformationMessage("SIRR reads this file only when the protocol is added: " +
          "to change the protocol, edit your own .hexpat or .ksy and press SIRR: Build protocol on it (sirr protocol update).");
      }
    },
    "sirr.openReport": async item => {
      const data = item && item.data;
      if (!data) return;
      await vscode.commands.executeCommand("markdown.showPreview", vscode.Uri.file(data.path));
    },
    // Also the title icon of a live tab and the palette (its run's port)
    "sirr.stop": async item => {
      const data = item && item.data ? item.data : await runOfActiveTab();
      if (!data) return;
      const ports = data.port !== undefined ? [data.port] : parseRunArgs(data.args || []).ports;
      const answers = [];
      for (const port of ports) answers.push(await act("stop", { port }));
      // nothing stopped at all: said, not silent (a stop that failed showed its error already)
      if (answers.length && answers.every(Boolean)) {
        const nothing = answers.map((answer, i) => stopNothingText(answer, { port: ports[i] }));
        if (nothing.every(Boolean)) vscode.window.showInformationMessage(nothing.length === 1 ? nothing[0] : `SIRR: udp/${ports.join(", ")} do not listen now: nothing was stopped.`);
      }
    },
    // D-38 point 2: "Stop every run" asks and lists the runs; a single ■ does not ask.
    "sirr.stopAll": async () => {
      let names = null;
      try { names = ((await api.get("running")).runs || []).map(r => r.name); } catch (error) { /* asked without the list */ }
      if (names && !names.length) { vscode.window.showInformationMessage("SIRR: nothing listens on this computer."); return; }
      const stop = "Stop every run";
      const yes = await vscode.window.showWarningMessage(stopAllQuestion(names), { modal: true, detail: "sirr stop --all; the sessions are kept." }, stop);
      if (yes !== stop) return;
      const nothing = stopNothingText(await act("stop", { all: true }), { all: true });
      if (nothing) vscode.window.showInformationMessage(nothing);
    },
    // Save as a saved run…: one question in VS Code's box at the top (the live view stays in
    // front): an existing saved run, or a new name typed; Enter adds the run's words as its line.
    "sirr.saveRun": async item => {
      const run = item && item.data;
      if (!run) return;
      const files = await savedNow("run");
      const words = runWords(run.command), what = F.shellJoin(words);
      const ports = parseRunArgs(words).ports.length ? parseRunArgs(words).ports : [run.port];
      const pick = vscode.window.createQuickPick();
      pick.title = `Save udp/${ports.join(", ")} as a saved run`;
      pick.placeholder = "Pick a saved run, or type the name of a new one";
      const draw = () => { pick.items = F.savePickItems(files, pick.value, what); };
      pick.onDidChangeValue(draw);
      pick.onDidAccept(async () => {
        const chosen = pick.activeItems[0];
        if (!chosen || !chosen.name || pick.busy) return;
        pick.busy = true;
        await act("saved-add", { name: chosen.name, kind: "run", args: words });
        pick.hide();
      });
      pick.onDidHide(() => pick.dispose());
      draw();
      pick.show();
    },
    "sirr.addLine": async item => {
      const file = item && item.data;
      await listenDialog(file && file.name ? { into: file.name } : {});
    },
    "sirr.removeLine": async item => {
      const line = item && item.data;
      if (!line) return;
      // ✕ is next to ■ on a line that listens: a wrong click must not remove the line (0.25.2)
      const kind = String(item.contextValue || "").startsWith("send") ? "saved send" : "saved run";  // D-38: the name
      const yes = await vscode.window.showWarningMessage(`Remove the line “${(line.args || []).join(" ")}” from the ${kind} “${line.file}”?`,
                                                         { modal: true, detail: "The other lines stay. A run of this line goes on." }, "Remove");
      if (yes === "Remove") await removeDo.line(line, act);
    },
    "sirr.removeSaved": async item => {
      const file = item && item.data;
      if (!file) return;
      const yes = await vscode.window.showWarningMessage(`Remove the saved ${file.kind === "send" ? "send" : "run"} “${file.name}” with all its lines?`,
                                                         { modal: true }, "Remove");
      if (yes === "Remove") await removeDo.saved(file, act);
    },
    // A protocol of a target and a target go; what sends of them stops first.
    "sirr.removeFromTarget": async item => {
      const line = item && item.data;
      if (!line) return;
      const protocol = sendLineParts(line.args || []).protocol;
      const where = line.inTarget && line.target ? `→ ${targetText(line.target)}` : `the saved send “${line.file}”`;
      const sends = (line.stop || []).length;
      const yes = await vscode.window.showWarningMessage(`Remove ${protocol} from ${where}?`,
        { modal: true, detail: `${sends ? "It sends now: it stops first. " : ""}runs: sirr saved remove ${line.file} ${line.line}` }, "Remove");
      if (yes === "Remove") await removeDo.fromTarget(line, act);
    },
    "sirr.removeTarget": async item => {
      const data = item && item.data;
      if (!data) return;
      const what = data.target ? `the target → ${targetText(data.target)}` : `the saved send “${data.name}”`;
      const count = data.count ? ` with its ${data.count === 1 ? "protocol" : `${data.count} protocols`}` : "";
      const detail = data.pending ? "It has no protocol." : `${(data.stop || []).length ? "Its sends stop first. " : ""}runs: sirr saved remove ${data.name}`;
      const yes = await vscode.window.showWarningMessage(`Remove ${what}${count}?`, { modal: true, detail }, "Remove");
      if (yes === "Remove") await removeDo.target(data, act);
    },
    "sirr.startSaved": async item => { if (item && item.data) await start({ saved: item.data.name }); },
    "sirr.stopSaved": async item => {
      if (!item || !item.data) return;
      const nothing = stopNothingText(await act("stop", { saved: item.data.name }), { saved: item.data.name });
      if (nothing) vscode.window.showInformationMessage(nothing);
    },
    "sirr.startLine": async item => { await startLine(item); },
    // D-43 point 4: a port row that does not listen yet, made here and kept in the workspace state.
    "sirr.openPort": async () => { await openPortRow(); },
    "sirr.removePort": async item => {
      const data = item && item.data;
      if (!data || !data.pending) return;
      const yes = await vscode.window.showWarningMessage(`Remove udp/${data.port}?`,
        { modal: true, detail: "It does not listen; nothing is recorded or lost." }, "Remove");
      if (yes === "Remove") await removeDo.port(data);
    },
    // + (Add a protocol…) of a port row that does not listen: the protocols not on
    // it yet, several at once; Enter puts them on the row as a drop of them does (dropOnMonitor).
    "sirr.addToPort": async item => {
      const data = item && item.data;
      if (!data || data.port === undefined || data.port === null) return;
      const items = addToPortItems(await protocolsNow(), data.protocols || []);
      if (!items.length) { vscode.window.showInformationMessage(`SIRR: every protocol is on udp/${data.port} already.`); return; }
      const picked = await vscode.window.showQuickPick(items, { canPickMany: true, title: `Add protocols to udp/${data.port}`,
        placeHolder: "Pick one or several; nothing listens before ▷" });
      if (picked && picked.length) await dropOnMonitor(item, picked.map(p => p.label));
    },
    // D-43 points 2 and 5: Remove from this port… asks; on a port that listens it restarts the port without the protocol.
    "sirr.removeFromPort": async item => {
      const data = item && item.data;
      if (!data || !data.protocol || data.port === undefined) return;
      const port = Number(data.port);
      if (data.pending) {
        const yes = await vscode.window.showWarningMessage(`Remove ${data.protocol} from udp/${port}?`,
          { modal: true, detail: `udp/${port} does not listen yet: nothing restarts.` }, "Remove");
        if (yes === "Remove") await removeDo.fromPort(data);
        return;
      }
      const onPort = await protocolsOnPort(port);
      if (!onPort.includes(data.protocol)) { vscode.window.showInformationMessage(`SIRR: ${data.protocol} does not listen on udp/${port} now.`); return; }
      await restartPort(port, onPort, onPort.filter(p => p !== data.protocol));
    },
    // D-43 point 3: "+ Send to a port…" makes a target; protocols are dropped on it.
    "sirr.send": async () => {
      const target = await askTarget("Send to a port");
      if (!target) return;
      const files = await savedNow("send").catch(() => []);
      if (targetFileOf(files, target) || views.send.pending.some(t => sameTarget(t, target))) {
        vscode.window.showInformationMessage(`SIRR: → ${targetText(target)} is in the Send tree already.`);
        return;
      }
      views.send.addPending(target);
    },
    // D-40: ▶ of a saved line and of a send form that is not saved;
    // ▶ of a target starts each of its lines that does not send now, each one its own sirr send.
    "sirr.sendSaved": async item => {
      const data = item && item.data;
      if (!data) return;
      if (data.key) { await startSendForm(data.key); return; }
      if (data.args) { await act("send", sendBodyOf(data.args)); return; }
      if (!data.count) { if (data.name) await act("send", { saved: data.name }); return; }  // its problem, from the server
      // never a second copy: also what the shared look saw since the tree was drawn
      const watched = views.send.watch ? views.send.watch.sends : [];
      const busy = new Set(watched.map(send => sendWordsKey(sendCommandWords(send.command))));
      const lines = (data.idle || []).filter(l => !busy.has(sendWordsKey(l.args)));
      if (!lines.length) { vscode.window.showInformationMessage(`SIRR: every protocol of ${data.target ? `→ ${targetText(data.target)}` : data.name} sends already.`); return; }
      await Promise.all(lines.map(l => act("send", sendBodyOf(l.args))));
    },
    // ■ of any row that sends: its forms stop as their own Stop sending does, the other processes by pid.
    "sirr.stopSend": async item => {
      const data = item && item.data;
      if (!data) return;
      for (const stop of data.stop || (data.pid ? [{ pid: data.pid }] : [])) await stopSendOf(stop);
      views.send.refresh();
    },
    "sirr.saveSendForm": async item => {
      const entry = item && item.data && sendPanels.forms.get(item.data.key);
      if (!entry) return;
      const problem = F.sendProblem(entry.state);
      if (problem) { entry.form.reveal(); entry.form.error(problem); return; }
      const saved = await saveSend(entry.state);
      if (!saved) return;
      entry.state.origin = { file: saved.name, line: saved.line };
      entry.state.savedLine = F.shellJoin(F.sendWords(entry.state));
      entry.form.replace({ head: F.sendParts(entry.state).head });
      views.send.refresh();
    },
    "sirr.openRecording": async item => { if (item && item.data) await openInViewer(item.data, false); },
    // D-34: the context menu of a recording, and a run in a terminal.
    // D-38 points 9, 15: one function each, from a row of Recordings, a title icon
    // of a session tab, the palette (the active tab) or a menu of a tab (ctx.session).
    "sirr.recordingTogether": async item => { await sessions.together(item); },
    "sirr.replay": async item => { const found = sessionFor(item); if (found) await replay(found); },
    "sirr.session.replayFrom": async ctx => { if (ctx && ctx.session && ctx.n >= 0) await replay(String(ctx.session), Number(ctx.n)); },
    "sirr.export": async item => { const found = sessionFor(item); if (found) await exportSession(found); },
    "sirr.openInTerminal": async item => { const data = item && item.data ? item.data : await runOfActiveTab(); if (data) await openInTerminal(data); },
    "sirr.openExports": async () => {
      output.appendLine("sirr open exports");
      execFile(tools.python, ["-m", "sirr", "open", "exports"], { env: tools.env }, (error, stdout, stderr) => {
        if (stdout) output.appendLine(String(stdout).trimEnd());
        if (error) { output.appendLine(`# error: ${String(stderr || error.message).trim()}`);
                     vscode.window.showErrorMessage(`SIRR: ${String(stderr || error.message).trim()}`); }
      });
    },
    // The keys guide (? in a session tab and in Together): over the active tab; with no such tab,
    // the same guide (media/look.js tabKeys) in a Quick Pick, a separator for each group.
    "sirr.showKeys": async () => {
      const tab = sessions.activeNow ? sessions.current() : null;
      if (tab) { sessions.tell(tab.path, "keys"); return; }
      const together = sessions.togetherTabs ? sessions.togetherTabs.activeFor(null) : null;
      if (together) { together.webview.postMessage({ type: "keys" }); return; }
      const { tabKeys } = require("../media/look.js");
      const items = (tab, title) => tabKeys(tab).flatMap(g => [{ label: `${title} · ${g.group}`, kind: vscode.QuickPickItemKind.Separator },
                                                              ...g.keys.map(k => ({ label: k.key, description: k.what }))]);
      await vscode.window.showQuickPick([...items("session", "Session tab"), ...items("together", "Together")],
        { title: "SIRR: the keys of a session tab and of Together", placeHolder: "In a session tab or Together, ? shows this guide",
          matchOnDescription: true });
    },
    "sirr.refresh": () => refresh(),
    "sirr.buildProtocol": uri => buildProtocol(uri),
    "sirr.showOutput": () => output.show(true),
    // The live view, the send forms, add and copy (D-32).
    // Together (live) of a saved run that listens.
    "sirr.togetherLive": async item => {
      const name = item && item.data && item.data.name;
      if (name && sessions.togetherTabs) await sessions.togetherTabs.ofSavedRun(name, run => live.runningSession(run));
    },
    "sirr.openLive": async item => {
      const data = item && item.data;
      // D-43 point 2: a port row opens one live view of the port (its protocols together).
      if (data && data.portRow) await live.openPort(Number(data.port));
      else if (data && (data.run || data.name)) await live.openRun(data.run || data.name);
      else await live.pick();
    },
    "sirr.openSendLine": async item => {
      const data = item && item.data;
      if (!data || !data.args) return;
      if (data.form && sendPanels.forms.has(data.form)) { sendPanels.reveal(data.form); return; }  // Its open form
      const state = F.sendStateOfArgs(data.args);
      await sendPanels.open({ ...state, origin: { file: data.file, line: data.line } });
    },
    "sirr.openSendForm": item => { if (item && item.data && item.data.key) sendPanels.reveal(item.data.key); },
    "sirr.addProtocol": async () => {
      const file = await pickFile("Add this protocol");
      if (!file) return;
      const d = { kind: "addProtocol", file, name: stemOf(file) };
      nameDialog(d, async values => {
        const chosen = String(values.file || "").trim();
        if (!chosen) return "File: choose a .hexpat or .ksy file.";
        const answer = await call("protocol-add", { file: chosen, ...(values.name !== stemOf(chosen) ? { name: values.name } : {}) });
        await afterAdd(answer);
        return "";
      }, async (values, form) => {
        const again = await pickFile("Choose");
        if (!again) return;
        const before = stemOf(String(values.file || ""));
        d.file = again;
        if (!values.name || values.name === before) d.name = stemOf(again);
        // The file and the name take the new values: the small dialog is drawn again.
        form.panel.webview.html = F.nameForm(d, nonce());
      });
    },
    "sirr.copyProtocol": async item => {
      const protocol = item && item.data && item.data.name;
      if (!protocol) return;
      nameDialog({ kind: "copyProtocol", protocol, name: `${protocol}-malformed` }, async d => {
        const answer = await call("protocol-copy", { protocol, new: d.name });
        vscode.window.showInformationMessage(`SIRR: ${answer.message}`);
        return "";
      });
    },
    "sirr.newRulesFile": async item => {
      const data = item && item.data;
      const protocol = data && (data.protocol || data.name);
      if (!protocol) return;
      const known = (await protocolsNow()).find(p => p.name === protocol);
      const names = known ? (known.rules_files || []).map(r => r.name) : [protocol];
      nameDialog({ kind: "newRules", protocol, rules: names, from: names.includes(protocol) ? protocol : names[0], name: "malformed" }, async d => {
        const answer = await call("rules-copy", { protocol, new: d.name, from: d.from });
        const document = await vscode.workspace.openTextDocument(vscode.Uri.file(answer.path));
        await vscode.window.showTextDocument(document, { preview: false });
        return "";
      });
    },
    // D-38 point 15: the flow of Build protocol (Problems, the restart offered).
    "sirr.updateProtocol": async item => {
      const protocol = item && item.data && item.data.name;
      if (!protocol) return;
      const file = await pickFile(`Update ${protocol} from this file`);
      if (!file) return;
      await buildFrom(vscode.Uri.file(file), { name: protocol, update: true });
    },
    // The protocol's menu does what a drop does: on Monitor (only the port is
    // asked) and on Send (host:port, then the send form).
    "sirr.listenWith": async item => { if (item && item.data && item.data.name) await portInput(item.data.name, null); },
    "sirr.sendWith": async item => { if (item && item.data && item.data.name) await dropOnSend(undefined, [item.data.name]); },
    "sirr.deleteProtocol": async item => {
      const protocol = item && item.data && item.data.name;
      if (!protocol) return;
      // D-38: "Move to trash…": sirr protocol delete moves the folder into the data folder's .trash.
      const yes = await vscode.window.showWarningMessage(
        `Move the protocol “${protocol}” to the trash? Its folder (schema, parser, rules files, settings) goes to the data folder's .trash; recordings stay.`,
        { modal: true, detail: `runs: sirr protocol delete ${protocol} --yes` }, "Move to trash");
      if (yes === "Move to trash") await removeDo.protocol(item.data, act);
    },
    // D-38 point 10: sirr session delete moves the session folder into the data
    // folder's .trash. Not offered on a session recorded now (context session-live); the server
    // refuses one anyway. Its open tabs (the session tab, a Together tab with it) close after the
    // move: their files are gone.
    "sirr.deleteSession": async item => {
      const data = item && item.data;
      if (!data || !data.path || data.running) return;
      const question = trashSessionQuestion(data.path, data.start);
      const open = sessions.isOpen(data.path);
      const yes = await vscode.window.showWarningMessage(question.message,
        { modal: true, detail: question.detail + (open ? "\n\nIts open tab closes." : "") }, question.button);
      if (yes !== question.button) return;
      const answer = await removeDo.session(data, act);
      if (answer) vscode.window.setStatusBarMessage(`SIRR: ${answer.message}`, 5000);
    },
    // Delete (⌘⌫ on macOS) in a tree: the selected rows, each with its own remove action.
    "sirr.removeSelected": async id => {
      const tree = typeof id === "string" && views[id] ? views[id].tree : null;
      const rows = tree ? [...tree.selection] : [];
      if (rows.length) await removeRows(rows, null);
    },
  };
  // canSelectMany: VS Code calls a menu item with (the clicked row, the selected
  // rows). The remove items take the selection: its rows of the same kind go together.
  const singleRemove = {};
  for (const kind of Object.keys(REMOVE_KINDS)) {
    const id = REMOVE_KINDS[kind].command;
    singleRemove[kind] = commands[id];
    commands[id] = async (item, selected) => {
      const many = Array.isArray(selected) && selected.length > 1 && selected.includes(item);
      if (!many) return singleRemove[kind](item);
      await removeRows(selected, [kind]);
    };
  }
  for (const [id, handler] of Object.entries(commands)) {
    context.subscriptions.push(vscode.commands.registerCommand(id, handler));
  }

  /** D-43 points 1 and 4: protocols dropped on Monitor, all of them (before, only
      the first): on a port that listens they join it after the restart question; on a port
      opened here that does not listen yet they become its protocols (no restart); on "+ Open a
      port…" the port is asked for them; on a saved run, its line or "+ add a line" a line is
      added to it; elsewhere a run starts. One protocol asks only the port, several open the
      Listen form with all of them. */
  async function dropOnMonitor(target, names) {
    const data = target && target.data, kind = String(target && target.contextValue || "");
    const port = data && data.port !== undefined && data.port !== null ? Number(data.port) : null;
    if (kind === "add-port") { await openPortRow(names); return; }
    if (data && data.pending && port !== null) { await setPending(pendingWith(pendingNow(), port, names)); return; }
    if ((LISTENING_ROWS.has(kind) || (data && data.listens)) && port !== null) { await askRestart(port, names); return; }
    const file = kind.startsWith("saved-run") || kind === "add-line" ? data.name : (kind.startsWith("run-line") || kind === "port-protocol") && data.file ? data.file : null;
    if (names.length > 1) await listenDialog({ protocols: names, into: file });
    else await portInput(names[0], file);
  }

  /** Protocols dropped on Send (D-43 point 3): on a target (or one of its
      protocols) each one is added to it, all of them when several are dragged; elsewhere one
      input box asks host:port first (the target is found or made). Nothing is sent before ▷. */
  async function dropOnSend(target, names) {
    const data = target && target.data, kind = String(target && target.contextValue || "");
    if (kind.startsWith("send-target") && data && data.target) { await addToTarget(data.target, names, data.name || undefined); return; }
    if (kind.startsWith("send-line") && data && data.inTarget && data.target) { await addToTarget(data.target, names, data.file); return; }
    const chosen = await askTarget(`Send ${names.join(", ")} to a port`);
    if (chosen) await addToTarget(chosen, names);
  }

  /** D-34 rule 5: a dropped protocol asks only the port; a button changes the rules file. */
  async function portInput(protocol, into) {
    const [protocols, saved, running] = await Promise.all([protocolsNow(), savedNow("run"), api.get("running").then(a => a.runs || [])]);
    const found = protocols.find(p => p.name === protocol);
    const sets = found ? (found.rules_files || []).map(r => r.name) : [];
    let rules = protocol;
    const box = vscode.window.createInputBox();
    const command = port => F.listenCommand({ chosen: [protocol], rules, port, into });
    const draw = () => {
      box.title = into ? `Add a line to ${into}: ${protocol}` : `Listen with ${protocol}`;
      box.prompt = `Enter runs: ${command(box.value.trim())}`;
      box.buttons = sets.length > 1 ? [{ iconPath: uiIcon("checklist"), tooltip: `Rules file: ${rules}.rules.ini (click: the next one)` }] : [];
    };
    box.placeholder = "Port, for example 5007";
    box.value = String(nextPort(running, saved));
    draw();
    box.onDidChangeValue(() => { box.validationMessage = undefined; draw(); });
    box.onDidTriggerButton(() => { rules = sets[(sets.indexOf(rules) + 1) % sets.length]; draw(); });
    box.onDidAccept(async () => {
      if (!F.isPort(box.value)) { box.validationMessage = "Give a port between 1 and 65535."; return; }
      box.busy = true;
      const port = Number(box.value.trim());
      try {
        await live.openStarted(await call("start", F.listenBody({ chosen: [protocol], rules, port, into: into || null })));
        box.hide();
      } catch (error) {
        box.hide();
        const text = errorText(error);
        if (/listens already/.test(text)) {
          const choice = await vscode.window.showErrorMessage(`SIRR: ${text}`, `Add ${protocol} to it (restart)`);
          if (choice) await askRestart(port, [protocol]);
        } else vscode.window.showErrorMessage(`SIRR: ${text}`);
      }
    });
    box.onDidHide(() => box.dispose());
    box.show();
  }

  /** The protocols that listen on `port` now (/api/running). */
  async function protocolsOnPort(port) {
    const runs = (await api.get("running").catch(() => ({ runs: [] }))).runs || [];
    return runs.filter(r => Number(r.port) === Number(port)).map(r => r.protocol).filter(Boolean);
  }

  /** D-22 rule 4, D-34 rule 5: protocols join a port that listens only after a question
      (every protocol dropped). */
  async function askRestart(port, names) {
    const onPort = await protocolsOnPort(port);
    const added = [].concat(names).map(String).filter((p, i, all) => !onPort.includes(p) && all.indexOf(p) === i);
    if (!added.length) { vscode.window.showInformationMessage(`SIRR: ${andList([].concat(names))} listen${[].concat(names).length === 1 ? "s" : ""} on udp/${port} already.`); return; }
    await restartPort(port, onPort, [...onPort, ...added]);
  }

  /** The one restart of a port with other protocols (a drop, Remove from this port…):
      the question (restartQuestion: the gap, the sessions split), then stop and start. */
  async function restartPort(port, before, after) {
    const ask = restartQuestion(port, before, after);
    const choice = await vscode.window.showWarningMessage(ask.message, { modal: true, detail: ask.detail }, ask.button);
    if (choice !== ask.button) return;
    await restartNow(port, after, act);
  }

  /** The restart itself, without the question: stop, then start with `after` and its live views
      (`run`: act, or the run of a remove of several rows that collects the refusals). */
  async function restartNow(port, after, run) {
    const stopped = await run("stop", { port });
    const answer = stopped ? await run("start", { protocols: after, ports: [port] }) : null;
    if (answer) await live.openStarted(answer);
  }

  return { dropOnMonitor, dropOnSend, sendPanels, live, askRestart };
}

/** The rows of a port that listens (and their protocol and ≠ other rows): a drop
    on them restarts the port with the dropped protocols. */
const LISTENING_ROWS = new Set(["running-adhoc", "run-line-live", "port-protocol-live", "port-other"]);

const SEND_FLAGS = { "--host": "host", "--rules": "rules", "--rate": "rate", "--count": "count", "--invalid": "invalid",
                     "--truncate": "truncate", "--seed": "seed", "--max-count": "max_count", "--port": "port" };

/** A saved send line's words back to a send request body. */
function sendBodyOf(args) {
  const body = { set: [] };
  for (let i = 0; i < args.length; i++) {
    const word = String(args[i]);
    if (word === "--set") body.set.push(String(args[++i]));
    else if (word === "--wild") body.wild = true;
    else if (word === "--keep") body.keep = true;
    else if (word in SEND_FLAGS) body[SEND_FLAGS[word]] = args[++i];
    else if (word.startsWith("--")) i++;
    else if (!body.protocol) body.protocol = word;
  }
  if (body.port !== undefined) body.port = Number(body.port);
  return body;
}

module.exports = { registerCommands, sendBodyOf };
