/* ---------------------------------------------------------------- monitor ---
   Monitor and Send (D-25, D-30): what listens, the saved runs and sends, recent runs, a
   form to listen on a port and a form to send. Every button runs one command of the
   program through its control API and shows the command line the program answered.
   A UI has no model of its own: the lists come from /api/running, /api/saved,
   /api/protocols and /api/list every MONITOR_MS while the screen is shown. */

const MONITOR_MS = 2000;
const monitor = { timer: null, running: [], saved: [], protocols: [], recent: [], sends: [], busy: false, lastCommand: "" };

/* The program's control API: a JSON body, the token in the address; the answer is JSON,
   an error the text the command would print. */
function post(name, body) { return api(name, {}, false, body); }

/* A question inside the page, in place of the browser's own dialogs (prompt, confirm): a VS
   Code webview (which frames this page) allows none, so they return at once and do nothing. ``value``
   null asks yes or no; a text otherwise, with that text to start from. Resolves to the text,
   true, or null (Esc, Cancel). Keys typed in it never reach the viewer's shortcuts. */
function ask(question, value = null) {
  return new Promise(resolve => {
    const input = value === null ? null : el("input", { value, spellcheck: "false", autocomplete: "off", "aria-label": question, style: "width: 100%; margin: 10px 0 4px" });
    const finish = answer => { box.remove(); resolve(answer); };
    const ok = el("button", { onclick: () => finish(input ? (input.value.trim() || null) : true) }, input ? "OK" : "Yes");
    const cancel = el("button", { onclick: () => finish(null) }, "Cancel");
    const box = el("div", { class: "overlay", role: "dialog", "aria-modal": "true", "aria-label": question },
      el("div", { class: "panel", style: "padding: 16px 22px" }, el("div", {}, question), input,
        el("div", { style: "display: flex; gap: 8px; justify-content: flex-end; margin-top: 10px" }, cancel, ok)));
    box.addEventListener("keydown", event => {
      event.stopPropagation();
      if (event.key === "Escape") { event.preventDefault(); finish(null); }
      else if (event.key === "Enter" && event.target === input) { event.preventDefault(); ok.click(); }
    });
    box.addEventListener("click", event => { if (event.target === box) finish(null); });
    document.body.append(box);
    (input || ok).focus();
    if (input) input.select();
  });
}

/* Pure helpers (tested in tests/test_viewer.py; the harness loads up to "monitor screen"). */
function runWords(command, windows = VIEWER_ON_WINDOWS) {  // "sirr run meter --port 5005" -> [meter, --port, 5005]
  const words = commandWords(command, windows);
  return words[0] === "sirr" && words[1] === "run" ? words.slice(2) : words;
}
/* The words of a command line as SIRR writes it (sirr.run.runspec.command_line), so that a quoted
   path stays one word: as a POSIX shell reads it ('single', "double" with \ escapes, \ outside
   quotes), or with `windows` as PowerShell reads it (in 'single' quotes a doubled quote, ' or a
   typographic one, is one quote; \ is a plain character). The viewer runs on the computer of the
   server, so its browser says which. The same as shellWords of the VS Code extension. */
var VIEWER_ON_WINDOWS = typeof navigator !== "undefined" && /Windows/.test(navigator.userAgent || "");
function commandWords(text, windows = VIEWER_ON_WINDOWS) {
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
function parseRunArgs(args) {  // protocols, ports, rules of a line's words
  const out = { protocols: [], ports: [], rules: null };
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--port") out.ports = String(args[++i] || "").split(",").map(Number).filter(Boolean);
    else if (args[i] === "--rules") out.rules = args[++i] || null;
    else if (args[i].startsWith("--")) i++;
    else out.protocols.push(args[i]);
  }
  return out;
}
function lineRunNames(args) {  // the run names a saved line starts: meter@5005, or port-5005-unmatched
  const { protocols, ports } = parseRunArgs(args);
  if (!protocols.length) return ports.map(port => `port-${port}-unmatched`);
  return protocols.flatMap(p => ports.map(port => `${p}@${port}`));
}
function savedRunsHeading(savedRuns) {  // D-25 rule 5: with one saved run, only its ports
  return savedRuns.length === 1 ? "Ports" : "Saved runs";
}
function originText(run) { return run.saved ? `${String(run.saved.file).replace(/\.run$/, "")}, line ${run.saved.line}` : "ad hoc"; }
function recentRuns(configs, running, limit = 5) {  // the last runs of the recordings that do not listen
  const live = new Set(running.map(r => r.name)), ports = new Set(running.map(r => r.port));
  const companion = name => { const m = /^port-(\d+)-unmatched$/.exec(name); return m && ports.has(Number(m[1])); };
  return configs.filter(c => !live.has(c.name) && !companion(c.name))
    .sort((a, b) => (a.latest < b.latest ? 1 : a.latest > b.latest ? -1 : 0)).slice(0, limit);
}
function startBodyOf(name) {  // a run name back to a start request
  const bare = /^port-(\d+)-unmatched$/.exec(name);
  if (bare) return { port: Number(bare[1]) };
  const at = name.lastIndexOf("@");
  return { protocols: [name.slice(0, at)], port: Number(name.slice(at + 1)) };
}

