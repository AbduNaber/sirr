/* ------------------------------------------------------------------ screens */

// ``selection`` counts selections: details read for an older one are not shown.
// ``fields``: the sampled field list of the session shown; ``dataChange``: the "Data change" box.
const state = { root: "recordings", path: "", session: null, rows: null, selected: -1, onlyAnomalies: false,
                selection: 0, fields: null, dataChange: false, kinds: { warning: true, error: true, drop: true, unmatched: false },
                ruleHits: [], ruleFilter: null };  // ruleFilter: one rule's hit { id, field, message, messages: Set }
const $ = id => document.getElementById(id);

function show(name) {
  for (const id of ["start", "listing", "session", "monitor"]) $(id).hidden = id !== name;
  if (name !== "monitor" && typeof stopMonitor === "function") stopMonitor();
  $("together-view").hidden = true;  // leaving a session leaves Together too
  $("together-button").hidden = name !== "session";
  $("together-button").setAttribute("aria-pressed", "false");
  $("reload").hidden = name === "monitor";  // the Monitor reads itself every 2 s
  $("goto-box").hidden = name !== "session";
  $("goto-error").textContent = "";
  if (name !== "session") { $("info").textContent = ""; $("status-pos").textContent = ""; stopLive(); }  // no Follow off the session
  renderStatusKeys(name);
}

/* A grid of label and value pairs (the message's time, source, …). */
function kvList(pairs) {
  return el("dl", { class: "kv" }, pairs.filter(Boolean).map(([key, value]) => el("div", {}, el("dt", {}, key), el("dd", {}, value))));
}
function fail(error) {
  $("message").hidden = false;
  $("message").textContent = String(error && error.message || error);
}

/* A click target that the keyboard reaches too (Tab, then Enter). */
function keyboardOpens(attributes, action) {
  return { ...attributes, tabindex: "0", onclick: action,
           onkeydown: event => { if (event.key === "Enter" && event.target === event.currentTarget) { event.preventDefault(); action(); } } };
}

function renderCrumbs() {
  const crumbs = $("crumbs");
  crumbs.textContent = "";
  const parts = split(state.path);
  crumbs.title = [state.root, ...parts].join(" / ");  // the whole path, when a name is cut
  crumbs.append(el("a", keyboardOpens({ role: "link", title: state.root }, () => navigate("").catch(fail)), state.root));
  parts.forEach((part, i) => {
    crumbs.append(" / ");
    crumbs.append(el("a", keyboardOpens({ role: "link", title: part }, () => navigate(parts.slice(0, i + 1).join("/")).catch(fail)), part));
  });
}

function setBusy(text) {
  $("busy").hidden = !text;
  $("busy").textContent = text || "";
}

async function navigate(path) {
  $("message").hidden = true;
  state.path = path;
  renderCrumbs();
  setBusy("Loading…");
  try { await openPath(path); } finally { setBusy(""); $("loading").hidden = true; }
}

async function openPath(path) {
  const listing = await api("list", { path });
  if (!path) { state.root = listing.name || "recordings"; renderCrumbs(); }
  if (listing.kind === "session") return openSession(path);
  if (listing.kind === "config") return openSessionList(path, listing.sessions);
  return openConfigList(path, listing.configs);
}

function openConfigList(path, configs) {
  const listing = $("listing");
  listing.textContent = "";
  listing.append(el("p", { class: "note", style: "padding: 0 0 12px" },
    el("a", keyboardOpens({ role: "link", style: "cursor: pointer" }, () => openMonitor().catch(fail)), "Monitor and Send"),
    ": what listens now, saved runs and sends, start and stop."));
  if (!configs.length) {
    listing.append(el("p", { class: "note", style: "padding: 14px" }, "No recordings in this folder."));
  } else {
    listing.append(el("table", { class: "grid" },
      el("tr", {}, el("th", {}, "Run"), el("th", {}, "Sessions"), el("th", {}, "Latest session")),
      configs.map(c => el("tr", keyboardOpens({ class: "row" }, () => navigate(join(path, c.name)).catch(fail)),
        el("td", {}, c.running ? el("span", { class: "live-dot", title: "running now" }, "● ") : null, c.name),
        el("td", { class: "num" }, c.sessions), el("td", {}, c.latest)))));
  }
  show("listing");
}

