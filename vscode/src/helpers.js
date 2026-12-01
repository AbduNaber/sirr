// @ts-check
/* Pure helpers shared by the views and commands; they mirror the viewer's monitor.js. */
"use strict";

/** True on Windows, where SIRR writes its command lines for PowerShell (sirr.run.runspec.command_line). */
const ON_WINDOWS = typeof process !== "undefined" && process.platform === "win32";

/** protocols, ports, rules of a saved line's words. */
function parseRunArgs(args) {
  const out = { protocols: [], ports: [], rules: null };
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--port") out.ports = String(args[++i] || "").split(",").map(Number).filter(Boolean);
    else if (args[i] === "--rules") out.rules = args[++i] || null;
    else if (String(args[i]).startsWith("--")) i++;
    else out.protocols.push(args[i]);
  }
  return out;
}

/** The run names a saved line starts: meter@5005, or port-5005-unmatched. */
function lineRunNames(args) {
  const { protocols, ports } = parseRunArgs(args);
  if (!protocols.length) return ports.map(port => `port-${port}-unmatched`);
  return protocols.flatMap(p => ports.map(port => `${p}@${port}`));
}

/** A run name back to a start request body. */
function startBodyOf(name) {
  const bare = /^port-(\d+)-unmatched$/.exec(name);
  if (bare) return { port: Number(bare[1]) };
  const at = name.lastIndexOf("@");
  return { protocols: [name.slice(0, at)], port: Number(name.slice(at + 1)) };
}

/** "lab, line 2" or "not saved" (D-38: not "ad hoc"). */
function originText(run) {
  return run.saved ? `${String(run.saved.file).replace(/\.run$/, "")}, line ${run.saved.line}` : "not saved";
}

/** The status bar's "lab: 5005, 5006 · not saved: 5009": the ports that listen, grouped by
    the saved run that started them (D-25 rule 3), as /api/running's text but in the words of
    the UI (D-38). */
function listeningText(runs) {
  const groups = new Map();
  for (const run of runs || []) {
    const name = run.saved ? String(run.saved.file || "").replace(/\.run$/, "") : "not saved";
    if (!groups.has(name)) groups.set(name, []);
    if (!groups.get(name).includes(Number(run.port))) groups.get(name).push(Number(run.port));
  }
  if (!groups.size) return "nothing listens";
  const names = [...groups.keys()].sort((a, b) => (a === "not saved") - (b === "not saved") || (a < b ? -1 : a > b ? 1 : 0));
  return names.map(name => `${name}: ${groups.get(name).sort((a, b) => a - b).join(", ")}`).join(" · ");
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** D-38, one form for a date: "Nov 24 14:29"; "Nov 24 2025 14:29" when it is not the year
    of `now`. Local time, as the session folders are named. */
function dateText(date, now = new Date()) {
  const p = x => String(x).padStart(2, "0");
  const year = date.getFullYear() === now.getFullYear() ? "" : ` ${date.getFullYear()}`;
  return `${MONTHS[date.getMonth()]} ${date.getDate()}${year} ${p(date.getHours())}:${p(date.getMinutes())}`;
}

/** The start of a session as a Date: its start time (ISO, from session.json) or its folder
    name (20261124-142900, or 20261124-142900-2); null when the text is neither. */
function sessionStart(text) {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-\d+)?$/.exec(String(text || ""));
  if (m) return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]), Number(m[6]));
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(String(text || ""))) return null;
  const date = new Date(String(text).replace(/(\.\d{3})\d+/, "$1"));  // microseconds: not every engine reads them
  return isNaN(date.getTime()) ? null : date;
}

/** A moment in the one date form with the local time to the millisecond,
    "Nov 24 11:12:05.185" (the time of day as the tab and the status bar item show it), of an
    ISO time such as a record's timestamp; the text itself when it is not a date. Pure. */
function momentText(text, now = new Date()) {
  const date = sessionStart(text);
  if (!date || /^\d{8}-/.test(String(text))) return String(text || "");
  return `${dateText(date, now)}:${String(date.getSeconds()).padStart(2, "0")}.${String(date.getMilliseconds()).padStart(3, "0")}`;
}

/** "Nov 24 14:29" of a session (its start time or folder name); the text itself when it is
    not a date. */
function sessionDate(text, now = new Date()) {
  const date = sessionStart(text);
  return date ? dateText(date, now) : String(text || "");
}

/** D-38: a run is named protocol@port (its run name; port-N-unmatched when it has no
    protocol). The title of a session tab: "demo@5001 · live" while it records, else
    "demo@5001 · Nov 24 14:29" (`start`: the session's start time, when known; else the date
    of the folder name). `path`: "demo@5001/20261124-142900". */
function sessionTitle(path, { live = false, start = null, now = new Date() } = {}) {
  const [run, name] = String(path).split("/");
  if (live) return `${run} · live`;
  return `${run} · ${sessionDate(start && sessionStart(start) ? start : name, now)}`;
}