/* ------------------------------------------------------------ monitor screen */

async function openMonitor() {
  show("monitor");
  state.path = "";
  $("crumbs").textContent = "";
  $("crumbs").append(el("a", { onclick: () => navigate("") }, state.root), " / ", el("a", {}, "monitor"));
  await refreshMonitor();
  if (!monitor.timer) monitor.timer = setInterval(() => { if (!$("monitor").hidden) refreshMonitor(); else stopMonitor(); }, MONITOR_MS);
}
function stopMonitor() { if (monitor.timer) clearInterval(monitor.timer); monitor.timer = null; }

async function refreshMonitor() {
  if (monitor.busy) return;
  monitor.busy = true;
  try {
    const [running, saved, protocols, listing, sends] = await Promise.all([
      api("running"), api("saved"), api("protocols"), api("list", { path: "" }), api("sends")]);
    monitor.running = running.runs || [];
    monitor.sends = sends.sends || [];  // the sends the program spawned and still alive
    monitor.saved = saved.saved || [];
    monitor.protocols = protocols.protocols || [];
    monitor.recent = recentRuns(listing.configs || [], monitor.running);
    monitor.latest = Object.fromEntries((listing.configs || []).map(c => [c.name, c.latest]));
    renderMonitor();
  } catch (error) {
    sayCommand(error, true);
  } finally {
    monitor.busy = false;
  }
}

/* The line under the panel: the command the program answered, or its error in red. */
function sayCommand(answer, failed = false) {
  const box = $("monitor-command");
  const text = failed ? String(answer && answer.message || answer) : (answer && answer.command) || "";
  box.textContent = text;
  box.classList.toggle("failed", failed);
  monitor.lastCommand = text;
}
async function act(name, body, after) {
  try {
    const answer = await post(name, body);
    sayCommand(answer);
    if (after) await after(answer);
    await refreshMonitor();
    return answer;
  } catch (error) {
    sayCommand(error, true);
    return null;
  }
}

async function openLive(name) {  // the run's session being recorded now, asked for now (a run just started has a new one)
  let sessions = [];
  try { sessions = (await api("list", { path: name })).sessions || []; } catch (error) { /* not there yet */ }
  const running = sessions.find(s => s.running);
  const latest = running ? running.name : monitor.latest && monitor.latest[name];
  if (latest) navigate(join(name, latest)).catch(fail); else sayCommand(new Error(`${name} has no session yet; try again in a second`), true);
}

/* A start from this screen goes on to the live session, as VS Code opens it in a
   tab: the first run of the start (a saved run with several lines: the others stay under Running). */
async function startAndOpen(body) {
  return act("start", body, async answer => {
    const name = answer && answer.runs && answer.runs[0];
    if (!name) return;
    // The run's session folder may come a moment after its running file: wait for it (3 s at most),
    // so that an earlier session of the same run is never opened instead.
    for (let i = 0; i < 15; i++) {
      let sessions = [];
      try { sessions = (await api("list", { path: name })).sessions || []; } catch (error) { /* not there yet */ }
      const running = sessions.find(s => s.running);
      if (running) { navigate(join(name, running.name)).catch(fail); return; }
      await new Promise(resolve => setTimeout(resolve, 200));
    }
    sayCommand(new Error(`${name} listens, but its session did not show yet: open it under Running`), true);
  });
}

async function saveRun(run) {
  const names = monitor.saved.filter(s => s.kind === "run").map(s => s.name);
  const name = await ask(`Save ${run.name} as a saved run: its name${names.length ? ` (existing: ${names.join(", ")})` : ""}`, names[0] || "lab");
  if (!name) return;
  await act("saved-add", { name: name.trim(), kind: "run", args: runWords(run.command) });
}