function openSessionList(path, rows) {
  const listing = $("listing");
  listing.textContent = "";
  listing.append(el("table", { class: "grid" },
    el("tr", {}, ["Session", "Start", "Duration", "Messages", "Warnings", "Errors", "Dropped", "Size", "State", "Parser"]
      .map(title => el("th", title === "Parser" ? { class: "parser" } : {}, title))),
    rows.map(row => {
      const info = row.info || {}, counters = info.counters || {};
      const start = info.start ? parseIsoMicros(info.start) : null;
      const end = info.end ? parseIsoMicros(info.end) : (row.modified ? row.modified * 1000 : null);
      const [, label, css] = sessionState(row.info, row.modified, row.running);
      return el("tr", keyboardOpens({ class: "row", title: info.parser_module ? `parser ${info.parser_module} (${info.parser_class || ""})` : "" },
                                    () => navigate(join(path, row.name)).catch(fail)),
        el("td", {}, row.running ? el("span", { class: "live-dot", title: "running now" }, "● ") : null, row.name),
        el("td", {}, start ? formatTime(start) : ""),
        el("td", { title: info.end ? "" : "not ended: up to the last update of session.json" },
          start && end ? (info.end ? "" : "≥ ") + formatDuration((end - start) / 1e6) : "unknown"),
        el("td", { class: "num" }, counters.recorded ?? ""), el("td", { class: "num" }, counters.warned ?? ""),
        el("td", { class: "num" }, counters.errors ?? ""), el("td", { class: "num" }, counters.dropped ?? ""),
        el("td", { class: "num" }, formatBytes(row.size)), el("td", { class: css }, label),
        ...[info.parser_module ? `${info.parser_module} (${info.parser_class || ""})` : ""].map(text => el("td", { class: "muted parser", title: text }, text)));
    })));
  if (!rows.length) listing.append(el("p", { class: "note", style: "padding: 14px" }, "No sessions in this folder."));
  show("listing");
}

async function openSession(path) {
  const session = await Session.load(path);
  if (session.info && session.info.format_version < 2) {
    fail(`${split(path).pop()} was recorded by an older version (format ${session.info.format_version}) and cannot be shown; ` +
         "export it with that version, or delete it.");
    show("listing");
    return;
  }
  const again = state.session && state.session.path === path;  // Reload: keep the range
  const changesTab = whatChangesShown();
  state.session = session;
  if (!again) WC.range = null;
  WC.summary = null;
  renderSessionInfo(session);
  const reloaded = state.chart && state.chart.sessionPath === path ? state.chart.path : null;
  closeChart(false);
  if (!again) { state.ruleHits = []; state.ruleFilter = null; $("kind-rule").hidden = true; }
  loadRuleHits(session);
  buildRows();
  show("session");
  applyLayout();
  drawTimeline();
  loadFieldList(session);
  if (session.running) startLive(path); else stopLive();
  const params = new URLSearchParams(location.search);
  if (reloaded) chooseField(reloaded);  // reloaded: read it again
  else if (params.has("chart") && !state.chartRequested) { state.chartRequested = true; chooseField(params.get("chart")); }
  if (changesTab) showWhatChanges(true);  // the What changes tab stays open over a reload
  const pending = state.pendingSelect;
  state.pendingSelect = undefined;
  if (Number.isInteger(pending) && pending < session.count) { goTo(`#${pending + 1}`); return; }
  // A running session opens following its newest message, the list at the bottom (D-30).
  if (session.running && !params.has("select")) { followNewest(); return; }
  const requested = params.has("select") ? Number(params.get("select")) : NaN;
  const firstRow = Number.isInteger(requested) ? state.rows.indexOf(requested)
    : state.rows.findIndex(r => r >= 0 && (session.status[r] === WARNING || session.status[r] === ERROR));
  await select(firstRow >= 0 ? firstRow : 0, true);
}