/** A duration: "45 s", "12 min", "2 h 05 min", "3 d 4 h". Pure. */
function durationText(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${String(Math.floor(s % 3600 / 60)).padStart(2, "0")} min`;
  return `${Math.floor(s / 86400)} d ${Math.floor(s % 86400 / 3600)} h`;
}

/** D-38 point 10: the row of a session in Recordings, from a row of the list
    of /api/list (`name`, `info`: its session.json, `modified`, `size`, `running`). The label is
    its start ("Nov 24 14:58"); the description its duration, messages and anomalies, "12 min ·
    100,000 msg · 3 ⚠ 0 ✗" (warned messages, decoding errors; unmatched and dropped when there
    are some: SIGNS); a session recorded now is "recording" (its numbers are in its live view); one
    that was not shut down properly has "≥" before its duration (up to the last update of its
    session.json). The folder name is in the tooltip. `run`: the run folder, demo@5001. Pure. */
function sessionRow(run, session, now = new Date()) {
  const info = session.info || {}, counters = info.counters || {};
  const folder = `${run}/${session.name}`;
  const start = sessionStart(info.start) || sessionStart(session.name);
  const label = start ? dateText(start, now) : String(session.name);
  const parts = [];
  let note = "";
  if (session.running) parts.push("recording");
  else {
    const end = info.end ? sessionStart(info.end) : session.modified ? new Date(session.modified) : null;
    if (start && end) parts.push(`${info.end ? "" : "≥ "}${durationText((end.getTime() - start.getTime()) / 1000)}`);
    if (!info.end) note = "not shut down properly: the duration is up to the last update of session.json";
    if (Number.isFinite(counters.recorded)) parts.push(`${counters.recorded.toLocaleString("en-US")} msg`);
    if (Number.isFinite(counters.warned) || Number.isFinite(counters.errors)) {
      parts.push(anomalyText({ warnings: counters.warned, errors: counters.errors, unmatched: counters.unmatched, dropped: counters.dropped }));  // SIGNS
    }
  }
  const size = sizeText(session.size);
  return { label, description: parts.join(" · "), tooltip: [`${folder} · ${size}`, note].filter(Boolean).join("\n"),
           context: session.running ? "session-live" : "session", path: folder };
}

/** The size of a session folder: "empty", "812 B", "34 KB", "12.3 MB". Pure. */
function sizeText(bytes) {
  if (!bytes) return "empty";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** The question of "Move to trash…" of a session, and the command it runs. Pure. */
function trashSessionQuestion(path, start, now = new Date()) {
  return { message: `Move the session “${sessionTitle(path, { start, now })}” to the trash?`,
           detail: `runs: sirr session delete ${path} --yes`, button: "Move to trash" };
}

/** "meter", "meter and status", "meter, status and weather". Pure. */
function andList(names) {
  const n = [...(names || [])].map(String);
  return n.length < 2 ? n.join("") : `${n.slice(0, -1).join(", ")} and ${n[n.length - 1]}`;
}

const BARE_RUN = /^port-(\d+)-unmatched$/;

/** The rules file a protocol row names: "night.rules.ini" when it is not the protocol's own
    (`rules`: "night", "night.rules.ini" or null). Pure. */
function rulesNote(protocol, rules) {
  const name = String(rules || "").replace(/\.rules\.ini$/, "");
  return name && name !== protocol ? `${name}.rules.ini` : "";
}

/** D-43 point 2: one row for a port, `udp/5005`, "meter, status · listening", as a
    tree: one row for each protocol and, while the port listens, `≠ other` (its unmatched
    session, port-5005-unmatched). `protocols`: the protocols the row names (a saved line, a
    port opened with "+ Open a port…"); `live`: the runs of /api/running on the port (empty: it
    does not listen); a protocol that listens and that the row does not name comes after them,
    with `extra` as its note. A click on the port opens one live view of the port (`data.portRow`),
    on a protocol that listens its live view, on `≠ other` the unmatched session's. Pure. */
function portRow(port, { protocols = [], rules = null, live = [], extra = "", empty = "no protocol", context = "", idleContext = "",
                         data = {}, tooltip = "", childData = {} }) {
  const listening = live.length > 0;
  const pending = Boolean(data.pending);
  const runOf = p => live.find(r => r.protocol === p) || null;
  const all = [...protocols, ...live.map(r => r.protocol).filter(p => p && !protocols.includes(p))];
  const children = all.map(p => {
    const run = runOf(p);
    const notes = [rulesNote(p, run ? run.rules_file : rules)];
    if (listening && !run) notes.push("not listening");
    if (!protocols.includes(p) && extra) notes.push(extra);
    return { label: p, description: notes.filter(Boolean).join(" · "),
             tooltip: run ? `${run.name}\nClick: open its live view` : pending ? `${p} on udp/${port}: it listens after ▷ on udp/${port}` : `${p}@${port}`,
             context: run ? "port-protocol-live" : pending ? "port-protocol-pending" : "port-protocol", icon: "sirr-protocol",
             open: run ? [run.name] : null,
             data: { ...childData, port, protocol: p, ...(run ? { run: run.name } : {}), ...(listening ? { listens: true } : {}), ...(pending ? { pending: true } : {}) },
             children: [] };
  });
  // ≠ other only from the first datagram that no protocol of the port reads
  // (unmatchedOf: /api/running's "unmatched"), with their count, in the warning colour; a port
  // without a protocol (its whole session is the unmatched one), or an older server, as before.
  const unmatched = unmatchedOf(live);
  if (listening && (!all.length || unmatched === null || unmatched > 0)) {
    const other = `port-${port}-unmatched`;
    const count = all.length && unmatched ? datagramsText(unmatched) : "";
    children.push({ label: "≠ other", description: count, tooltip: `${other}: the datagrams that no protocol of udp/${port} reads${count ? ` (${count})` : ""}\nClick: open its live view`,
                    context: "port-other", icon: count ? "warning" : "sirr-recording", open: [other], data: { port, run: other }, children: [] });
  }
  return { label: `udp/${port}`, description: `${all.length ? all.join(", ") : empty}${listening ? " · listening" : ""}`, tooltip,
           context: listening ? context : idleContext, icon: listening ? "sirr-port-live" : "sirr-port-idle",
           open: listening ? live.map(r => r.name) : null, data: { ...data, port, portRow: true, runs: live.map(r => r.name) }, children };
}

/** "12 datagrams", "1 datagram". Pure. */
function datagramsText(n) { const k = Number(n) || 0; return `${k.toLocaleString("en-US")} datagram${k === 1 ? "" : "s"}`; }

/** The datagrams of a port's unmatched session recorded now, from its runs of /api/running (the
    largest "unmatched" of them), or null when the server does not say (an older one). Pure. */
function unmatchedOf(runs) {
  const counts = (runs || []).map(run => run && run.unmatched).filter(n => n !== undefined && n !== null && Number.isFinite(Number(n)));
  return counts.length ? Math.max(...counts.map(Number)) : null;
}

/** The unmatched sessions that Recordings leaves out now: of each port that
    listens with protocols while no datagram reached its unmatched session (unmatchedOf 0), its
    run folder name `port-N-unmatched`; its session recorded now is not listed (ended ones are).
    `runs`: /api/running's runs. Pure. */
function hiddenUnmatched(runs) {
  const ports = [...new Set((runs || []).filter(run => run.protocol).map(run => Number(run.port)))];
  return new Set(ports.filter(port => unmatchedOf((runs || []).filter(run => Number(run.port) === port)) === 0)
    .map(port => `port-${port}-unmatched`));
}

/** D-38 point 1, D-43 points 2 and 4: Monitor's one list of
    ports, as plain rows (`label`, `description`, `tooltip`, `context`, `icon`, `data`,
    `children`; `open`: the run names a click opens the live view of, or null; `click`: the
    command a click runs with the row's data). `runs`: /api/running's runs; `savedRuns`: the
    saved files of kind "run"; `pending`: the ports opened with "+ Open a port…" that do not
    listen yet ({port, protocols}). The top row is always "Ports". One saved run: Ports is that
    saved run (its name as description, D-25 rule 5) and its lines are directly below it;
    several: a group for each, by name. Each line is one port row for each port it names
    (portRow: ● "listening" while a run of the line listens, then with every run of that port;
    ○ when idle; the icons sirr-port-live and sirr-port-idle, and the text says
    "listening" too, so colour is not the only sign). Each saved run keeps its "+ add a line
    (or drop a protocol)" row (D-38 point 3). The ports that no saved line holds are one more
    group, "not saved": one port row for each port that listens (a shared port is one row),
    then the ports kept here that do not listen (opened with "Open a port…", or not saved and
    stopped: "no protocol yet" when they have none; ▷ starts them). Pure. */
function portsTree(runs, savedRuns, pending = []) {
  const live = new Map((runs || []).map(run => [run.name, run]));
  const onPort = port => (runs || []).filter(run => Number(run.port) === port);
  const named = new Set();
  // The server places every run (run.saved with saved_how, the status bar's and Stop's source):
  // a run is under the line it names, a run with saved null under none. An older server (a run
  // with saved but no saved_how): a run with run.saved under that line, else, as before, under
  // every line that names it.
  const placed = !(runs || []).some(run => run.saved && run.saved.file && !run.saved_how);
  const sameLine = (run, file, line) => savedNameOf(run) === file.name && Number(run.saved.line) === Number(line.line);
  const belongs = (run, file, line) => placed ? Boolean(run.saved && run.saved.file) && sameLine(run, file, line)
    : !run.saved || !run.saved.file || sameLine(run, file, line);
  const lineRows = file => line => {
    const args = line.args || [];
    const { protocols, ports, rules } = parseRunArgs(args);
    const names = lineRunNames(args);
    const mine = name => live.has(name) && belongs(live.get(name), file, line);
    names.forEach(name => { if (!live.has(name) || mine(name)) named.add(name); });
    return ports.map(port => {
      const on = names.some(name => portOfRun(name) === port && mine(name));
      const runsHere = on ? onPort(port) : [];
      runsHere.forEach(run => named.add(run.name));  // a port listens as one process: its runs go with the line
      return portRow(port, { protocols, rules, live: runsHere, extra: "not in the line", context: "run-line-live", idleContext: "run-line",
                             data: { file: file.name, line: line.line, args, names }, childData: { file: file.name },
                             tooltip: `${line.command || ""}\n${file.name}.run, line ${line.line}${on ? "\nClick: open the live view of the port" : ""}` });
    });
  };
  const addLine = file => ({ label: "Add a line…", description: "", tooltip: `sirr run … --save ${file.name}`,
                             context: "add-line", icon: "add", open: null, click: "sirr.addLine", data: { name: file.name }, children: [] });
  const files = (savedRuns || []).map(file => {
    const lines = (file.lines || []).flatMap(lineRows(file));
    return { file, lines, live: lines.some(line => line.open), add: addLine(file) };
  });
  const rest = (runs || []).filter(run => !named.has(run.name));
  const restPorts = [...new Set(rest.map(run => Number(run.port)))].sort((a, b) => a - b);
  const notSaved = restPorts.map(port => {
    const here = rest.filter(run => Number(run.port) === port), first = here[0];
    return portRow(port, { live: here, context: "running-adhoc", idleContext: "running-adhoc", data: { ...first },
                           tooltip: `${first.command}\n${first.saved ? `${originText(first)}, ` : ""}process ${first.pid}, since ${first.start ? sessionDate(first.start) : "?"}\nClick: open the live view of the port` });
  });
  const opened = pendingLeft(pending, runs).map(p => portRow(p.port, {
    protocols: p.protocols, empty: "no protocol yet", idleContext: "port-pending",
    data: { pending: true, protocols: p.protocols, args: [...p.protocols, "--port", String(p.port)] },
    tooltip: `Not listening: ▷ starts it. + (Add a protocol…) or a drop of protocols here adds them.\n▷ runs: sirr run ${[...p.protocols, "--port", p.port].join(" ")}` }));
  const all = [...notSaved, ...opened];
  const group = all.length ? [{ label: "not saved", description: "", tooltip: "Ports that no saved run holds: Save… keeps one",
                                context: "group", icon: "sirr-not-saved", open: null, data: null, children: all }] : [];
  const savedRow = (f, label, description) => ({
    label, description, tooltip: `${f.file.name}.run: sirr run --saved ${f.file.name}`, context: f.live ? "saved-run-live" : "saved-run",
    icon: "sirr-saved-run", open: null, data: { name: f.file.name, kind: "run" }, children: [...f.lines, f.add] });
  if (files.length === 1) {
    const [f] = files;
    const row = savedRow(f, "Ports", f.file.name + (f.file.problem ? ` · ${f.file.problem}` : ""));
    row.children = [...f.lines, f.add, ...group];
    return row;
  }
  const count = f => (f.file.lines || []).length;
  const groups = files.map(f => savedRow(f, f.file.name, f.file.problem || `${count(f)} line${count(f) === 1 ? "" : "s"}`));
  return { label: "Ports", description: "", tooltip: "", context: "group", icon: "list-unordered", open: null, data: null,
           children: [...groups, ...group] };
}

/* D-43 point 4: the ports opened with "+ Open a port…" that do not listen yet,
   kept in the workspace state as [{port, protocols}]. Pure. */

/** The list as it is kept: valid ports, each one time, its protocols each one time. */
function pendingList(value) {
  const out = [];
  for (const item of Array.isArray(value) ? value : []) {
    const port = Number(item && item.port);
    if (!Number.isInteger(port) || port < 1 || port > 65535 || out.some(p => p.port === port)) continue;
    const protocols = [];
    for (const name of Array.isArray(item.protocols) ? item.protocols : []) if (name && !protocols.includes(String(name))) protocols.push(String(name));
    out.push({ port, protocols });
  }
  return out;
}
/** The list with `port` (at its end when it is new) and `names` added to its protocols. */
function pendingWith(list, port, names = []) {
  const out = pendingList(list);
  if (!out.some(p => p.port === Number(port))) return pendingList([...out, { port: Number(port), protocols: names }]);
  return pendingList(out.map(p => p.port === Number(port) ? { port: p.port, protocols: [...p.protocols, ...names] } : p));
}
/** The list without the protocol `name` on `port`. */
function pendingWithout(list, port, name) {
  return pendingList(list).map(p => p.port === Number(port) ? { port: p.port, protocols: p.protocols.filter(x => x !== name) } : p);
}
/** The list without `port`. */
function pendingRemove(list, port) { return pendingList(list).filter(p => p.port !== Number(port)); }
/** The ports of the list that do not listen (`runs`: /api/running's runs): a port that listens is an ordinary port row. */
function pendingLeft(list, runs) { return pendingList(list).filter(p => !(runs || []).some(run => Number(run.port) === p.port)); }
/** "Add a protocol…" (+) of a port row that does not listen: the protocols that are not on the
    port yet, as Quick Pick items (several can be picked); `protocols`: /api/protocols. Pure. */
function addToPortItems(protocols, onPort) {
  const on = new Set((onPort || []).map(String));
  return (protocols || []).filter(p => p && p.name && !on.has(String(p.name)))
    .map(p => ({ label: String(p.name), description: [p.source, p.parser].filter(Boolean).join(" · ") }));
}

/** The ports of a protocol that its row in Protocols names: the ports it listens
    on now and the ports a row holds it on (a saved line, a port kept here), never a port with no
    row (the server's "ports" are every port it was ever recorded on). Sorted. Pure. */
function protocolPorts(name, runs, savedRuns, pending) {
  const ports = new Set((runs || []).filter(run => run.protocol === name).map(run => Number(run.port)));
  for (const file of savedRuns || []) {
    for (const line of file.lines || []) {
      const parsed = parseRunArgs(line.args || []);
      if (parsed.protocols.includes(name)) parsed.ports.forEach(port => ports.add(port));
    }
  }
  for (const p of pendingList(pending)) if (p.protocols.includes(name)) ports.add(p.port);
  return [...ports].filter(Number.isInteger).sort((a, b) => a - b);
}

/** The ports this window keeps as rows: a port opened with "Open a port…", and a
    port that listens and no saved line holds (the "not saved" ports), with the protocols that
    listen on it now; after it stops (■, Stop every run, a terminal, or by itself) its row stays,
    not listening, with ▷, as an opened port. A port a saved line names leaves the list (the saved
    run holds it); Remove… takes a row away (pendingRemove). `runs`: /api/running's runs;
    `savedRuns`: the saved files of kind "run". The list in its order, new ports at its end. Pure. */
function pendingKeep(list, runs, savedRuns) {
  const held = new Set((savedRuns || []).flatMap(file => (file.lines || []).flatMap(line => parseRunArgs(line.args || []).ports)));
  const out = pendingList(list).filter(p => !held.has(p.port));
  const listening = [...new Set((runs || []).map(run => Number(run.port)))].filter(port => Number.isInteger(port) && !held.has(port));
  for (const port of listening) {
    const protocols = (runs || []).filter(run => Number(run.port) === port && run.protocol).map(run => String(run.protocol)).sort();
    const at = out.findIndex(p => p.port === port);
    if (at >= 0) out[at] = { port, protocols };
    else out.push({ port, protocols });
  }
  return pendingList(out);
}

/** D-22 rule 4, D-43 point 5: the question before a port that listens restarts
    with other protocols: "Restart udp/5005 with meter and status?" (a protocol added) or "Restart
    udp/5005 without meter?" (only removed); the detail says that the sessions split and that the
    short gap is not recorded, and gives the commands; with no protocol left, the datagrams are
    shown as bytes (D-23). Pure. */
function restartQuestion(port, before, after) {
  const was = before || [], next = after || [];
  const removed = was.filter(p => !next.includes(p)), added = next.filter(p => !was.includes(p));
  const message = removed.length && !added.length ? `Restart udp/${port} without ${andList(removed)}?` : `Restart udp/${port} with ${andList(next)}?`;
  const bytes = next.length ? "" : " With no protocol, the datagrams are shown as bytes.";
  return { message, button: "Restart",
           detail: `The sessions split: a new session starts for each protocol of udp/${port}; the current sessions are kept. ` +
                   `Datagrams that arrive in the short gap are not recorded.${bytes}\n\nsirr stop --port ${port}\nsirr run ${[...next, "--port", port].join(" ")}` };
}

/** D-43 point 2, D-42 point 2: the live views a start (or a click on a port)
    opens, of its run names: one for each port, in their order. A port with one protocol (or
    none) opens the live view of its run ({run}); a port with several protocols one live
    Together view of them ({runs, title: "udp/5005"}, sorted: the same port gives the same
    tab). `together` (sirr.liveTabs = together) with several runs: one Together view of every
    run ({runs, title: null}). Pure. */
function liveTabsPlan(names, together = false) {
  const all = (names || []).map(String).filter(name => portOfRun(name) !== null);
  if (together && all.length > 1) return [{ runs: all, title: null }];
  const ports = new Map();
  for (const name of all) {
    const port = portOfRun(name);
    if (!ports.has(port)) ports.set(port, []);
    ports.get(port).push(name);
  }
  return [...ports.entries()].map(([port, here]) => {
    const protocols = here.filter(name => !BARE_RUN.test(name)).sort();
    return protocols.length > 1 ? { runs: protocols, title: `udp/${port}` } : { run: protocols[0] || here[0] };
  });
}

/** The recordings that do not listen now, newest first (a listening port's unmatched companion hidden). */
function recentRuns(configs, running, limit = 5) {
  const live = new Set(running.map(r => r.name)), ports = new Set(running.map(r => r.port));
  const companion = name => { const m = /^port-(\d+)-unmatched$/.exec(name); return m && ports.has(Number(m[1])); };
  return configs.filter(c => !live.has(c.name) && !companion(c.name))
    .sort((a, b) => (a.latest < b.latest ? 1 : a.latest > b.latest ? -1 : 0)).slice(0, limit);
}

/** The words of a run's command line without "sirr run" (for Save… of a run that is not saved):
    read as shellWords reads it, so a quoted path stays one word. */
function runWords(command, windows = ON_WINDOWS) {
  const words = shellWords(command, windows);
  return words[0] === "sirr" && words[1] === "run" ? words.slice(2) : words;
}

/** The port of a run name: 5005 of meter@5005 or of port-5005-unmatched; null for another text. */
function portOfRun(name) {
  const bare = /^port-(\d+)-unmatched$/.exec(String(name));
  if (bare) return Number(bare[1]);
  const at = /@(\d+)$/.exec(String(name));
  return at ? Number(at[1]) : null;
}

/** The first run of each port, in order: what a start opens, one live tab per port. */
function firstRunPerPort(names) {
  const seen = new Set(), out = [];
  for (const name of names || []) {
    const port = portOfRun(name);
    if (port === null || seen.has(port)) continue;
    seen.add(port);
    out.push(name);
  }
  return out;
}

/** A port to offer in the listen form: one above the highest port in use or saved; 5005 first. */
function nextPort(running, saved) {
  const ports = [...(running || []).map(r => Number(r.port)),
                 ...(saved || []).flatMap(f => (f.lines || []).flatMap(l => parseRunArgs(l.args || []).ports))].filter(Boolean);
  return ports.length ? Math.min(65535, Math.max(...ports) + 1) : 5005;
}

/** Whether two file paths name the same file: on Windows the case does not count (VS Code
    writes c:\, SIRR C:\) and / is \. `resolve` is path.resolve (or path.win32.resolve). */
function samePathText(a, b, platform, resolve) {
  const norm = p => { const r = resolve(String(p)); return platform === "win32" ? r.replace(/\//g, "\\").toLowerCase() : r; };
  return norm(a) === norm(b);
}

/** D-36, Build protocol: what a Build of `file` does. The protocol last built from it
    (`built_from`) is updated; else the installed protocol with the file's name; else a new
    protocol of that name is added (`ask`: the user may choose another protocol instead).
    `stem` is the file name without .hexpat/.ksy. Pure. */
function buildTarget(protocols, file, stem, same) {
  const built = protocols.find(p => p.built_from && same(p.built_from, file));
  if (built) return { name: built.name, update: true, ask: false };
  const named = protocols.find(p => p.name === stem && p.parser === "ok");
  if (named) return { name: named.name, update: true, ask: false };
  return { name: stem, update: false, ask: protocols.length > 0 };
}

/** D-38 point 2: whether closing the live tab of `run` asks "Stop
    recording?": the setting sirr.askOnCloseLive is on (`enabled`), the window does not close,
    the tab was live, the run still records (`running`: the names /api/running lists) and no
    other view of it is open (`open`: the runs of the other live session tabs and of the live
    Together tabs). Pure. */
function askOnClose({ enabled, closing, live, run, running, open }) {
  return Boolean(enabled && !closing && live && run && (running || []).includes(run) && !(open || []).includes(run));
}

/** The question of a closed live tab: "demo@5001 still records (1,779 messages). Stop recording?";
    and its detail: what the stop stops (the whole port: every run on it). Pure. */
function closeQuestion(run, count, onPort) {
  const messages = Number.isFinite(count) ? ` (${count.toLocaleString("en-US")} ${count === 1 ? "message" : "messages"})` : "";
  const port = portOfRun(run), others = (onPort || []).filter(name => name !== run);
  return { message: `${run} still records${messages}. Stop recording?`,
           detail: others.length ? `Stop recording stops udp/${port}: ${[run, ...others].join(", ")}. The sessions are kept.`
             : `Stop recording stops udp/${port}; the session is kept.` };
}

/** The question of "Stop every run": "Stop every run? demo@5001, status@5001, demo@5014" (null:
    the runs are not known). Pure. */
function stopAllQuestion(names) {
  return names && names.length ? `Stop every run? ${names.join(", ")}` : "Stop every run?";
}

/* A section header of a rules file, read in one place (the CodeLens, hover,
   completion, quick fix, Problems, the outline, the preview and the menus of a session tab).
   Its path may have indexes: "[samples[*].value]" is the path samples[*].value (before, a
   header was read up to its first "]": "samples[*"). As configparser reads it, text after the
   closing "]" (a comment) does not count. */
const SECTION_HEADER = /^(\s*\[\s*)((?:[^\[\]#\s]|\[[^\]]*\])*)\s*(?:#([^\]]*))?(\])?(.*)$/;
/** A line that starts a section: `[path]` or `[path #label]`. `path` (its indexes as written),
    `label` (null without "#"), `start` (where the path starts in the line), `closed` (the "]"
    is there), `rest` (the text after the header, or what could not be read in an unclosed
    one). null: the line is not a header. Pure. */
function sectionHeader(line) {
  const m = SECTION_HEADER.exec(String(line ?? ""));
  if (!m) return null;
  return { path: m[2], label: m[3] === undefined ? null : m[3].trim(), start: m[1].length, closed: m[4] === "]", rest: m[5] };
}
/** A complete header with a path (what configparser takes as a section), else null. Pure. */
function ruleSection(line) { const h = sectionHeader(line); return h && h.closed && h.path ? h : null; }

/* The menus in the tabs. The copy texts and the JSON of /api/message as the
   server wrote it: the text is cut, not parsed, so that 64-bit numbers stay exact. */

const JSON_SPACE = " \t\n\r";
function jsonSkip(t, i) { while (i < t.length && JSON_SPACE.includes(t[i])) i++; return i; }
/** The index after the JSON value that starts at `i`. */
function jsonEnd(t, i) {
  const c = t[i];
  if (c === '"') { i++; while (i < t.length && t[i] !== '"') i += t[i] === "\\" ? 2 : 1; return i + 1; }
  if (c === "{" || c === "[") {
    let depth = 0;
    for (; i < t.length; i++) {
      const d = t[i];
      if (d === '"') { i = jsonEnd(t, i) - 1; continue; }
      if (d === "{" || d === "[") depth++;
      else if ((d === "}" || d === "]") && --depth === 0) return i + 1;
    }
    return i;
  }
  while (i < t.length && !",}]".includes(t[i]) && !JSON_SPACE.includes(t[i])) i++;
  return i;
}
/** The text of a member of a JSON text: `keys` are object keys and array indexes; "*" is every
    element of an array (their texts in one array). undefined: there is none. Pure. */
function jsonMemberText(text, keys) {
  const t = String(text ?? "");
  const at = (i, k) => {
    i = jsonSkip(t, i);
    if (i >= t.length) return undefined;
    if (k === keys.length) return t.slice(i, jsonEnd(t, i));
    const key = keys[k];
    if (t[i] === "{" && typeof key === "string" && key !== "*") {
      i = jsonSkip(t, i + 1);
      while (t[i] === '"') {
        const end = jsonEnd(t, i), name = JSON.parse(t.slice(i, end));
        i = jsonSkip(t, end); if (t[i] !== ":") return undefined;
        const value = jsonSkip(t, i + 1);
        if (name === key) return at(value, k + 1);
        i = jsonSkip(t, jsonEnd(t, value)); if (t[i] === ",") i = jsonSkip(t, i + 1);
      }
      return undefined;
    }
    if (t[i] === "[" && (typeof key === "number" || key === "*")) {
      const items = [];
      i = jsonSkip(t, i + 1);
      for (let index = 0; i < t.length && t[i] !== "]"; index++) {
        if (key === "*") { const item = at(i, k + 1); if (item !== undefined) items.push(item); }
        else if (index === key) return at(i, k + 1);
        i = jsonSkip(t, jsonEnd(t, i)); if (t[i] === ",") i = jsonSkip(t, i + 1);
      }
      return key === "*" ? `[${items.join(", ")}]` : undefined;
    }
    return undefined;
  };
  return at(0, 0);
}
/** A JSON text indented as JSON.stringify(value, null, 2) writes it, without parsing it. Pure. */
function prettyJson(text, indent = "  ") {
  const t = String(text);
  let out = "", depth = 0;
  for (let i = 0; i < t.length; i++) {
    const c = t[i];
    if (c === '"') { const end = jsonEnd(t, i); out += t.slice(i, end); i = end - 1; }
    else if (c === "{" || c === "[") {
      const j = jsonSkip(t, i + 1);
      if (t[j] === (c === "{" ? "}" : "]")) { out += c + t[j]; i = j; }
      else { depth++; out += `${c}\n${indent.repeat(depth)}`; }
    }
    else if (c === "}" || c === "]") { depth--; out += `\n${indent.repeat(depth)}${c}`; }
    else if (c === ",") out += `,\n${indent.repeat(depth)}`;
    else if (c === ":") out += ": ";
    else if (!JSON_SPACE.includes(c)) out += c;
  }
  return out;
}
/** The keys of a field path: "samples[2].value" -> ["samples", 2, "value"]; [*] is "*". Pure. */
function fieldKeys(path) {
  return [...String(path).matchAll(/([A-Za-z_][A-Za-z0-9_]*)|\[(\d+|\*)\]/g)].map(m => m[1] !== undefined ? m[1] : m[2] === "*" ? "*" : Number(m[2]));
}
/** The value of a field in the JSON text of decoded fields, as the message panel writes it: an
    enum "NAME (value)", a string as it is, a number exact; "(not in this message)". Pure. */
function fieldValueText(fieldsText, path) {
  const raw = fieldsText === undefined ? undefined : jsonMemberText(fieldsText, fieldKeys(path));
  if (raw === undefined) return "(not in this message)";
  if (raw.startsWith('"')) return JSON.parse(raw);
  if (raw.startsWith("{")) {
    const name = jsonMemberText(raw, ["name"]), value = jsonMemberText(raw, ["value"]);
    let keys = -1; try { keys = Object.keys(JSON.parse(raw)).length; } catch (error) { /* not JSON */ }
    if (keys === 2 && name !== undefined && value !== undefined && name.startsWith('"')) return `${JSON.parse(name)} (${value})`;
  }
  return raw;
}
/** The chip of the value filter, "status.mode = fault", from the JSON text of the
    value (jsonMemberText of /api/message): an enum by its name (its number when it has none), a
    string as it is (cut after VALUE_LABEL characters), a number exact, true, false, []. Pure. */
const VALUE_LABEL = 40;
function valueFilterLabel(field, raw) {
  let text = String(raw);
  if (text.startsWith("{")) {
    const name = jsonMemberText(text, ["name"]), value = jsonMemberText(text, ["value"]);
    text = name !== undefined && name.startsWith('"') ? JSON.parse(name) : value !== undefined ? value : text;
  } else if (text.startsWith('"')) text = JSON.parse(text);
  if (text.length > VALUE_LABEL) text = `${text.slice(0, VALUE_LABEL)}…`;
  return `${field} = ${text}`;
}
/** Copy #N = value (a point of a chart): the message number, its time, the field and its value. Pure. */
function pointText(n, time, field, value) { return `#${n + 1}\t${time}\t${field} = ${value}`; }
/** Replay from #N…: the range the Replay input starts with (`n` from 0). Pure. */
function replayRange(n, count) { return `#${(n >= 0 ? n : 0) + 1}-#${count}`; }
/** The words of `sirr replay` for a range of the Replay input ("#5-#40"). Pure. */
function replayArgs(folder, range) {
  const [from, until] = String(range).split("-").map(x => x.trim().replace(/^#?/, "#"));
  return ["replay", folder, "--from", from, "--until", until];
}

/* D-38 points 9, 12, 15 ------------------------------------------------------ */

/** One set of signs for the anomalies everywhere (the rows of a session tab and of Together,
    Recordings, the status bar item, the Session view): ⚠ a message with warnings, ✗ a decoding
    error, ≠ an unmatched message (another message type); drops are "dropped", as their chip. */
const SIGNS = { warning: "⚠", error: "✗", unmatched: "≠", dropped: "dropped" };
/** The counts in these signs: "3 ⚠ 0 ✗", with "2 ≠" and "· 5 dropped" only when there are some. Pure. */
function anomalyText({ warnings = 0, errors = 0, unmatched = 0, dropped = 0 } = {}) {
  const n = x => (Number(x) || 0).toLocaleString("en-US");
  let text = `${n(warnings)} ${SIGNS.warning} ${n(errors)} ${SIGNS.error}`;
  if (Number(unmatched) > 0) text += ` ${n(unmatched)} ${SIGNS.unmatched}`;
  if (Number(dropped) > 0) text += ` · ${n(dropped)} ${SIGNS.dropped}`;
  return text;
}
/** The status bar item of the active session tab: "#1,201 · 09:12:14.250 · 3 ⚠ 0 ✗" (`time`: the
    selected message's time of day; `sel` -1: "no message"). Pure. */
function selectedText(state, time) {
  const s = state || {};
  const sel = s.sel >= 0 ? `#${(s.sel + 1).toLocaleString("en-US")}${time ? ` · ${time}` : ""}` : "no message";
  return `${sel} · ${anomalyText(s)}`;
}

/** The session an action is for, wherever it starts (D-38 point 15: one function): a row of
    Recordings (`arg.data.path`), the menu of a row in a tab (`arg.session`), else the active
    session tab (`active`: a title icon, the Command Palette, a key). Null: none. Pure. */
function sessionPathOf(arg, active) {
  if (arg && arg.data && typeof arg.data.path === "string" && arg.data.path) return arg.data.path;
  if (arg && typeof arg.session === "string" && arg.session) return arg.session;
  return active || null;
}

/** The saved run that started a run of /api/running ("lab" of lab.run), or null. Pure. */
function savedNameOf(run) { return run && run.saved && run.saved.file ? String(run.saved.file).replace(/\.run$/, "") : null; }

/** The rows of the Session view in SIRR Details (D-38 point 12: only what the tab bar does not
    show): started and ended in the one date form (the full time in the tooltip; no ended row
    while it records or when it did not end properly: the bar says so), the rules file (`open`:
    a click opens it), the parser, the command (`copy`: a click copies it). `info`: session.json. Pure. */
function sessionInfoRows(info, now = new Date()) {
  const i = info || {};
  const rows = [{ label: "started", value: sessionDate(i.start || "", now), tooltip: `started: ${i.start || ""}` }];
  if (i.end) rows.push({ label: "ended", value: sessionDate(i.end, now), tooltip: `ended: ${i.end}` });
  rows.push(i.rules_file ? { label: "rules file", value: String(i.rules_file), tooltip: `${i.rules_file}\nClick: open it`, open: true }
    : { label: "rules file", value: "(none)", tooltip: "rules file: none" });
  const parser = (i.parser_copy && i.parser_copy.file) || i.parser_class || "";
  if (parser) rows.push({ label: "parser", value: String(parser), tooltip: `parser: ${parser}` });
  if (i.command) rows.push({ label: "command", value: String(i.command), tooltip: `${i.command}\nClick: copy it`, copy: true });
  return rows;
}

/** D-38 point 8: the language of a rules file. The rules features (hover,
    completion, quick fixes, CodeLens, Problems, preview) follow it: a document in the language
    "sirr-rules", and still every *.rules.ini on disk when the user set it to another language. */
const RULES_LANGUAGE = "sirr-rules";
const RULES_SELECTOR = [{ language: RULES_LANGUAGE, scheme: "file" }, { scheme: "file", pattern: "**/*.rules.ini" }];

/** The document is a rules file: its language is SIRR Rules or its name ends in .rules.ini. Pure. */
function isRulesDocument(document) {
  return Boolean(document) && (document.languageId === RULES_LANGUAGE || /\.rules\.ini$/i.test(String(document.fileName || "")));
}

module.exports = { RULES_LANGUAGE, RULES_SELECTOR, isRulesDocument, momentText, SIGNS, anomalyText, selectedText, sessionPathOf, savedNameOf, sessionInfoRows, sectionHeader, ruleSection, jsonMemberText, prettyJson, fieldKeys, fieldValueText, valueFilterLabel, pointText, replayRange, replayArgs,
                   askOnClose, closeQuestion, stopAllQuestion, parseRunArgs, lineRunNames, startBodyOf, originText, listeningText, portsTree, portRow, rulesNote, andList, pendingList, pendingWith, pendingWithout,
                   pendingRemove, pendingLeft, pendingKeep, protocolPorts, addToPortItems, datagramsText, unmatchedOf, hiddenUnmatched, restartQuestion, liveTabsPlan, recentRuns, runWords, portOfRun, firstRunPerPort, nextPort,
                   samePathText, buildTarget, dateText, sessionStart, sessionDate, sessionTitle, durationText, sessionRow, sizeText,
                   trashSessionQuestion };

/* D-40: the Send tree as one list, as Monitor's portsTree. */

/** The words of a command line as SIRR writes it (sirr.run.runspec.command_line), as a POSIX
    shell splits it: 'single', "double" (with \ escapes) and \ outside quotes. With `windows`
    (the default on Windows) as PowerShell splits it: in 'single' quotes a doubled quote (' or a
    typographic one) is one quote, and \ is a plain character (a Windows path). A line of an
    older SIRR on Windows ('O'"'"'Brien') is read right by both. Pure. */
function shellWords(text, windows = ON_WINDOWS) {
  const s = String(text || ""), out = [];
  const quote = c => c === "'" || (windows && "\u2018\u2019\u201a\u201b".includes(c));
  let word = null;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (quote(c)) {
      let j = i + 1, part = "";
      for (; j < s.length; j++) {
        if (!quote(s[j])) { part += s[j]; continue; }
        if (windows && j + 1 < s.length && quote(s[j + 1])) { part += s[++j]; continue; }
        break;
      }
      word = (word || "") + part;
      i = j;
    } else if (c === '"') {
      let j = i + 1, part = "";
      while (j < s.length && s[j] !== '"') { if (!windows && s[j] === "\\" && j + 1 < s.length) j++; part += s[j]; j++; }
      word = (word || "") + part;
      i = j;
    } else if (!windows && c === "\\" && i + 1 < s.length) word = (word || "") + s[++i];
    else if (/\s/.test(c)) { if (word !== null) { out.push(word); word = null; } }
    else word = (word || "") + c;
  }
  if (word !== null) out.push(word);
  return out;
}

/** The words of `sirr send` in a send's command ("sirr send meter --port 6000" → meter --port 6000). Pure. */
function sendCommandWords(command) {
  const words = shellWords(command);
  const at = words.indexOf("send");
  return at >= 0 && at <= 3 ? words.slice(at + 1) : words;
}

/** The values of sirr send that a command can leave out (send_parser's defaults). */
const SEND_DEFAULTS = { "--host": "127.0.0.1", "--rate": "10", "--count": "0", "--invalid": "0", "--truncate": "0", "--max-count": "3" };

/** One text for the words of a send, whatever their order (a saved line and the command the
    control API builds from it): the protocol, the flags with their values, the sorted --set
    values and --wild/--keep; --save is left out (it does not change what is sent), and so is
    a flag with its default value ("--rate 10", "--rules" with the protocol's name:
    a line and the same send from a form are one send). Pure. */
function sendWordsKey(words) {
  const flags = {}, sets = [], bools = [];
  let protocol = "";
  for (let i = 0; i < (words || []).length; i++) {
    const word = String(words[i]);
    if (word === "--set") sets.push(String(words[++i] ?? ""));
    else if (word === "--wild" || word === "--keep") bools.push(word);
    else if (word === "--save") i++;
    else if (word.startsWith("--")) {
      const value = String(words[++i] ?? "");
      flags[word] = /^\s*\d+(\.\d+)?\s*$/.test(value) ? String(Number(value)) : value;
    } else if (!protocol) protocol = word;
  }
  for (const flag of Object.keys(flags)) {
    if (flags[flag] === SEND_DEFAULTS[flag] || (flag === "--rules" && flags[flag] === protocol)) delete flags[flag];
  }
  return JSON.stringify([protocol, Object.keys(flags).sort().map(k => [k, flags[k]]), sets.sort(), bools.sort()]);
}

/* D-43 point 3: Send is a tree of targets. A target is a host and a port; its
   protocols are the lines of one saved send file (the file is the target). */

/** The protocol, host and port of a send's words (a saved line): {protocol, host, port, rate};
    host 127.0.0.1 and rate 10 when the words leave them out; port null without --port. Pure. */
function sendLineParts(words) {
  const out = { protocol: "", host: SEND_DEFAULTS["--host"], port: null, rate: Number(SEND_DEFAULTS["--rate"]) };
  for (let i = 0; i < (words || []).length; i++) {
    const word = String(words[i]);
    if (word === "--wild" || word === "--keep") continue;
    if (word.startsWith("--")) {
      const value = String(words[++i] ?? "");
      if (word === "--host" && value.trim()) out.host = value.trim();
      else if (word === "--port" && /^\s*\d+\s*$/.test(value)) out.port = Number(value);
      else if (word === "--rate" && Number(value) > 0) out.rate = Number(value);
    } else if (!out.protocol) out.protocol = word;
  }
  return out;
}

/** A target as text: "203.0.113.7:5005". Pure. */
const targetText = t => `${t.host}:${t.port}`;
const sameTarget = (a, b) => Boolean(a && b) && a.host === b.host && Number(a.port) === Number(b.port);

/** The target of a saved send file: {host, port} when every line goes to one host and port,
    else null (no lines, or lines to several; such a file shows by its name). Pure. */
function fileTarget(file) {
  const lines = (file && file.lines) || [];
  if (!lines.length) return null;
  const first = sendLineParts(lines[0].args);
  if (first.port === null) return null;
  const target = { host: first.host, port: first.port };
  return lines.every(line => sameTarget(sendLineParts(line.args), target)) ? target : null;
}

/** The saved send file of a target (the first file whose lines all go to it), or null. Pure. */
function targetFileOf(savedSends, target) {
  const file = (savedSends || []).find(f => sameTarget(fileTarget(f), target));
  return file ? file.name : null;
}

/** The name of a new saved send file for a target: its host and port ("203-0-113-7-5005"), with
    -2, -3, ... when a saved run or send has that name. `names`: every saved name. Pure. */
function targetFileName(target, names) {
  const base = `${target.host}-${target.port}`.replace(/[^A-Za-z0-9_-]/g, "-").replace(/^[^A-Za-z0-9]+/, "") || `udp-${target.port}`;
  const taken = new Set(names || []);
  let name = base;
  for (let n = 2; taken.has(name); n++) name = `${base}-${n}`;
  return name;
}

/** A rate as the tree shows a line's setting: "10/s", "2.5/s". Pure. */
const setRateText = rate => `${Number(rate)}/s`;

/** The description of a target while some of its lines send: "sending" when all do, "1 of 3
    sending" when some do, with the sum of their rates when every one of them has its status
    ("sending · 20.0/s"). Pure. */
function targetSendingText(sends, total) {
  const n = sends.length;
  const what = n >= total ? "sending" : `${n} of ${total} sending`;
  return n && sends.every(send => hasProgress(send) && Number(send.sent) > 0)
    ? `${what} · ${rateText(sends.reduce((sum, send) => sum + (Number(send.rate) || 0), 0))}` : what;
}

/* D-40 point 2: what a send sent, in the words of the live tab (D-38 point 4):
   "3,412 sent", "10.0/s", "5 min 41 s", "1,588 left". `send` is a record of /api/sends: its
   progress (sent, rate, count, left, started, last; `saved` for `--saved`) comes from its
   status file; a send whose file is not read yet has only command and pid. */

const countText = n => (Number(n) || 0).toLocaleString("en-US");
const rateText = rate => `${(Number(rate) || 0).toFixed(1)}/s`;
const known = value => value !== null && value !== undefined;
/** Whether a record of /api/sends has its progress (its status file was read). */
const hasProgress = send => Boolean(send) && known(send.sent) && Number.isFinite(Number(send.sent));

/** The time since a start: "41 s", "5 min 41 s", from an hour as durationText ("1 h 02 min"). Pure. */
function elapsedText(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s >= 60 && s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
  return durationText(s);
}

/** Seconds from the time `from` (ISO) to `to` (ISO, or ms since 1970), or null. Pure. */
function secondsBetween(from, to) {
  const a = Date.parse(String(from || "")), b = typeof to === "number" ? to : Date.parse(String(to || ""));
  return Number.isFinite(a) && Number.isFinite(b) ? Math.max(0, (b - a) / 1000) : null;
}

/** The top line of a send form while it sends: "● 3,412 sent · 10.0/s · 5 min 41 s", with a
    count "… · 1,588 left"; before the first datagram (or before its status is known)
    "● sending · waiting for the first datagram". `now`: ms since 1970. Pure. */
function sendStatusText(send, now = Date.now()) {
  if (!hasProgress(send) || !(Number(send.sent) > 0)) return "● sending · waiting for the first datagram";
  const parts = [`● ${countText(send.sent)} sent`, rateText(send.rate)];
  const time = secondsBetween(send.started, now);
  if (time !== null) parts.push(elapsedText(time));
  if (known(send.left)) parts.push(`${countText(send.left)} left`);
  return parts.join(" · ");
}

/** The description of a tree row that sends (D-40 point 3): "10.0/s", with a count "10.0/s ·
    1,588 left"; "waiting for the first datagram" before it; "sending" while its status is not
    known yet. `left: false` leaves the count out. Pure. */
function sendingText(send, { left = true } = {}) {
  if (!hasProgress(send)) return "sending";
  if (!(Number(send.sent) > 0)) return "waiting for the first datagram";
  return left && known(send.left) ? `${rateText(send.rate)} · ${countText(send.left)} left` : rateText(send.rate);
}

/** The description of a saved send file that `sirr send --saved` sends (all its
    lines send at the same time): "3 lines · 30.0/s" (the sum of the lines' rates). Pure. */
function savedFileText(send, lines) {
  const saved = send && send.saved;
  const n = saved && Array.isArray(saved.lines) && saved.lines.length ? saved.lines.length : (lines || []).length;
  const what = sendingText(send, { left: false });
  return n ? `${n} line${n === 1 ? "" : "s"} · ${what}` : what;
}

/** The description of line `line` of a file that `sirr send --saved` sends: while it sends its
    own sendingText ("10.0/s · 1,588 left"), when it ended "1,000 sent", when it failed
    "failed: <error>"; "sending" while its status is not known. Pure. */
function savedLineSending(send, line) {
  const saved = send && send.saved;
  if (!saved || !Array.isArray(saved.lines)) return sendingText(send);
  const mine = saved.lines.find(l => l.line === line);
  if (!mine) return "sending";
  if (mine.state === "failed") return `failed${mine.error ? `: ${mine.error}` : ""}`;
  if (mine.state === "ended") return `${countText(mine.sent)} sent`;
  return sendingText({ sent: mine.sent, rate: mine.rate, left: mine.left });
}

/** How a send of a form ended, for the form's note: {text, bad}. `last`: its last record of
    /api/sends (null when none was seen); `log`: the end of its log ("" when not known). An
    error line of sirr send ("sirr: …") is the problem (bad); its totals ("Sent N datagrams")
    give the exact count; else the last record's. "Sent 5,000 in 8 min 20 s", "Sent 3,412 of
    5,000 in 5 min 41 s", "Nothing was sent". Pure. */
function sendEndText(last, log = "") {
  const lines = String(log || "").split(/\r?\n/);
  const problem = lines.filter(line => /^sirr: /.test(line)).pop();
  const totals = lines.map(line => /^Sent (\d+) datagrams/.exec(line)).filter(Boolean).pop();
  const sent = totals ? Number(totals[1]) : hasProgress(last) ? Number(last.sent) : 0;
  const time = last ? secondsBetween(last.started, last.last || last.updated) : null;
  const took = sent && time !== null ? ` in ${elapsedText(time)}` : "";
  if (problem) return { text: `The send ended${sent ? ` after ${countText(sent)} sent` : ""}: ${problem.replace(/^sirr: /, "")}`, bad: true };
  if (last && known(last.exit) && Number(last.exit) !== 0) {
    return { text: `The send ended with code ${last.exit} after ${countText(sent)} sent${took}`, bad: true };
  }
  if (!sent) return { text: "Nothing was sent", bad: false };
  const count = last && known(last.count) ? Number(last.count) : null;
  return { text: `Sent ${countText(sent)}${count && sent < count ? ` of ${countText(count)}` : ""}${took}`, bad: false };
}

/** A form of a saved line: its origin names that file and line. */
const formOfLine = (form, file, line) => Boolean(form && form.origin && typeof form.origin === "object")
  && form.origin.file === file && Number(form.origin.line) === Number(line);

/** Which running sends are whose: the one matching the Send tree's rows and the send forms
    share, so that a row and its form never disagree. `savedSends`: the files of kind "send" of
    /api/saved; `sends`: /api/sends; `forms`: the open send forms ({key, origin, sending: the
    send the form started itself, {pid, command} | null}). A form's own send is its own (no line
    takes it). A line of a saved file has: the own send of a form opened from it, each process
    with the same words (sendWordsKey, the first line with those words takes it: a ▷ of the
    row or of its target, a terminal), then `sirr send --saved FILE` (every line of the file).
    Returns {lines: Map "file\nline" → {own: [{pid, key?}], whole: [{pid}]}, whole: Map file →
    its --saved sends, attached: Set of the keys of the forms of a line, claimed: Set of the
    pids a form or a line has, forms: Map key → [pid] (a form of a line: all the sends of its
    line, its own first; any other form: its own send)}. Pure. */
function sendMatches(savedSends, sends, forms) {
  const procs = (sends || []).filter(send => send && send.kind !== "replay").map(send => ({ send, words: sendCommandWords(send.command) }));
  const open = forms || [];
  const claimed = new Set(open.filter(f => f.sending).map(f => f.sending.pid));
  const attached = new Set();
  const lines = new Map(), whole = new Map();
  for (const file of savedSends || []) {
    const mine = [];
    for (const line of file.lines || []) {
      const ofLine = open.filter(f => formOfLine(f, file.name, line.line));
      ofLine.forEach(f => attached.add(f.key));
      const key = sendWordsKey(line.args || []);
      const own = ofLine.filter(f => f.sending).map(f => ({ pid: f.sending.pid, key: f.key }));
      for (const p of procs) {
        if (claimed.has(p.send.pid) || p.words[0] === "--saved" || sendWordsKey(p.words) !== key) continue;
        own.push({ pid: p.send.pid });
        claimed.add(p.send.pid);
      }
      const entry = { own, whole: [] };
      lines.set(`${file.name}\n${line.line}`, entry);
      mine.push(entry);
    }
    const all = procs.filter(p => p.words[0] === "--saved" && p.words[1] === file.name && !claimed.has(p.send.pid));
    for (const p of all) {
      claimed.add(p.send.pid);
      for (const entry of mine) entry.whole.push({ pid: p.send.pid });
    }
    whole.set(file.name, all.map(p => p.send));
  }
  const byForm = new Map();
  for (const f of open) {
    const entry = attached.has(f.key) ? lines.get(`${f.origin.file}\n${f.origin.line}`) : null;
    const pids = entry ? [...entry.own, ...entry.whole].map(s => s.pid) : f.sending ? [f.sending.pid] : [];
    byForm.set(f.key, [...new Set(pids)]);
  }
  return { lines, whole, attached, claimed, forms: byForm };
}

/** What a send form shows of a record of /api/sends: for `sirr send --saved` the part of its
    line (`line`: the form's saved line; sent, rate, count, left of that line), else the record. Pure. */
function lineRecord(send, line) {
  const saved = send && send.saved;
  const mine = saved && Array.isArray(saved.lines) && line !== null && line !== undefined
    ? saved.lines.find(l => Number(l.line) === Number(line)) : null;
  return mine ? { ...send, sent: mine.sent, rate: mine.rate, count: mine.count, left: mine.left } : send;
}

/** The Send tree (D-40; D-43 point 3): a list of targets, as Monitor's ports.
    Each saved send file is one row: a target "→ 203.0.113.7:5005" when all its lines go to one host
    and port (its name in the description when it is not the target's own name, targetFileName),
    else its name (a file of an older version or of the terminal with lines to several targets).
    Under it each line, labelled with its protocol ("meter"; in a file of several targets "meter →
    203.0.113.7:5005") and its rate ("10/s"): "send-line", or "send-line-sending" when a send of
    the line runs: a send form opened from it (its origin) that sends, a process of /api/sends
    with the same words (sendWordsKey), or `sirr send --saved FILE`. A row is "send-target", or
    "send-target-sending" while any of its lines sends (■ stops them all). `pending`: the
    targets made with "+ Send to a port…" that have no protocol yet ({host, port}; a saved send
    file cannot be empty, D-21), "send-target-empty" with "drop protocols here". Then the sends
    that are not saved, one group "not saved": an open form (its target, "send-form" or
    "send-form-sending"; the form and its process are one row, matched by the pid) and a
    process no form or line has (its command, "sending"), then a replay this server runs (kind
    "replay" in /api/sends: replayLabel, "sending", ■ stops it). `click`: the command a click runs
    with the row's data; `data.stop`: what ■ stops ({pid, key}: key of the form); `data.idle`
    of a target: its lines that do not send ({line, args}), what its ▷ starts.
    `savedSends`: the files of kind "send" of /api/saved; `sends`: /api/sends; `forms`: the open
    send forms ({key, protocol, host, port, sending: {pid, command} | null, origin}).
    A ● row's description is sendingText of its send ("10.0/s · 1,588 left"); a file that `sirr
    send --saved` sends says "3 lines · 10.0/s", its lines savedLineSending. Which send is
    whose: sendMatches (the send forms use it too). Pure. */
function sendTree(savedSends, sends, forms, pending, now = new Date()) {
  // A replay (kind "replay") is no line of a target: it is a row of its own, as a send in a process.
  const isReplay = send => send && send.kind === "replay";
  const procs = (sends || []).filter(send => !isReplay(send)).map(send => ({ send, words: sendCommandWords(send.command) }));
  const open = forms || [];
  const match = sendMatches(savedSends, sends, open);
  const { claimed, attached } = match;
  const formStop = f => ({ pid: f.sending.pid, key: f.key });
  const byPid = new Map((sends || []).map(send => [send.pid, send]));
  const sendingRow = (row, description) => Object.assign(row, { description, context: "send-line-sending", icon: "sirr-sending" });
  const lineRow = (file, target) => line => {
    const args = line.args || [];
    const parts = sendLineParts(args);
    const mine = open.filter(f => formOfLine(f, file.name, line.line));
    const found = match.lines.get(`${file.name}\n${line.line}`) || { own: [], whole: [] };
    const stop = [...found.own];
    const form = (mine.find(f => f.sending) || mine[0] || { key: null }).key;
    const own = parts.port === null ? null : { host: parts.host, port: parts.port };
    const row = { label: target || !own ? parts.protocol || args.join(" ") : `${parts.protocol} → ${targetText(own)}`,
                  description: setRateText(parts.rate), tooltip: `${line.command || ""}\nClick: open it in a send form`,
                  context: "send-line", icon: "sirr-send-idle", click: "sirr.openSendLine",
                  data: { file: file.name, line: line.line, args, form, stop, target: own, inTarget: Boolean(target),
                          last: (file.lines || []).length === 1, lines: (file.lines || []).length }, children: [] };
    return stop.length ? sendingRow(row, sendingText(byPid.get(stop[0].pid))) : row;
  };
  const files = (savedSends || []).map(file => {
    const target = fileTarget(file);
    const lines = (file.lines || []).map(lineRow(file, target));
    const whole = (match.whole.get(file.name) || []).map(send => ({ send }));
    for (const p of whole) {
      for (const row of lines) {
        const own = row.data.stop.length;
        row.data.stop.push({ pid: p.send.pid });
        if (!own) sendingRow(row, savedLineSending(p.send, row.data.line));
      }
    }
    const stop = [], seen = new Set();
    for (const row of lines) for (const s of row.data.stop) if (!seen.has(s.pid)) { seen.add(s.pid); stop.push(s); }
    const busy = lines.filter(row => row.data.stop.length);
    const status = whole.length ? savedFileText(whole[0].send, file.lines)
      : busy.length ? targetSendingText(busy.map(row => byPid.get(row.data.stop[0].pid) || {}), lines.length) : "";
    const idle = lines.filter(row => !row.data.stop.length).map(row => ({ line: row.data.line, args: row.data.args }));
    return { file, target, lines, stop, status, idle };
  });
  const fileRow = f => {
    const named = !f.target || f.file.name !== targetFileName(f.target, []);
    const description = [f.target && named ? f.file.name : "", f.file.problem || "", f.status].filter(Boolean).join(" · ")
      || (f.target ? "" : `${f.lines.length} line${f.lines.length === 1 ? "" : "s"}`);
    return { label: f.target ? `→ ${targetText(f.target)}` : f.file.name, description,
             tooltip: `saved/${f.file.name}.send: sirr send --saved ${f.file.name}\nDrop protocols here to add them`,
             context: f.stop.length ? "send-target-sending" : "send-target", icon: "sirr-saved-send", click: null,
             data: { name: f.file.name, kind: "send", target: f.target, stop: f.stop, idle: f.idle, count: f.lines.length },
             children: f.lines };
  };
  const empty = (pending || []).filter((t, i, all) => !files.some(f => sameTarget(f.target, t)) && all.findIndex(o => sameTarget(o, t)) === i)
    .map(t => ({ label: `→ ${targetText(t)}`, description: "drop protocols here",
                 tooltip: "A target with no protocol: drop protocols from the Protocols view here. It is saved with its first protocol.",
                 context: "send-target-empty", icon: "sirr-send-idle", click: null,
                 data: { name: null, kind: "send", target: { host: t.host, port: Number(t.port) }, stop: [], idle: [], count: 0, pending: true },
                 children: [] }));
  const formTarget = f => `${f.protocol} → ${f.host && f.host !== "127.0.0.1" ? `${f.host}:` : ""}${String(f.port || "").trim() || "PORT"}`;
  const formRows = open.filter(f => !attached.has(f.key)).map(f => ({
    label: formTarget(f), description: f.sending ? sendingText(byPid.get(f.sending.pid)) : "",
    tooltip: `${f.sending ? `${f.sending.command || ""}\nprocess ${f.sending.pid}\n` : ""}An open send form that is not saved: Save keeps it under its target\nClick: show the form`,
    context: f.sending ? "send-form-sending" : "send-form", icon: f.sending ? "sirr-sending" : "sirr-send-idle", click: "sirr.openSendForm",
    data: { key: f.key, stop: f.sending ? [formStop(f)] : [] }, children: [] }));
  const procRows = procs.filter(p => !claimed.has(p.send.pid)).map(p => ({
    label: p.send.command, description: sendingText(p.send), tooltip: `${p.send.command}\nprocess ${p.send.pid}`,
    context: "sending", icon: "sirr-sending", click: null, data: { ...p.send, stop: [{ pid: p.send.pid }] }, children: [] }));
  const replayRows = (sends || []).filter(isReplay).map(send => ({
    label: replayLabel(send, now), description: sendingText(send), tooltip: `${send.command || ""}\nprocess ${send.pid}`,
    context: "sending", icon: "sirr-sending", click: null, data: { ...send, stop: [{ pid: send.pid }] }, children: [] }));
  const notSaved = [...formRows, ...procRows, ...replayRows];
  const group = notSaved.length ? [{ label: "not saved", description: "", tooltip: "Sends that no saved send has: an open send form (Save keeps it), a send in a process or a replay",
                                     context: "group", icon: "sirr-not-saved", click: null, data: null, children: notSaved }] : [];
  return [...files.map(fileRow), ...empty, ...group];
}

Object.assign(module.exports, { shellWords, sendCommandWords, sendWordsKey, sendingText, sendTree, elapsedText, secondsBetween,
                                sendStatusText, savedFileText, savedLineSending, sendEndText, sendMatches, lineRecord,
                                SEND_DEFAULTS, sendLineParts, targetText, sameTarget, fileTarget, targetFileOf, targetFileName,
                                setRateText, targetSendingText });

/* D-41 point 4: the terminal's s and r in a live tab (sirr session save|reset). */

/** The question of Reset… (r): "Discard this session of demo@5001 (1,779 messages)?", what
    goes with it (the whole port: every run on it and its unmatched session end together),
    the command, and the button. Pure. */
function resetQuestion(run, count, onPort) {
  const messages = Number.isFinite(count) ? ` (${count.toLocaleString("en-US")} ${count === 1 ? "message" : "messages"})` : "";
  const port = portOfRun(run), others = (onPort || []).filter(name => name !== run);
  const together = others.length ? `The sessions of udp/${port} end together: ${[run, ...others].join(", ")}, and its unmatched session. ` : "";
  return { message: `Discard this session of ${run}${messages}?`,
           detail: `${together}It goes to the trash (the data folder's .trash) and the next session starts. Reception goes on.\n\nruns: sirr session reset --port ${port} --yes`,
           button: "Move to trash" };
}

/** The open views to move after a save or a reset: [ended session, next session] of each run of
    the answer (/api/session-save, /api/session-reset) that ended. Pure. */
function sessionMoves(answer) {
  return ((answer && answer.runs) || []).filter(row => row && row.ended && row.next && row.ended !== row.next)
    .map(row => [String(row.ended), String(row.next)]);
}

/** One line for the status bar after a new session (s) or a reset: "Kept demo@5001 (1,779 messages); the
    next session started". Pure. */
function sessionSwitchText(answer, action) {
  const all = ((answer && answer.runs) || []).filter(Boolean);
  const problems = all.filter(row => row.problem).map(row => row.problem);
  if (problems.length) return problems.join("; ");
  const kept = all.filter(row => row.ended && !row.removed);
  const count = kept.reduce((sum, row) => sum + (Number(row.messages) || 0), 0);
  const names = kept.map(row => String(row.ended).split("/")[0]).join(", ");
  const messages = `${count.toLocaleString("en-US")} ${count === 1 ? "message" : "messages"}`;
  if (!kept.length) return "The session had no messages; it was removed. The next session started";
  return action === "reset" ? `Discarded ${names} (${messages}): moved to the trash. The next session started`
    : `Kept ${names} (${messages}). The next session started`;
}

/** The rows of the Rule hits view in SIRR Details: for the active session tab (`state`: its last
    "hits" message: hits most first, info {rules, more, other}, rule: the rule that filters the
    tab, noRules) every rule with its count, in the texts and order of the list the tab had; the
    rule that filters is marked (its icon and "only these in the tab"); a rule's label starts with
    its count (the view is narrow); the rules not listed in
    one row at the end. No rule broken: one row as the tab says it; no session tab: one row that
    says so. `hit`: the rule a click filters by (null: no click). Pure. */
function ruleHitsRows(state) {
  if (!state) {
    return [{ label: "No session tab is active", description: "", tooltip: "Open a session (Recordings, or a port that listens in Monitor): its rule hits show here.",
              icon: null, hit: null, context: "" }];
  }
  const hits = state.hits || [], info = state.info || {};
  const rules = Number.isFinite(info.rules) ? info.rules : hits.length;
  if (!hits.length && !(rules > 0)) {
    return [{ label: state.noRules ? "No rules were active." : "No rule was broken.", description: "", tooltip: "", icon: null, hit: null, context: "" }];
  }
  const rows = hits.map(h => {
    const on = state.rule === h.id, count = (Number(h.count) || 0).toLocaleString("en-US");
    // the count first: the view is narrow, and the end of a long label is cut off
    return { label: `${count} · ${h.field} · ${h.message}`, description: on ? "only these in the tab" : "",
             tooltip: `${h.id}: ${count} hits\nClick: ${on ? "all messages again" : "only these messages"} in the session tab`,
             icon: on ? "eye" : "warning", hit: h.id, field: h.field, message: h.message, on, context: "rule-hit" };
  });
  const unlisted = rules - hits.length, more = (Number(info.more) || 0) + (Number(info.other) || 0);
  if (unlisted > 0 || info.other) {
    const text = `${unlisted > 0 ? `${unlisted.toLocaleString("en-US")} more rules` : "More rules"} with ${more.toLocaleString("en-US")} hits are not listed` +
      `${info.other ? ` (over 10,000 rules: ${Number(info.other).toLocaleString("en-US")} hits counted by field only)` : ""}. The Anomalies filter shows their messages.`;
    rows.push({ label: text, description: "", tooltip: text, icon: null, hit: null, context: "" });
  }
  return rows;
}

/** The information message when a stop stopped nothing (/api/stop answered `asked: []`, "nothing
    to stop"), or null when it asked a run to stop. `body`: what was asked ({saved}, {port} or
    {all}). Pure. */
function stopNothingText(answer, body) {
  if (!answer || !Array.isArray(answer.asked) || answer.asked.length) return null;
  const b = body || {};
  if (b.saved) return `SIRR: no port of the saved run ${b.saved} listens now: nothing was stopped.`;
  if (b.port !== undefined && b.port !== null) return `SIRR: udp/${b.port} does not listen now: nothing was stopped.`;
  return "SIRR: nothing listens on this computer: nothing was stopped.";
}

/** The message after Add a protocol worked: "SIRR: telemetry is ready." (its button: Listen on a port…). Pure. */
function addedText(name) { return `SIRR: ${name} is ready.`; }

/** A replay in Send, in plain words: "replay demo@5005 · Dec 1 06:56 · #1–#1139 → udp/5005"
    (to another host "→ 203.0.113.7:5005"). `send`: a record of /api/sends with kind "replay"
    (session: <run>/<session>, first and until from 1, host, port). Pure. */
function replayLabel(send, now = new Date()) {
  const s = send || {};
  const path = String(s.session || "").split(/[\\/]/).filter(Boolean).slice(-2).join("/");
  const what = path ? sessionTitle(path, { now }) : "a session";
  const known = value => value !== undefined && value !== null && value !== "";
  const range = known(s.first) && known(s.until) ? ` · #${s.first}–#${s.until}` : "";
  const local = !s.host || ["127.0.0.1", "localhost", "::1"].includes(String(s.host));
  const to = known(s.port) ? ` → ${local ? `udp/${s.port}` : `${s.host}:${s.port}`}` : "";
  return `replay ${what}${range}${to}`;
}

Object.assign(module.exports, { resetQuestion, sessionMoves, sessionSwitchText, stopNothingText, addedText, replayLabel, ruleHitsRows });

/* D-41 point 4, D-45 point 1: the events of Go to (g), from
   /api/events: the changes of enum and boolean fields, every message with warnings, the gaps in
   reception and the drops, in message order as the messages of the list. The list can be very
   long: it comes in windows, and grows at both ends while the user goes up or down in it. Pure. */

/** A value of an event field: an enum by its name (its number when it has none), a boolean as true or false. */
function eventValueText(value) {
  if (value && typeof value === "object" && "value" in value) return value.name !== null && value.name !== undefined ? String(value.name) : String(value.value);
  return typeof value === "string" ? value : JSON.stringify(value);
}
/** Seconds as Go to says a gap: "6.2 s", "3 min 4 s", "2 h 5 min". */
function gapText(seconds) {
  const s = Number(seconds) || 0;
  if (s < 60) return `${s.toFixed(1)} s`;
  const whole = Math.floor(s);
  if (whole < 3600) return `${Math.floor(whole / 60)} min ${whole % 60} s`;
  return `${Math.floor(whole / 3600)} h ${Math.floor((whole % 3600) / 60)} min`;
}
/** What an event says: "status.mode idle → fault", "⚠ samples[2].value: 12: above maximum 10"
    (with " +2" when the message has 2 more warnings), "no datagram for 14.8 s", "12 datagrams dropped". */
function eventText(event) {
  const e = event || {};
  if (e.kind === "change") return `${e.field} ${eventValueText(e.from)} → ${eventValueText(e.to)}`;
  if (e.kind === "warning") return `⚠ ${e.field}: ${e.message}${e.more > 0 ? ` +${e.more}` : ""}`;
  if (e.kind === "gap") return `no datagram for ${gapText(e.seconds)}`;
  if (e.kind === "drop") {
    const count = Number(e.count) || 1, records = e.what === "records";
    return `${count.toLocaleString("en-US")} ${records ? "record" : "datagram"}${count === 1 ? "" : "s"} dropped${records ? " (not recorded)" : ""}`;
  }
  return String(e.kind || "event");
}

/** Events asked in one request of Go to, on each side. */
const GO_TO_PAGE = 100;
/** The query of /api/events for Go to: `side` "around" (the first window, around message `at`;
    none: the end), "earlier" or "later" (the next window of `list`). `first`: the first data file
    of the list's numbers, so that the server says when the oldest were removed. */
function eventsQuery(path, side, list, at) {
  const query = { path };
  if (side === "earlier") Object.assign(query, { at: list.from, before: GO_TO_PAGE, after: 0 });
  else if (side === "later") Object.assign(query, { at: list.to, before: 0, after: GO_TO_PAGE });
  else {
    Object.assign(query, { before: GO_TO_PAGE, after: GO_TO_PAGE });
    if (Number.isFinite(at) && at >= 0) query.at = at;
  }
  if (side !== "around" && list && list.first !== null && list.first !== undefined) query.first = list.first;
  return query;
}
/** Go to's list from the first answer of /api/events: its event items ("#1,204 · 11:12:05.185 ·
    status.mode idle → fault", `time(ts)` the time of day, each with its message `n`), the messages
    they cover (`from`, `to`), whether there are more before and after, and its two rows "Show
    earlier events…" and "Show later events…" (made once: VS Code keeps an active item by its object). */
function eventList(answer, time) {
  const a = answer || {};
  return { items: (a.events || []).map(e => eventItem(e, time)), from: a.from || 0, to: a.to || 0,
           earlier: Boolean(a.earlier), later: Boolean(a.later), live: Boolean(a.live), first: a.first ?? null,
           earlierRow: { label: "Show earlier events…", more: "earlier", n: -1, alwaysShow: true },
           laterRow: { label: "Show later events…", more: "later", n: -1, alwaysShow: true } };
}
function eventItem(e, time) { return { label: `#${(e.n + 1).toLocaleString("en-US")} · ${time(e.ts)} · ${eventText(e)}`, n: e.n }; }
/** The list with the next window of /api/events on `side` ("earlier" or "later"): new items
    before or after the others, which stay the same objects. */
function joinEvents(list, answer, side, time) {
  const a = answer || {}, made = (a.events || []).map(e => eventItem(e, time));
  const next = { ...list, live: Boolean(a.live), first: a.first ?? list.first };
  if (side === "earlier") Object.assign(next, { items: [...made.filter(i => i.n < list.from), ...list.items], from: a.from, earlier: Boolean(a.earlier) });
  else Object.assign(next, { items: [...list.items, ...made.filter(i => i.n >= list.to)], to: a.to, later: Boolean(a.later) });
  return next;
}
/** The rows of Go to's empty input: "Show earlier events…" first while there are earlier events,
    the events, "Show later events…" last while there are later ones (a live session: always, as
    it grows); `active` the index of the last event at or before message `sel` (the first event
    when none is; -1 without events). Without events and without more: one row that says so. */
function goToRows(list, sel) {
  if (!list) return { rows: [], active: -1 };
  const rows = [...(list.earlier ? [list.earlierRow] : []), ...list.items, ...(list.later || list.live ? [list.laterRow] : [])];
  if (!rows.length) return { rows: [{ label: "No events in this session", description: "no change of an enum or boolean field, no warning, gap or drop", n: -1, alwaysShow: true }], active: -1 };
  const base = list.earlier ? 1 : 0;
  let active = list.items.length ? base : -1;
  for (let i = 0; i < list.items.length; i++) if (list.items[i].n <= sel) active = base + i;
  return { rows, active };
}
/** Where Go to loads the next window when `item` is active: "earlier" when it is one of the first
    `margin` events (or the first row) and there are earlier events, "later" when it is one of the
    last `margin` (or the last row) and there are later ones; the nearer end when both; else null.
    A live session at its end loads only when "Show later events…" is chosen. */
function goToMore(list, item, margin = 15) {
  if (!list || !item) return null;
  const index = item === list.earlierRow ? -1 : item === list.laterRow ? list.items.length : list.items.indexOf(item);
  if (index < -1 || (index === -1 && item !== list.earlierRow)) return null;
  const up = list.earlier && index < margin, down = list.later && index >= list.items.length - margin;
  if (up && down) return index < list.items.length - 1 - index ? "earlier" : "later";
  return up ? "earlier" : down ? "later" : null;
}

Object.assign(module.exports, { eventValueText, gapText, eventText, GO_TO_PAGE, eventsQuery, eventList, joinEvents, goToRows, goToMore });

/* Several rows of a tree removed at once (Shift and Ctrl+click, Delete). Each kind
   of row keeps its own remove action (its command and its single question, D-38); several rows
   get one question that names them, grouped. */

/** The kinds of rows with a remove action, in the order they are done: what a target sends
    stops first in its own action; the lines of one file go from the last to the first (the
    numbers of the lines after a removed one change). `trash`: "Move to trash", else "Remove". */
const REMOVE_KINDS = {
  protocol: { command: "sirr.deleteProtocol", contexts: ["protocol"], trash: true, one: "protocol", many: "protocols" },
  session: { command: "sirr.deleteSession", contexts: ["session", "session-live"], trash: true, one: "session", many: "sessions" },
  fromTarget: { command: "sirr.removeFromTarget", contexts: ["send-line", "send-line-sending"],
                one: "protocol from its target", many: "protocols from their targets" },
  target: { command: "sirr.removeTarget", contexts: ["send-target", "send-target-sending", "send-target-empty"], one: "target", many: "targets" },
  fromPort: { command: "sirr.removeFromPort", contexts: ["port-protocol-live", "port-protocol-pending"],
              one: "protocol from its port", many: "protocols from their ports" },
  port: { command: "sirr.removePort", contexts: ["port-pending"], one: "port", many: "ports" },
  line: { command: "sirr.removeLine", contexts: ["run-line", "run-line-live"], one: "line", many: "lines" },
  saved: { command: "sirr.removeSaved", contexts: ["saved-run", "saved-run-live"], one: "saved run", many: "saved runs" },
};

/** The kind of a row's context value (REMOVE_KINDS), or null: no remove action. Pure. */
function removeKindOf(context) {
  return Object.keys(REMOVE_KINDS).find(kind => REMOVE_KINDS[kind].contexts.includes(String(context || ""))) || null;
}

/** A row's label as text (a TreeItem label is a string or {label}). Pure. */
const labelOf = row => String(typeof row.label === "string" ? row.label : row.label && row.label.label || "a row");

/** The name of a row to remove, as the questions name it. Pure. */
function removeName(kind, data, now = new Date()) {
  if (kind === "protocol" || kind === "saved") return String(data.name);
  if (kind === "session") return sessionTitle(data.path, { start: data.start, now });
  if (kind === "port") return `udp/${data.port}`;
  if (kind === "fromPort") return `${data.protocol} from udp/${data.port}`;
  if (kind === "line") return `${data.file}: ${(data.args || []).join(" ")}`;
  if (kind === "target") return data.target ? `→ ${targetText(data.target)}` : String(data.name);
  const protocol = sendLineParts(data.args || []).protocol;  // fromTarget
  return `${protocol} from ${data.inTarget && data.target ? `→ ${targetText(data.target)}` : `“${data.file}”`}`;
}

/** Why a row of a kind is not removed, or "": the single action refuses it too. Pure. */
const removeRefusal = (kind, data) => kind === "session" && data.running ? "records now" : "";

const removeKey = (kind, d) => kind === "session" ? d.path : kind === "line" || kind === "fromTarget" ? `${d.file}#${d.line}`
  : kind === "fromPort" ? `${d.port}/${d.protocol}` : kind === "port" ? String(d.port)
  : kind === "target" ? d.name || targetText(d.target || {}) : String(d.name);

/** The plan of a remove of several rows (`rows`: {contextValue, label, data}, as VS Code gives
    the selection; `kinds`: only these kinds, the rest are skipped: a menu item removes only its
    own kind of row). `items`: {kind, name, data, row} in the order of REMOVE_KINDS, each row
    once (a line with two ports is two rows); a line of a saved run or a protocol of a target
    whose file goes too is left out (its file takes it), as a protocol of a port that does not
    listen when its port goes; the lines of a file from the last to the first, a protocol of a
    target with `last` set when it is the last of its target then. `skipped`: {name, reason}
    of the rows not removed. Pure. */
function removalPlan(rows, { kinds = null, now = new Date() } = {}) {
  const found = [], skipped = [], seen = new Set();
  for (const row of rows || []) {
    const kind = removeKindOf(row && row.contextValue);
    if (!kind || !row.data) { skipped.push({ name: labelOf(row || {}), reason: "no remove action" }); continue; }
    if (kinds && !kinds.includes(kind)) { skipped.push({ name: removeName(kind, row.data, now), reason: "another kind of row" }); continue; }
    const refused = removeRefusal(kind, row.data);
    if (refused) { skipped.push({ name: removeName(kind, row.data, now), reason: refused }); continue; }
    const key = `${kind}:${removeKey(kind, row.data)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    found.push({ kind, name: removeName(kind, row.data, now), data: row.data, row });
  }
  const files = new Set(found.filter(i => i.kind === "saved" || (i.kind === "target" && i.data.name)).map(i => i.data.name));
  const ports = new Set(found.filter(i => i.kind === "port").map(i => Number(i.data.port)));
  const kept = found.filter(i => !((i.kind === "line" || i.kind === "fromTarget") && files.has(i.data.file))
                               && !(i.kind === "fromPort" && i.data.pending && ports.has(Number(i.data.port))));
  const order = Object.keys(REMOVE_KINDS);
  const lineOf = i => i.kind === "line" || i.kind === "fromTarget";
  kept.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind)
    || (lineOf(a) && lineOf(b) ? String(a.data.file).localeCompare(String(b.data.file)) || Number(b.data.line) - Number(a.data.line) : 0));
  const done = new Map();
  const items = kept.map(i => {
    if (i.kind !== "fromTarget") return i;
    const before = done.get(i.data.file) || 0;
    done.set(i.data.file, before + 1);
    const total = i.data.lines !== undefined ? Number(i.data.lines) : i.data.last ? 1 : Infinity;
    return { ...i, data: { ...i.data, last: total - before === 1 } };
  });
  return { items, skipped };
}

/** "meter, status and 3 more" style lists of names for a question: up to `limit`, one a line. Pure. */
function namesText(names, limit = 10) {
  const list = (names || []).map(String);
  return list.slice(0, limit).join("\n") + (list.length > limit ? `\n+${list.length - limit} more` : "");
}

/** The skipped rows of a plan, by reason: "not saved, Open a port… (no remove action)". Pure. */
function skippedText(skipped, limit = 10) {
  const reasons = [];
  for (const s of skipped || []) if (!reasons.includes(s.reason)) reasons.push(s.reason);
  let left = limit;
  const parts = reasons.map(reason => {
    const names = skipped.filter(s => s.reason === reason).map(s => s.name);
    const shown = names.slice(0, Math.max(0, left));
    left -= shown.length;
    const more = names.length - shown.length;
    return `${[...shown, ...(more ? [`${more} more`] : [])].join(", ")} (${reason})`;
  });
  return parts.join("; ");
}

/** The one question of a remove of several rows (D-38: removing asks): "Remove 2 lines and 1
    port?" or "Move 3 sessions to the trash?", the names in the detail (up to 10, "+N more"),
    what happens with them (a send stops first, a port that listens restarts), the skipped rows,
    and the one button of the single question. `openTabs`: the open tabs of the sessions. Pure. */
function removalQuestion(plan, { openTabs = 0 } = {}) {
  const items = plan.items || [];
  const parts = Object.keys(REMOVE_KINDS).map(kind => {
    const n = items.filter(i => i.kind === kind).length;
    return n ? `${n} ${n === 1 ? REMOVE_KINDS[kind].one : REMOVE_KINDS[kind].many}` : "";
  }).filter(Boolean);
  const trash = items.length > 0 && items.every(i => REMOVE_KINDS[i.kind].trash);
  const notes = [];
  if (items.some(i => i.kind === "protocol")) notes.push("Each protocol folder goes to the data folder's .trash; recordings stay.");
  if (items.some(i => (i.data.stop || []).length)) notes.push("What sends stops first.");
  const restarts = new Map();
  for (const i of items) {
    if (i.kind !== "fromPort" || i.data.pending) continue;
    restarts.set(Number(i.data.port), [...(restarts.get(Number(i.data.port)) || []), i.data.protocol]);
  }
  for (const [port, names] of restarts) {
    notes.push(`udp/${port} restarts without ${andList(names)}: its sessions split, and datagrams in the short gap are not recorded.`);
  }
  if (openTabs) notes.push(openTabs === 1 ? "1 open tab closes." : `${openTabs} open tabs close.`);
  const skipped = (plan.skipped || []).length ? `Skipped: ${skippedText(plan.skipped)}.` : "";
  return { message: trash ? `Move ${andList(parts)} to the trash?` : `Remove ${andList(parts)}?`,
           detail: [namesText(items.map(i => i.name)), notes.join(" "), skipped].filter(Boolean).join("\n\n"),
           button: trash ? "Move to trash" : "Remove" };
}

/** The message when nothing of a selection can be removed. Pure. */
const nothingToRemove = plan => `SIRR: nothing to remove: ${skippedText(plan.skipped)}.`;

/** The message at the end when some removes were refused (`failures`: "name: reason"; `failed`
    of `total` rows were not removed). Pure. */
function refusedText(failures, failed, total) {
  return `SIRR: ${failed} of ${total} not removed: ${failures.join("; ")}`;
}

Object.assign(module.exports, { REMOVE_KINDS, removeKindOf, removeName, removalPlan, namesText, skippedText, removalQuestion,
                                nothingToRemove, refusedText });

/* A start (/api/start) can take long the first time several protocols share a
   port (the check before start, D-08), so after a moment it shows a progress notification. */

/** The title of that progress: "SIRR: starting udp/5005…" (the ports of `body`, the body of
    /api/start), "SIRR: starting lab…" for a saved run. Pure. */
function startingTitle(body) {
  const b = body || {};
  const ports = Array.isArray(b.ports) ? b.ports : b.port !== undefined && b.port !== null ? [b.port] : [];
  const what = ports.length ? ports.map(port => `udp/${port}`).join(", ") : b.saved ? String(b.saved) : "sirr run";
  return `SIRR: starting ${what}…`;
}

/** `work` (a promise), with a progress notification `title` from `delayMs` on, when it has not
    ended by then; the progress ends with it. `window`: vscode.window; `location`:
    vscode.ProgressLocation.Notification; `timers`: setTimeout and clearTimeout (tests give
    their own). Answers `work`. */
function progressAfter(window, location, title, work, delayMs = 1000, timers = { setTimeout, clearTimeout }) {
  const ended = work.then(() => {}, () => {});
  const timer = timers.setTimeout(() => { window.withProgress({ location, title }, () => ended); }, delayMs);
  ended.then(() => timers.clearTimeout(timer));
  return work;
}

Object.assign(module.exports, { startingTitle, progressAfter });