/* The screen: the lists are drawn again at every refresh; the two forms are made once and
   keep what was typed. While a box of the screen has the focus nothing is redrawn. */
function renderMonitor() {
  const root = $("monitor-body");
  if (!root.firstChild) {
    for (const id of ["mon-running", "mon-saved", "mon-recent"]) root.append(el("div", { id }));
    root.append(renderListenForm(), el("div", { id: "mon-send" }), el("div", { id: "mon-protocols" }));
    monitor.protocolNames = "";
  }
  const typing = document.activeElement && root.contains(document.activeElement) && isTyping(document.activeElement);
  if (typing) return;
  // Nothing changed: nothing is redrawn, so that a click never lands on a row drawn anew.
  const drawn = JSON.stringify([monitor.running, monitor.saved, monitor.recent, monitor.protocols, monitor.sends, monitor.latest]);
  if (drawn === monitor.drawn) return;
  monitor.drawn = drawn;
  const names = monitor.protocols.map(p => p.name).join(",");
  if (names !== monitor.protocolNames) {  // the protocol boxes of the forms follow the protocols
    monitor.protocolNames = names;
    root.replaceChild(renderListenForm(), root.children[3]);
    $("mon-send").replaceChildren(renderSend());
  }
  $("mon-running").replaceChildren(renderRunning());
  $("mon-saved").replaceChildren(renderSavedRuns());
  $("mon-recent").replaceChildren(renderRecent());
  renderSendLists();
  $("mon-protocols").replaceChildren(renderProtocols());
}

function section(title, ...children) { return el("section", { class: "mon" }, el("h2", {}, title), ...children); }
function button(text, title, onclick, extra = {}) { return el("button", { title, onclick: event => { event.stopPropagation(); onclick(); }, ...extra }, text); }

function renderRunning() {
  const runs = monitor.running;
  if (!runs.length) return section("Running", el("p", { class: "note" }, "Nothing listens now."));
  return section("Running", el("table", { class: "grid" },
    el("tr", {}, ["Port", "Protocol", "Rules", "Origin", "Since", ""].map(t => el("th", {}, t))),
    runs.map(run => el("tr", { class: "row", title: "Open the live session (Enter)", tabindex: "0", onclick: () => openLive(run.name),
                               onkeydown: event => { if (event.key === "Enter" && event.target === event.currentTarget) openLive(run.name); } },
      el("td", {}, el("span", { class: "live-dot" }, "● "), String(run.port)),
      el("td", {}, run.protocol || el("span", { class: "muted" }, "no protocol · bytes")),
      el("td", {}, run.rules_file ? run.rules_file.replace(/\.rules\.ini$/, "") : "-"),
      el("td", {}, originText(run)), el("td", {}, run.start ? formatTime(parseIsoMicros(run.start)).slice(11, 19) : ""),
      el("td", { class: "actions" },
        !run.saved ? button("Save…", "Keep this command as a saved run", () => saveRun(run)) : null,
        button("Stop", `sirr stop --port ${run.port}`, () => act("stop", { port: run.port }), { class: "danger" }))))));
}

function renderSavedRuns() {
  const files = monitor.saved.filter(s => s.kind === "run");
  const live = new Set(monitor.running.map(r => r.name));
  const heading = savedRunsHeading(files);
  const blocks = files.map(file => {
    const names = file.lines.flatMap(line => lineRunNames(line.args));
    const all = names.length > 0 && names.every(n => live.has(n));
    const head = el("div", { class: "saved-head" },
      heading === "Ports" ? null : el("strong", {}, file.name),
      all ? button("■", `sirr stop --saved ${file.name}`, () => act("stop", { saved: file.name }))
          : button("▶", `sirr run --saved ${file.name}`, () => startAndOpen({ saved: file.name })),
      button("✕", `sirr saved remove ${file.name}`, async () => (await ask(`Remove the saved run ${file.name}?`)) && act("saved-remove", { name: file.name })));
    const lines = file.lines.map(line => {
      const theirs = lineRunNames(line.args), on = theirs.length && theirs.every(n => live.has(n));
      const { protocols, ports, rules } = parseRunArgs(line.args);
      return el("div", { class: `saved-line${on ? " live" : ""}` },
        el("code", {}, line.command),
        on ? button("■", `sirr stop --port ${ports.join(" --port ")}`, () => Promise.all(ports.map(port => act("stop", { port }))))
           : button("▶", line.command, () => startAndOpen(protocols.length ? { protocols, ports, rules } : { ports })),
        button("✕", `sirr saved remove ${file.name} ${line.line}`, () => act("saved-remove", { name: file.name, line: line.line })));
    });
    return el("div", { class: "saved-file" }, head, lines, file.problem ? el("div", { class: "failed" }, file.problem) : null,
      addLineForm(file.name));
  });
  if (!files.length) return section(heading, el("p", { class: "note" }, "No saved run yet: Save… a running one, or add a line below."), addLineForm(null));
  return section(heading, blocks);
}