/* The counts of the kinds and the status bar's facts of the session shown. */
function renderSessionInfo(session) {
  const info = session.info || {};
  const [, label, css] = session.gone ? ["ended", "ended without a message: SIRR keeps no empty session", "state-ended"]
    : sessionState(session.info, session.infoModified, session.running);
  const counted = [0, 0, 0, 0];
  for (const status of session.status) counted[status]++;
  session.counts = { warning: counted[WARNING], error: counted[ERROR], drop: session.drops.length, unmatched: counted[UNMATCHED] };
  for (const kind of ["warning", "error", "drop", "unmatched"]) $(`count-${kind}`).textContent = session.counts[kind].toLocaleString("en-US");
  $("kind-unmatched").hidden = !counted[UNMATCHED];  // only in sessions that have some
  // The list has a row per drop event; one event may stand for many datagrams.
  const lost = session.drops.reduce((sum, d) => sum + (d.count || 0), 0);
  $("kind-drop").title = `Show or hide dropped datagrams: in the list, on the timeline and for N. ${plural(session.drops.length, "drop event")}`
    + ` (the count), ${plural(lost, "datagram")} or record${lost === 1 ? "" : "s"} not recorded.`;
  const first = session.count ? session.ts[0] : null;
  $("info").textContent = "";
  $("info").append(...[  // in the status bar; the run is in the path at the top
    el("span", { class: css }, label),
    el("span", {}, `${session.count.toLocaleString("en-US")} messages`),
    first !== null ? el("span", {}, `${formatTime(first).slice(0, 10)}, times ${timeZoneLabel(first)}`) : null,
    info.parser_module ? el("span", { title: info.parser_class || "" }, `parser ${info.parser_module}`) : null,
  ].filter(Boolean));  // no "null" for a missing fact
}

/* ---------------------------------------------------------------- live ---
   A running session (D-30 rule 2): the page asks for its summary every LIVE_MS; when the
   count grew, or the session ended, it reads the index again and shows the new messages.
   Follow (on by default) selects the newest message; Pause keeps the selection and counts
   the new ones. The chart, What changes and Together, when open, are asked for again. */

const LIVE_MS = 1000, LISTENING_MS = 2000;
const live = { path: null, timer: null, follow: true, base: 0, busy: false, selecting: false };

function startLive(path) {
  stopLive();
  live.path = path; live.follow = true; live.base = state.session.count;
  $("follow").hidden = false;
  renderFollow();
  live.timer = setInterval(liveTick, LIVE_MS);
}
function stopLive() {
  if (live.timer) clearInterval(live.timer);
  live.timer = null; live.path = null;
  $("follow").hidden = true;
}
function setFollow(on) {
  live.follow = on;
  if (on && state.session) { live.base = state.session.count; followNewest(); }
  renderFollow();
}
function renderFollow() {
  const fresh = state.session ? state.session.count - live.base : 0;
  $("follow").setAttribute("aria-pressed", String(live.follow));
  $("follow").textContent = live.follow ? "Follow" : fresh > 0 ? `Paused · ${fresh.toLocaleString("en-US")} new` : "Paused";
}
function followNewest() {
  if (!state.rows || !state.rows.length) return;
  live.selecting = true;
  try { select(state.rows.length - 1); } finally { live.selecting = false; }
  $("list").scrollTop = $("list").scrollHeight;
}
async function liveTick() {
  const path = live.path, session = state.session;
  if (live.busy || !session || session.path !== path || $("session").hidden && $("together-view").hidden) return;
  live.busy = true;
  try {
    const summary = await api("session", { path });
    if (state.session !== session) return;
    if (summary.count === session.count && summary.running) return;  // nothing new yet
    await refreshSession(session, summary);
  } catch (error) {
    // The session is being written: a message not complete yet is read at the next tick.
    // 0.23.2: or it is gone: a run that ends without a message leaves no session (SIRR keeps
    // no empty one). When its run no longer listens, the session ended: no LIVE any more.
    if (state.session === session && !(await stillListens(path))) {
      session.running = false; session.gone = true;
      renderSessionInfo(session);
      updateStatus();
      stopLive();
    }
  } finally {
    live.busy = false;
  }
}
/** Whether the run of the session at `path` still listens (/api/running); true when unknown. */
async function stillListens(path) {
  try { return ((await api("running")).runs || []).some(run => run.name === path.split("/")[0]); }
  catch (error) { return true; }
}
async function refreshSession(session, summary) {
  const buffer = await api("index", { path: session.path }, true);
  if (state.session !== session) return;
  session.info = summary.info;
  session.infoModified = summary.infoModified;
  session.running = Boolean(summary.running);
  // The oldest data files were removed for the disk limit, so every message has a
  // new number (also when the count grew meanwhile): the rule's messages and the chart's change
  // numbers are read again, from the end.
  const renumbered = session.first !== undefined && summary.first !== undefined && summary.first !== session.first;
  session.first = summary.first;
  if (renumbered && state.ruleFilter) Object.assign(state.ruleFilter, { list: [], messages: new Set(), from: null, to: 0, done: false });
  if (renumbered && state.chart) { state.chart.numbers = null; state.chart.listed = null; }
  Object.assign(session, indexColumns(buffer, summary.count));
  session.drops = summary.drops.map(d => ({ ts: parseIsoMicros(d.timestamp), kind: d.kind, count: d.count, last: d.last }))
    .filter(d => d.ts !== null).sort((a, b) => a.ts - b.ts);
  renderSessionInfo(session);
  loadRuleHits(session);
  session.changeCounts = null;  // the tree's ×N and Hide unchanging: counted again for the grown session
  buildRows();
  drawTimeline();
  updateStatus();
  if (live.follow) { live.base = session.count; followNewest(); } else renderFollow();
  if (state.chart && state.chart.path) runChart(state.chart.path, true);  // asked for again (an older one stops); shown until then
  if (whatChangesShown()) { WC.summary = null; loadWhatChanges(); }
  if (!$("together-view").hidden) openTogether();
  if (!session.running) stopLive();  // ended: an ordinary session from now on
}

/* The top bar: what listens on this computer now, from the program (D-25 rule 3). */
async function pollListening() {
  try {
    const status = await api("running");
    const box = $("listening");
    const some = status.runs && status.runs.length > 0;
    box.textContent = "";
    box.append(el("span", { class: some ? "live-dot" : "" }, "● "), status.text || "nothing listens");
    box.classList.toggle("live", some);
    box.title = some ? status.runs.map(r => `${r.protocol || "no protocol"} on port ${r.port} (${r.origin})`).join("\n")
      : "Nothing listens on this computer now (sirr status)";
  } catch (error) {
    // The program is gone or busy: the bar keeps what it had.
  }
}

/* A message to stop at: a warning, an error, an unmatched message (when shown), or with
   "Data change" on, a change of the chosen field. */
function isAnomaly(n) {
  const status = state.session.status[n];
  return kindShown(status) && status !== DECODED || dataChanged(n);
}
/* Whether the kind of a message status is switched on (decoded messages always are). */
function kindShown(status) {
  return status === DECODED || (status === WARNING && state.kinds.warning) || (status === ERROR && state.kinds.error)
    || (status === UNMATCHED && state.kinds.unmatched);
}
function isAnomalyRow(row) { return row < 0 ? state.kinds.drop : isAnomaly(row); }
function dataChanged(n) {
  const changes = state.dataChange && state.chart && state.chart.result && state.chart.result.changes;
  return Boolean(changes && changes.changed[n]);
}

/* Rows of the message list: message numbers, and -(i + 1) for drop event i, in time order. */
/* A kind switched off hides its messages everywhere: the list, the timeline and N. */
function shown(n) {
  if (!kindShown(state.session.status[n])) return false;
  if (state.ruleFilter && !state.ruleFilter.messages.has(n)) return false;  // only that rule's messages
  return !state.onlyAnomalies || isAnomaly(n);
}

/* ------------------------------------------------------------ rule hits ---
   The rules a session broke (``/api/rule-hits``: field and message, count, latest messages). A
   rule chosen (here with the chip, or by the window around this page) keeps only its
   messages in the list, on the timeline and for N. The overview lists only
   each rule's latest messages: all of them come in pages (loadRuleMessages). */