function protocolSelect(id, none) {
  const select = el("select", { ...(id ? { id } : {}), title: "protocol", "aria-label": "protocol" });
  if (none) select.append(el("option", { value: "" }, "no protocol (bytes only)"));
  for (const p of monitor.protocols) select.append(el("option", { value: p.name }, p.name));
  return select;
}
function rulesSelect(id, protocolSelectNode) {
  const select = el("select", { ...(id ? { id } : {}), title: "rules file", "aria-label": "rules file" });
  const fill = () => {
    select.textContent = "";
    select.append(el("option", { value: "" }, "its rules"));
    const chosen = monitor.protocols.find(p => p.name === protocolSelectNode.value);
    for (const name of (chosen ? chosen.rules : []).filter(r => r !== (chosen && chosen.name))) select.append(el("option", { value: name }, name));
  };
  protocolSelectNode.addEventListener("change", fill);
  fill();
  return select;
}
function runFormBody(protocol, port, rules) {
  const body = {};
  if (protocol) body.protocols = [protocol];
  body.ports = String(port).split(",").map(s => Number(s.trim())).filter(Boolean);
  if (rules) body.rules = rules;
  return body;
}
function addLineForm(fileName) {
  const protocol = protocolSelect(null, true), rules = rulesSelect(null, protocol);
  const port = el("input", { placeholder: "port", size: "6", title: "port", "aria-label": "port" });
  const name = fileName ? null : el("input", { placeholder: "saved run name", size: "12", value: "lab", title: "saved run name", "aria-label": "saved run name" });
  const add = async () => {
    const args = [...(protocol.value ? [protocol.value] : []), "--port", port.value.trim(), ...(rules.value ? ["--rules", rules.value] : [])];
    await act("saved-add", { name: fileName || name.value.trim(), kind: "run", args });
  };
  return el("div", { class: "form" }, el("span", { class: "muted" }, "+ add a line:"), name, protocol, port, rules,
    el("button", { onclick: add }, "Add"));
}
function renderListenForm() {
  const protocol = protocolSelect("mon-protocol", true), rules = rulesSelect("mon-rules", protocol);
  const port = el("input", { id: "mon-port", placeholder: "port", size: "6", title: "port", "aria-label": "port" });
  const save = el("input", { placeholder: "save as (optional)", size: "12", title: "save as a saved run of this name (optional)", "aria-label": "save as (optional)" });
  const start = async () => {
    const body = runFormBody(protocol.value, port.value, rules.value);
    if (save.value.trim()) body.save = save.value.trim();
    await startAndOpen(body);
  };
  return section("+ listen on a port…", el("div", { class: "form" }, protocol, port, rules, save,
    el("button", { onclick: start }, "Start")));
}
function renderRecent() {
  if (!monitor.recent.length) return section("Recent", el("p", { class: "note" }, "No earlier run."));
  return section("Recent", el("div", { class: "chips" }, monitor.recent.map(c =>
    el("span", { class: "chip recent" }, el("a", { onclick: () => navigate(join(c.name, c.latest)) }, c.name), " ",
      button("▶", `start ${c.name} again`, () => startAndOpen(startBodyOf(c.name)))))));
}