async function loadRuleHits(session) {
  try {
    const answer = await api("rule-hits", { path: session.path });
    if (state.session !== session) return;
    state.ruleHits = answer.hits || [];
    if (state.ruleFilter) loadRuleMessages(session, state.ruleFilter);  // a running session: its new messages
    tellParent("ruleHits", { hits: state.ruleHits.map(hit => ({ id: hit.id, field: hit.field, message: hit.message, count: hit.count })),
                             rule: state.ruleFilter ? state.ruleFilter.id : null });
  } catch (error) { /* an older program without the answer: no rule list */ }
}
function applyRuleFilter(id) {
  const hit = id ? state.ruleHits.find(h => h.id === id) : null;
  state.ruleFilter = hit ? { id: hit.id, field: hit.field, message: hit.message, messages: new Set(hit.messages), list: [],
                             from: null, to: 0, messageCount: 0, done: false } : null;
  const chip = $("kind-rule");
  chip.hidden = !hit;
  if (hit) {
    chip.textContent = "";
    chip.append(el("i", { style: "background:var(--warn)" }), `rule ${hit.field}: ${hit.message} `,
                el("span", { id: "rule-note", class: "muted" }, ""), el("span", { class: "count" }, "✕"));
  }
  if (state.session && state.rows) refilter();  // openSession builds the rows itself afterwards
  tellParent("ruleHits", { hits: state.ruleHits.map(h => ({ id: h.id, field: h.field, message: h.message, count: h.count })), rule: id || null });
  if (state.ruleFilter && state.session) loadRuleMessages(state.session, state.ruleFilter);
}
/* The messages of the rule chosen: at most RULE_LIMIT, the latest. Pages
   from the end (last=1, to=) until the limit or the first message, then from where they
   stopped (from=); over the limit the oldest go. The list is filtered again after the first
   page and at the end. */
async function loadRuleMessages(session, filter) {
  if (filter.loading) return;
  filter.loading = true;
  let pages = 0, grew = false;
  try {
    for (;;) {
      const back = filter.from === null || (filter.from > 0 && filter.list.length < RULE_LIMIT);
      const page = await api("rule-hits", { path: session.path, rule: filter.id,
        ...(back ? { last: "1", ...(filter.from === null ? {} : { to: filter.from }) } : { from: filter.to }) });
      if (state.ruleFilter !== filter || state.session !== session) return;
      if (page.total < filter.to) {  // numbered again (data files removed): from the end again
        Object.assign(filter, { list: [], messages: new Set(), from: null, to: 0, done: false });
        continue;
      }
      const before = [filter.from, filter.to, filter.list.length];
      grew = addRuleHits(filter, page, back, RULE_LIMIT) || grew;
      const finished = filter.done && !(filter.from > 0 && filter.list.length < RULE_LIMIT);
      if (grew && state.rows && (++pages === 1 || finished)) { refilter(); grew = false; }
      const note = $("rule-note");
      if (note) note.textContent = ruleHitsNote(filter);
      if (finished || (before[0] === filter.from && before[1] === filter.to && before[2] === filter.list.length)) break;
    }
  } catch (error) { /* asked again with the next rule hits */ } finally { filter.loading = false; }
}
/* A page of a rule's messages into the filter: ``back``, the page before what it has (the
   first one: the latest messages); otherwise the page after it. Whether its messages changed. */
function addRuleHits(filter, page, back, limit) {
  let list = filter.list;
  const before = list.length;
  if (back) {
    const first = filter.from === null ? Infinity : (list.length ? list[0] : Infinity);
    const older = page.messages.filter(n => n < first), room = Math.max(0, limit - list.length);
    const taken = older.slice(Math.max(0, older.length - room));
    list = taken.concat(list);
    if (filter.from === null) { filter.to = page.to; filter.done = page.to >= page.total; }
    filter.from = taken.length < older.length ? (list.length ? list[0] : page.to) : page.from;
  } else {
    for (const n of page.messages) if (!list.length || n > list[list.length - 1]) list.push(n);
    if (list.length > limit) { list = list.slice(list.length - limit); filter.from = list[0]; }
    filter.to = Math.max(filter.to, page.to); filter.done = page.to >= page.total;
  }
  filter.messageCount = page.messageCount;
  const changed = list.length !== before || list !== filter.list;
  filter.list = list;
  if (changed) filter.messages = new Set(list);
  return changed;
}
/* "the latest 1,000,000 of 86,400,000 messages" when a rule has more than the viewer keeps. */
function ruleHitsNote(filter) {
  return filter && filter.from !== null && filter.list.length < filter.messageCount
    ? `(the latest ${filter.list.length.toLocaleString("en-US")} of ${filter.messageCount.toLocaleString("en-US")} messages) ` : "";
}

/* The window around this page (the VS Code panel frames it): it hears what is selected
   and which rules were hit, and may choose a rule. Nothing secret travels: the session
   path, numbers and decoded values of a recording this computer serves. */
const framed = window.parent && window.parent !== window;
function tellParent(event, data) {
  if (!framed) return;
  try { window.parent.postMessage({ type: "sirr", event, session: state.session ? state.session.path : "", ...data }, "*"); }
  catch (error) { /* a parent that refuses messages */ }
}
window.addEventListener("message", event => {
  const message = event.data;
  if (!framed || !message || message.type !== "sirr") return;
  if (message.event === "rule") applyRuleFilter(message.id || null);
  if (message.event === "select" && Number.isInteger(message.number) && state.session) goTo(`#${message.number + 1}`);
});
function buildRows() {
  const session = state.session, rows = [];
  let drop = 0;
  for (let n = 0; n < session.count; n++) {
    while (drop < session.drops.length && session.drops[drop].ts <= session.ts[n]) {
      const row = -(drop++ + 1);
      if (state.kinds.drop) rows.push(row);
    }
    if (shown(n)) rows.push(n);
  }
  while (drop < session.drops.length) {
    const row = -(drop++ + 1);
    if (state.kinds.drop) rows.push(row);
  }
  state.rows = rows;
  $("list-inner").style.height = `${rows.length * ROW}px`;
  renderList();
}

const ROW = 22;
function renderList() {
  const list = $("list"), inner = $("list-inner"), session = state.session;
  const first = Math.max(0, Math.floor(list.scrollTop / ROW) - 5);
  const last = Math.min(state.rows.length, Math.ceil((list.scrollTop + list.clientHeight) / ROW) + 5);
  inner.textContent = "";
  for (let r = first; r < last; r++) {
    const value = state.rows[r];
    let text, css;
    if (value < 0) {
      const drop = session.drops[-value - 1];
      text = `${formatClock(drop.ts)}  ${drop.count} ${drop.kind === "datagrams_dropped" ? "datagram" : "record"}${drop.count === 1 ? "" : "s"} dropped`;
      css = "event";
    } else {
      const entry = session.entry(value);
      text = `#${String(value + 1).padEnd(7)} ${formatClock(entry.ts)}  ${STATUS[entry.status].padEnd(9)} ${entry.length} B`;
      css = STATUS[entry.status] + (dataChanged(value) ? " delta" : "");
    }
    inner.append(el("div", { class: `row ${css}${r === state.selected ? " selected" : ""}`, style: `top:${r * ROW}px`,
      "data-row": r, onclick: () => select(r) }, text));
  }
}