function renderSend() {
  const protocol = protocolSelect("send-protocol", false), rules = rulesSelect("send-rules", protocol);
  const field = (placeholder, size = 6, value = "") => el("input", { placeholder, size: String(size), value, title: placeholder, "aria-label": placeholder });
  const host = field("host", 11, "127.0.0.1"), port = field("port"), rate = field("rate", 4, "10"), count = field("count", 5);
  const invalid = field("invalid every", 5), truncate = field("truncate every", 5), seed = field("seed", 4);
  const wild = el("input", { type: "checkbox" }), keep = el("input", { type: "checkbox" });
  const sets = el("div", { class: "sets" });
  const addSet = () => sets.append(el("div", {}, el("input", { placeholder: "field=value", size: "22", title: "fix a field: field=value", "aria-label": "field=value" })));
  const body = () => {
    const b = { protocol: protocol.value, port: Number(port.value), host: host.value.trim() || undefined, rules: rules.value || undefined,
                rate: rate.value || undefined, count: count.value || undefined, invalid: invalid.value || undefined,
                truncate: truncate.value || undefined, seed: seed.value || undefined, wild: wild.checked, keep: keep.checked,
                set: [...sets.querySelectorAll("input")].map(i => i.value.trim()).filter(Boolean) };
    return b;
  };
  const sendArgs = () => {
    const b = body(), words = [b.protocol, "--port", String(b.port)];
    for (const [key, flag] of [["host", "--host"], ["rules", "--rules"], ["rate", "--rate"], ["count", "--count"], ["invalid", "--invalid"], ["truncate", "--truncate"], ["seed", "--seed"]]) {
      if (b[key] !== undefined && String(b[key]) !== "") words.push(flag, String(b[key]));
    }
    for (const s of b.set) words.push("--set", s);
    if (b.wild) words.push("--wild");
    if (b.keep) words.push("--keep");
    return words;
  };
  const startSending = () => act("send", body(), answer => { monitor.sends.push({ pid: answer.pid, command: answer.command }); renderMonitor(); });
  const saveTo = async () => {
    const first = monitor.saved.find(s => s.kind === "send");
    const name = await ask("Save this send as: its name", first ? first.name : "bench");
    if (name) await act("saved-add", { name: name.trim(), kind: "send", args: sendArgs() });
  };
  return section("Send", el("div", { class: "form" }, protocol, host, port, rules, rate, count, invalid, truncate, seed,
      el("label", {}, wild, " wild"), el("label", {}, keep, " keep files"),
      el("button", { onclick: addSet, title: "fix a field: --set field=value" }, "+ set"),
      el("button", { onclick: startSending }, "Start sending"), el("button", { onclick: saveTo }, "Save to…")),
    sets, el("div", { id: "send-lists" }));
}

/* The sends running now and the saved sends, under the Send form; drawn at every refresh. */
function renderSendLists() {
  const box = $("send-lists");
  if (!box) return;
  const files = monitor.saved.filter(s => s.kind === "send");
  const running = monitor.sends.map(send => el("div", { class: "saved-line live" }, el("code", {}, send.command),
    button("Stop sending", `end process ${send.pid}`, () => act("send-stop", { pid: send.pid }, () => { monitor.sends = monitor.sends.filter(s => s !== send); }))));
  const savedSends = files.map(file => el("div", { class: "saved-file" },
    el("div", { class: "saved-head" }, el("strong", {}, file.name),
      button("▷", `sirr send --saved ${file.name}`, () => act("send", { saved: file.name }, answer => { monitor.sends.push({ pid: answer.pid, command: answer.command }); })),
      button("✕", `sirr saved remove ${file.name}`, async () => (await ask(`Remove the saved send ${file.name}?`)) && act("saved-remove", { name: file.name }))),
    file.lines.map(line => el("div", { class: "saved-line" }, el("code", {}, line.command),
      button("▷", line.command, () => act("send", { saved: file.name })),
      button("✕", `sirr saved remove ${file.name} ${line.line}`, () => act("saved-remove", { name: file.name, line: line.line }))))));
  box.replaceChildren(running.length ? el("h3", {}, "Sending now") : "", ...running,
    savedSends.length ? el("h3", {}, "Saved sends") : "", ...savedSends);
}

function renderProtocols() {
  return section("Protocols", el("table", { class: "grid" },
    el("tr", {}, ["Protocol", "From", "Parser", "Rules files", "Recorded on port"].map(t => el("th", {}, t))),
    monitor.protocols.map(p => el("tr", {}, el("td", {}, p.name), el("td", {}, p.source || "-"), el("td", {}, p.parser),
      el("td", {}, (p.rules || []).join(", ") || "-"), el("td", {}, (p.ports || []).join(", ") || "-")))));
}

$("monitor-button").addEventListener("click", () => { openMonitor().catch(fail); });