function drawTimeline() {
  const canvas = $("timeline"), session = state.session;
  const width = canvas.clientWidth, height = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio; canvas.height = height * ratio;
  const g = canvas.getContext("2d");
  g.scale(ratio, ratio);
  g.clearRect(0, 0, width, height);
  const styles = getComputedStyle(document.documentElement);
  const color = name => styles.getPropertyValue(name).trim();
  if (!session.count && !session.drops.length) return;
  const { start, end, span } = session.range();
  const x = ts => (ts - start) / span * (width - 1);
  state.timeline = { start, span, width };
  const bins = new Uint32Array(Math.max(1, width));
  for (let n = 0; n < session.count; n++) bins[Math.floor(x(session.ts[n]))]++;
  const top = Math.max(...bins);
  g.fillStyle = color("--line");
  for (let i = 0; i < bins.length; i++) {
    if (!bins[i]) continue;
    const h = Math.max(2, Math.log1p(bins[i]) / Math.log1p(top) * (height - 26));
    g.fillRect(i, height - 14 - h, 1, h);
  }
  for (let n = 0; n < session.count; n++) {
    const status = session.status[n];
    if (status === DECODED || !kindShown(status)) continue;
    g.fillStyle = color(status === ERROR ? "--error" : status === UNMATCHED ? "--unmatched" : "--warn");
    g.fillRect(Math.floor(x(session.ts[n])), 2, 2, 12);
  }
  g.fillStyle = color("--drop");
  if (state.kinds.drop) for (const drop of session.drops) g.fillRect(Math.floor(x(drop.ts)), 14, 2, 10);
  if (state.dataChange && state.chart && state.chart.result) {
    g.fillStyle = color("--delta");
    const changed = state.chart.result.changes.changed;
    for (let n = 0; n < session.count; n++) if (changed[n]) g.fillRect(Math.floor(x(session.ts[n])), 24, 2, 8);
  }
  g.fillStyle = color("--muted");
  g.font = "11px " + styles.getPropertyValue("--sans");
  const startLabel = formatClock(start).slice(0, 8), endLabel = formatClock(end).slice(0, 8);
  g.fillText(startLabel, 2, height - 2);
  g.fillText(endLabel, width - g.measureText(endLabel).width - 2, height - 2);
  // Ticks at round times, where their labels fit between the ends' labels.
  const label = g.measureText("00:00:00").width + 24;
  const step = TICK_STEPS.find(seconds => seconds * 1e6 / span * width >= label) || TICK_STEPS[TICK_STEPS.length - 1];
  const unit = step * 1e6;
  for (const tick of timeTicks(start, end, unit)) {  // round in local time, also across a daylight-saving change
    const position = x(tick);
    if (position < label || position > width - label) continue;
    g.fillRect(Math.floor(position), height - 14, 1, 3);
    const text = formatClock(tick).slice(0, step < 60 ? 8 : 5);
    g.fillText(text, position - g.measureText(text).width / 2, height - 2);
  }
  const value = state.rows && state.rows[state.selected];
  if (value != null) {
    const ts = value < 0 ? session.drops[-value - 1].ts : session.ts[value];
    g.fillStyle = color("--accent");
    g.fillRect(Math.floor(x(ts)), 0, 2, height - 14);
  }
}

const TICK_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400];

$("timeline").addEventListener("click", event => {
  const t = state.timeline;
  if (t && !WC.dragged) selectAt(t.start + event.offsetX / (t.width - 1) * t.span);
  WC.dragged = false;
});
// A click selects a message; a drag (more than DRAG_PX) chooses the range of What changes.
const DRAG_PX = 4;
const timelineTs = event => state.timeline.start + event.offsetX / (state.timeline.width - 1) * state.timeline.span;
$("timeline").addEventListener("pointerdown", event => {
  if (event.button !== 0 || !state.timeline || !state.session) return;
  WC.press = { x: event.offsetX, ts: timelineTs(event), pointer: event.pointerId };
  WC.dragged = false;
});
$("timeline").addEventListener("pointermove", event => {
  if (!WC.press) return;
  if (!(event.buttons & 1)) { WC.press = null; rangeDrag = null; drawRange(); return; }  // released outside: no drag
  if (!rangeDrag) {
    if (Math.abs(event.offsetX - WC.press.x) <= DRAG_PX) return;
    rangeDrag = [WC.press.ts, WC.press.ts];
    try { $("timeline").setPointerCapture(WC.press.pointer); } catch { /* not a live pointer */ }
  }
  rangeDrag[1] = timelineTs(event);
  drawRange();
});
$("timeline").addEventListener("pointerup", () => {
  WC.press = null;
  if (!rangeDrag) return;
  const session = state.session, last = Math.max(...rangeDrag), from = session.nearest(Math.min(...rangeDrag));
  rangeDrag = null;
  WC.dragged = true;  // the click that ends the drag does not select a message
  let end = session.nearest(last);  // the first message after the range
  if (end < session.count && session.ts[end] <= last) end++;
  WC.range = end - from >= 2 ? [from, end] : null;
  showWhatChanges(true);
});
$("timeline").addEventListener("pointercancel", () => { WC.press = null; rangeDrag = null; drawRange(); });

/* Selects the message at or after ts (or the next row shown, when it is filtered out). */
function selectAt(ts) {
  if (!state.session.count) return;
  const n = state.session.nearest(ts);
  let row = state.rows.indexOf(n);
  if (row < 0) {  // filtered out: the nearest row after it
    row = state.rows.findIndex(r => r >= 0 ? r >= n : state.session.drops[-r - 1].ts >= ts);
    if (row < 0) row = state.rows.length - 1;
  }
  select(row, true);
}

