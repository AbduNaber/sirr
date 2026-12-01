// @ts-check
/* Together in VS Code (D-34): the sessions of one start side by side, recorded
   or live. All messages in time order on the left; for the chosen moment, the latest message
   of each session in a column. A name hides or shows its session (D-05). The page asks the
   control API through the extension, as the session tab does. */
"use strict";

/** The messages of several sessions in time order: which session and which message each row is. */
function mergeByTime(sessions) {
  const total = sessions.reduce((sum, s) => sum + s.count, 0);
  const which = new Uint16Array(total), number = new Uint32Array(total), ts = new Float64Array(total);
  let k = 0;
  sessions.forEach((s, i) => { for (let n = 0; n < s.count; n++, k++) { which[k] = i; number[k] = n; ts[k] = s.ts[n]; } });
  const order = Array.from({ length: total }, (_, i) => i).sort((a, b) => ts[a] - ts[b] || which[a] - which[b] || number[a] - number[b]);
  return { count: total, session: Uint16Array.from(order, i => which[i]), number: Uint32Array.from(order, i => number[i]), ts: Float64Array.from(order, i => ts[i]) };
}
/** The latest message of a session at or before ``moment`` (µs); -1 when none. */
function latestAt(ts, count, moment) {
  let lo = 0, hi = count;
  while (lo < hi) { const m = (lo + hi) >> 1; if (ts[m] <= moment) lo = m + 1; else hi = m; }
  return lo - 1;
}
/** Adds index bytes (/api/index?from=s.count: times, lengths, statuses as columns) to a
    session's times and statuses; `wanted` at most. The arrays grow by doubling. */
function appendIndex(s, buffer, wanted) {
  const rows = Math.floor(buffer.byteLength / 13), add = Math.min(Math.max(0, wanted), rows);
  const need = s.count + add;
  if (s.ts.length < need) {
    const capacity = Math.max(need, s.ts.length * 2, 1024);
    const ts = new Float64Array(capacity), status = new Uint8Array(capacity);
    ts.set(s.ts.subarray(0, s.count)); status.set(s.status.subarray(0, s.count));
    s.ts = ts; s.status = status;
  }
  s.ts.set(new Float64Array(buffer, 0, add), s.count);
  s.status.set(new Uint8Array(buffer, 12 * rows, add), s.count);
  s.count = need;
}
/** The index part of a look's answer `a` (/api/live) into a session: from 0 when
    its messages were numbered again (`s.reset`: merged again). When the answer says
    how many messages were removed for the disk limit, they are taken away from the start instead
    (`s.removed`: the merged list loses them, shiftMerged). Pure but for `s`. */
function takeSessionIndex(s, a, index) {
  if (a.reset) { s.count = 0; s.ts = new Float64Array(0); s.status = new Uint8Array(0); s.reset = true; s.shown = null; s.epoch = (s.epoch || 0) + 1; }
  else if (a.removed) {
    const n = Math.min(a.removed, s.count);
    s.ts.copyWithin(0, n, s.count); s.status.copyWithin(0, n, s.count); s.count -= n;
    s.removed = (s.removed || 0) + n; s.epoch = (s.epoch || 0) + 1;  // its timeline: counted again once
    if (s.shown) s.shown = s.shown.n >= n ? { n: s.shown.n - n, answer: s.shown.answer } : null;
  }
  appendIndex(s, index, a.to - a.from);
  s.first = a.first;
  if (a.session) { s.drops = a.session.dropCount === undefined ? null : a.session.dropCount; s.parts = (a.session.partsFrom || 0) + (a.session.parts || []).length; }
}
/** The merged list without the first `removed` messages of session `k` (the others of it move
    down by `removed`); the order stays. One pass. Pure. */
function shiftMerged(merged, k, removed) {
  let w = 0;
  for (let i = 0; i < merged.count; i++) {
    const n = merged.number[i];
    if (merged.session[i] === k) { if (n < removed) continue; merged.number[w] = n - removed; }
    else merged.number[w] = n;
    merged.session[w] = merged.session[i]; merged.ts[w] = merged.ts[i]; w++;
  }
  merged.count = w;
  return merged;
}
/** `merged` with the messages of `sessions` from `before[i]` on (0.23.5: a live tab merges
    only what is new, it sorted every message 12 times a second). The order is mergeByTime's.
    New messages usually come after every merged one: they are appended; otherwise the two
    ordered lists are merged in one pass. Hidden sessions add nothing. */
function mergeMore(merged, sessions, before) {
  const add = [];
  sessions.forEach((s, i) => { if (!s.hidden) for (let n = before[i] || 0; n < s.count; n++) add.push([s.ts[n], i, n]); });
  if (!add.length) return merged;
  add.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  const count = merged.count, need = count + add.length;
  const later = (k, e) => merged.ts[k] > e[0] || (merged.ts[k] === e[0] && (merged.session[k] > e[1] || (merged.session[k] === e[1] && merged.number[k] > e[2])));
  if (!count || !later(count - 1, add[0])) {  // all new ones after the last merged one
    let out = merged;
    if (merged.ts.length < need) {
      const capacity = Math.max(need, merged.ts.length * 2, 1024);
      out = { count, session: new Uint16Array(capacity), number: new Uint32Array(capacity), ts: new Float64Array(capacity) };
      out.session.set(merged.session.subarray(0, count)); out.number.set(merged.number.subarray(0, count)); out.ts.set(merged.ts.subarray(0, count));
    }
    add.forEach(([t, i, n], j) => { out.ts[count + j] = t; out.session[count + j] = i; out.number[count + j] = n; });
    out.count = need;
    return out;
  }
  const capacity = Math.max(need, 1024);
  const out = { count: need, session: new Uint16Array(capacity), number: new Uint32Array(capacity), ts: new Float64Array(capacity) };
  let k = 0, j = 0;
  for (let w = 0; w < need; w++) {
    if (j >= add.length || (k < count && !later(k, add[j]))) { out.ts[w] = merged.ts[k]; out.session[w] = merged.session[k]; out.number[w] = merged.number[k]; k++; }
    else { const [t, i, n] = add[j++]; out.ts[w] = t; out.session[w] = i; out.number[w] = n; }
  }
  return out;
}
/** D-54: how long before the chosen moment a column's message came, pale in its
    card head (`ago` in µs): ms below a second (two sessions at 10 to 100 messages a second are
    ms apart), seconds from one second on ("0.4 s" is shown as "400 ms"). Pure. */
function beforeText(ago) {
  if (!(ago > 0)) return "";
  if (ago < 999500) return `${(ago / 1000).toFixed(ago < 9950 ? 1 : 0)} ms before`;  // not "1000 ms"
  return `${(ago / 1e6).toFixed(ago < 1e7 ? 1 : 0)} s before`;
}

/* docs/KEYS.md: the keys of the session tab that Together has too. */

/** n and N: the next (dir 1) or the previous (dir -1) row of the merged list that is an anomaly
    (a warning, a decoding error or an unmatched message: its session's index status is not
    decoded, 0); -1 when there is none. Hidden sessions are not in the list. Pure. */
function anomalyRow(merged, sessions, from, dir) {
  if (!merged) return -1;
  for (let i = from + dir; i >= 0 && i < merged.count; i += dir) {
    const s = sessions[merged.session[i]];
    if (s && s.status[merged.number[i]] !== 0) return i;
  }
  return -1;
}
/** What g takes in Together (the grammar of the session tab's g, without a message number: a
    row of Together is a message of one of its sessions): a time of day (09:12, 09:12:14,
    09:12:14.250), +N / -N rows from the selected one, +Ns / -Ns seconds. Null: none of them. Pure. */
function parseTogetherGoTo(text) {
  const t = String(text || "").trim();
  let m;
  if ((m = /^([+-])\s*(\d+(?:\.\d+)?)\s*s$/i.exec(t))) return { kind: "seconds", by: (m[1] === "-" ? -1 : 1) * Number(m[2]) };
  if ((m = /^([+-])\s*(\d[\d,]*)$/.exec(t))) return { kind: "rows", by: (m[1] === "-" ? -1 : 1) * Number(m[2].replace(/,/g, "")) };
  if ((m = /^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,3}))?)?$/.exec(t)) && Number(m[1]) < 24 && Number(m[2]) < 60 && Number(m[3] || 0) < 60)
    return { kind: "time", h: Number(m[1]), min: Number(m[2]), s: Number(m[3] || 0), ms: Number((m[4] || "0").padEnd(3, "0")) };
  return null;
}
/** The row that g goes to from row `sel`; -1 when there is none. A time of day is on the day of
    the first row (local time): the first row at or after it; seconds forward: the first row at or
    after the time, back: the last one at or before it (as ← → in the session tab); rows: to the
    first or the last row at most. Pure. */
function goToRow(merged, sel, what) {
  const M = merged;
  if (!what || !M || !M.count) return -1;
  const from = Math.max(0, Math.min(M.count - 1, sel));
  if (what.kind === "rows") return Math.max(0, Math.min(M.count - 1, from + what.by));
  let target;
  if (what.kind === "seconds") { if (!what.by) return from; target = M.ts[from] + what.by * 1e6; }
  else { const d = new Date(M.ts[0] / 1000); d.setHours(what.h, what.min, what.s, what.ms); target = d.getTime() * 1000; }
  let lo = 0, hi = M.count;
  if (what.kind === "seconds" && what.by < 0) {  // the last row at or before the time
    while (lo < hi) { const m = (lo + hi) >> 1; if (M.ts[m] <= target) lo = m + 1; else hi = m; }
    return lo - 1;
  }
  while (lo < hi) { const m = (lo + hi) >> 1; if (M.ts[m] < target) lo = m + 1; else hi = m; }
  return lo < M.count ? lo : -1;
}
/* D-38 point 11: the menu of a row: Open in its session tab (the ↗ of its
   column) and Copy row. Its context is all on the row (VS Code gives it to the command). */
/** Copy row: the time, the session, the message number and its mark, tab separated. Pure. */
function togetherRowText(time, name, n, status) {
  const mark = status === 1 ? "⚠" : status === 2 ? "✗" : status === 3 ? "≠" : "";
  return `${time}\t${name}\t#${n + 1}${mark ? `\t${mark}` : ""}`;
}
/** The data-vscode-context of a row (without Cut, Copy, Paste). Pure. */
function togetherRowContext(session, n, row) { return JSON.stringify({ webviewSection: "row", session, n, row, preventDefaultContextMenuItems: true }); }
/** The data-vscode-context of a field of a column (a row of its tree): the shape
    of the session tab's field context (media/session.js menuContext("field", ...)); `value` as
    the column shows it, `n` the message the column shows. Pure. */
function togetherFieldContext(session, field, value, n) { return JSON.stringify({ webviewSection: "field", session, field, value, n, preventDefaultContextMenuItems: true }); }

/* The fields of a column as a tree, as the message panel of the session tab
   (media/session.js tree()): ⌄ / › on structures and arrays, the values on the right. One fold
   state for all columns: a node folded or unfolded by its path is so in every column, so the
   sessions stay side by side line for line where they have the same fields; a path a session
   does not have is not in its column. */
function isEnumValue(v) { return Boolean(v) && typeof v === "object" && !Array.isArray(v) && "name" in v && "value" in v && Object.keys(v).length === 2; }
/** A value as the session tab shows it (media/session.js valueText). Pure. */
function fieldText(v) { return isEnumValue(v) ? `${v.name} (${v.value})` : typeof v === "string" ? v : JSON.stringify(v); }
/** The fold state of a Together tab: `all` true after Expand all, false after Collapse all, null
    before (the first level open, as in the session tab), and the nodes clicked since (path →
    open). It grows only with clicks: a redraw costs nothing more as time goes on. */
function togetherFold() { return { all: null, toggled: new Map() }; }
function foldOpen(fold, path, depth) { return fold.toggled.has(path) ? fold.toggled.get(path) : fold.all === null ? depth === 0 : fold.all; }
/** Expand all (open true) or Collapse all (false): every node of every column, and the ones that come later. */
function foldAll(fold, open) { fold.all = Boolean(open); fold.toggled.clear(); }
/** A click on a node: it folds or unfolds in every column. */
function foldToggle(fold, path, depth) { fold.toggled.set(path, !foldOpen(fold, path, depth)); }
/** The row of the merged list that is message `n` (time `ts`) of session `k`; -1
    when it is not in it (a hidden session). Binary search by the time. Pure. */
function rowOf(merged, k, n, ts) {
  if (!merged) return -1;
  let lo = 0, hi = merged.count;
  while (lo < hi) { const m = (lo + hi) >> 1; if (merged.ts[m] < ts) lo = m + 1; else hi = m; }
  for (let i = lo; i < merged.count && merged.ts[i] === ts; i++) if (merged.session[i] === k && merged.number[i] === n) return i;
  return -1;
}
/** What the Bytes view of SIRR Details gets of a message: its record without the
    decoded fields (the view draws the bytes, the time, the source and why decoding stopped). Pure. */
function withoutFields(record) { const { fields, partial_fields, ...rest } = record || {}; return rest; }
/** The rows of a column's tree, in order: { path, label, depth, branch, open, value }; the
    children of a folded node are not in it. An enum is a value; an empty array is "[]". Pure. */
function fieldRows(fields, fold, path = "", depth = 0, out = []) {
  if (!fields || typeof fields !== "object") return out;
  const entries = Array.isArray(fields) ? fields.map((v, i) => [`[${i}]`, v, `${path}[${i}]`])
    : Object.entries(fields).filter(([k]) => k !== "_raw").map(([k, v]) => [k, v, path ? `${path}.${k}` : k]);
  for (const [label, v, p] of entries) {
    if (v && typeof v === "object" && !isEnumValue(v) && !(Array.isArray(v) && !v.length)) {
      const open = foldOpen(fold, p, depth);
      out.push({ path: p, label, depth, branch: true, open, value: Array.isArray(v) ? `${v.length} items` : "" });
      if (open) fieldRows(v, fold, p, depth + 1, out);
    } else out.push({ path: p, label, depth, branch: false, open: false, value: fieldText(v) });
  }
  return out;
}

if (typeof module !== "undefined") module.exports = { togetherRowText, togetherRowContext, togetherFieldContext, fieldText, togetherFold, foldOpen, foldAll, foldToggle, fieldRows, rowOf, withoutFields,
  mergeByTime,latestAt, appendIndex, takeSessionIndex, mergeMore, shiftMerged, anomalyRow, parseTogetherGoTo, goToRow, beforeText };

if (typeof acquireVsCodeApi === "function") (function page() {
  const vscode = acquireVsCodeApi();
  const $ = id => document.getElementById(id);
  const ROW = 20, LIVE_MS = 80, COLUMNS_MS = 200, COLORS = ["--vscode-charts-blue", "--vscode-charts-green", "--vscode-charts-purple", "--vscode-charts-orange", "--vscode-charts-red", "--vscode-charts-yellow"];
  const T = { title: "", live: false, sessions: [], merged: null, sel: -1, moment: 0, follow: true, columns: [], loaded: false, fold: togetherFold(),
              bytesWanted: false, bytesSent: "" };
  let callNo = 0;
  const pending = new Map();
  const call = (name, query, as = "json") => { const id = ++callNo; vscode.postMessage({ type: "call", id, name, query, as }); return new Promise((ok, no) => pending.set(id, { ok, no })); };
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const clock = us => { const d = new Date(us / 1000), p = (x, n = 2) => String(x).padStart(n, "0"); return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`; };
  // The colours of the theme, read once; again when VS Code changes the theme.
  let colors = {};
  const color = name => colors[name] || (colors[name] = getComputedStyle(document.body).getPropertyValue(name).trim() || "#888");
  new MutationObserver(() => { colors = {}; barHtml = ""; rowHtml = new Map(); }).observe(document.body, { attributes: true, attributeFilter: ["class", "style"] });
  const parseExact = text => JSON.parse(String(text).replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g, t => t[0] === '"' || /[.eE]/.test(t) || Number.isSafeInteger(Number(t)) ? t : `"${t}"`));
  const toBuffer = raw => raw instanceof ArrayBuffer ? raw : ArrayBuffer.isView(raw) ? raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) : new ArrayBuffer(0);

  window.addEventListener("message", event => {
    const m = event.data || {};
    if (m.type === "reply") { const p = pending.get(m.id); if (!p) return; pending.delete(m.id); if (m.ok) p.ok(m.data); else p.no(new Error(m.error)); return; }
    if (m.type === "lookTimes") { lookTimesOn(Boolean(m.on)); return; }  // Setting sirr.logLookTimes
    if (m.type === "goto") { goTo(String(m.text || "")); return; }  // G (the input box of the extension)
    // The Bytes view of SIRR Details is shown and this tab is the active one (or no more)
    if (m.type === "bytesWanted") { T.bytesWanted = Boolean(m.on); T.bytesSent = ""; sendBytes(); return; }
    if (m.type === "select") { selectMessage(String(m.path), Number(m.n)); return; }  // Show bytes from a menu: that message first
    if (m.type === "focus") { $("list").focus(); return; }  // after p: the keys stay with Together
    if (m.type === "keys") { keysToggle("together"); return; }  // SIRR: Show the keys
    if (m.type === "visible") { if (liveShown(L, Boolean(m.visible)) && (T.sessions.some(s => s.running) || !T.loaded)) want(); return; }
    if (m.type === "open") {
      T.title = m.title; T.live = Boolean(m.live); T.follow = T.live; T.moment = m.moment || 0;
      T.sessions = m.paths.map((path, k) => ({ path, name: path.split("/")[0], k, hidden: false, count: 0, first: null, ts: new Float64Array(0), status: new Uint8Array(0), running: false, shown: null,
                                               epoch: 0, bins: timelineBins() }));
      want();
    }
  });

  /* One request for each look, /api/live for all sessions (media/look.js): the
     new part of each index and, following live, each session's latest message for its column.
     One look at a time; none while the tab is hidden; when shown again, one at once. */
  const L = liveLooker();
  const decoder = new TextDecoder();
  /* The times of the looks (media/look.js), as in the session tab. */
  const LT = lookTimes(), PARTS = ["merge", "draw", "bar", "lanes", "rows", "columns"];
  let longFrames = null;
  function lookTimesOn(on) {
    LT.on = on; LT.since = performance.now(); LT.looks = []; LT.frames = []; LT.cur = LT.last = null;
    if (on && !longFrames) longFrames = timesObserve(LT);
    else if (!on && longFrames) { longFrames.disconnect(); longFrames = null; }
  }
  function lookTimesReport() {
    if (!LT.on || performance.now() - LT.since < LOOK_TIMES_MS) return;
    const line = timesLine(T.title.replace(/ · live$/, ""), LT, performance.now(), PARTS);
    if (line) vscode.postMessage({ type: "lookTimes", line });
  }
  let timer = null, watchdog = null;
  let lookStart = 0;
  function want() {
    clearTimeout(timer);
    if (!liveMay(L, performance.now())) return;
    clearTimeout(watchdog);
    watchdog = setTimeout(want, LOOK_TIMEOUT_MS + 50);
    load(L.no);
  }
  async function load(no) {
    lookStart = performance.now();
    timesBegin(LT);
    try { await look(no); } finally { if (LT.cur) LT.cur = null; lookTimesReport(); }
  }
  async function look(no) {
    const first = !T.loaded;
    // 0.23.4: live, every LIVE_MS (10 times a second); only what is new is read (from=), and a
    // look that finds nothing new draws nothing.
    let changed = first, more = false;
    const sessions = T.sessions, before = sessions.map(s => s.count);
    const sent = sessions.map(s => ({ no, path: s.path, from: s.count, first: s.first }));
    const following = T.live && T.follow;
    let parts;
    try {
      // The drop events and data file ranges it has (not used here): only newer ones come.
      const looks = sessions.map(s => ({ path: s.path, from: s.count, first: s.first, drops: s.drops === undefined ? null : s.drops,
                                         parts: s.parts || 0, ...(following || first ? { message: "last" } : {}) }));
      const answer = await call("live", { looks: JSON.stringify(looks) }, "bytes");
      timesAdd(LT, "request", performance.now() - lookStart);
      parts = liveParts(toBuffer(answer), parseExact, b => decoder.decode(b));
    } catch (error) {
      // No answer (the server is busy or restarts): the next look asks again; the list stays.
      if (no === L.no) { clearTimeout(watchdog); schedule(liveDone(L, no)); }
      return;
    }
    // Another state meanwhile (a session left the tab, an older look): not used.
    if (T.sessions !== sessions || sessions.some((s, i) => !liveFresh(L, sent[i], s.path, s.count, s.first))) {
      if (no === L.no) { clearTimeout(watchdog); schedule(liveDone(L, no)); }
      return;
    }
    const gone = [];
    sessions.forEach((s, i) => {
      const { look: a, index } = parts[i] || { look: { error: "no answer" }, index: new ArrayBuffer(0) };
      // A session that is gone (SIRR removes an empty unmatched session at the end) leaves the tab.
      if (a.error) { gone.push(s); s.reason = a.error; return; }
      const running = Boolean(a.session.running);
      if (running !== s.running) changed = true;
      s.running = running;
      more = more || a.more;
      if (a.to > a.from || a.reset || a.removed) changed = true;
      takeSessionIndex(s, a, index);  // numbered again: from 0 (or moved down by the messages removed)
      if (a.message && !a.message.error) s.shown = { n: a.count - 1, answer: a.message };
    });
    if (gone.length === sessions.length) {
      $("left").innerHTML = `<div class="err">${esc(sessions[0].reason || "no session")}</div>`;
      // 0.23.2: every session is gone (a run that ends without a message leaves none): the tab
      // is not live any more, and VS Code is told so (its title loses "live").
      if (T.live) {
        T.live = false; T.follow = false;
        const badge = $("bar").querySelector(".live"); if (badge) badge.remove();
        vscode.postMessage({ type: "ended" });
      }
      clearTimeout(watchdog); liveDone(L, no);
      return;
    }
    if (gone.length) { changed = true; T.sessions = sessions.filter(s => !gone.includes(s)); T.sessions.forEach((s, k) => { s.k = k; }); }
    clearTimeout(watchdog);
    const atOnce = liveDone(L, no) || more;
    if (!changed || more) { schedule(atOnce); return; }  // nothing new, or the rest of the index first
    // Only what is new is merged; a session gone or begun again, or the first look, merges all.
    // A session whose oldest messages were removed loses them in one pass.
    timed(LT, "merge", () => {
      if (first || gone.length || !T.merged || T.sessions.some(s => s.reset)) { T.sessions.forEach(s => { s.reset = false; s.removed = 0; }); remerge(); }
      else {
        T.sessions.forEach((s, i) => { if (s.removed) { T.merged = shiftMerged(T.merged, s.k, s.removed); before[i] -= s.removed; s.removed = 0; } });
        T.merged = mergeMore(T.merged, T.sessions, before);
      }
    });
    if (T.follow && T.merged.count) T.moment = T.merged.ts[T.merged.count - 1];
    else if (first && !T.moment && T.merged.count) T.moment = T.merged.ts[0];
    T.sel = Math.max(0, latestAt(T.merged.ts, T.merged.count, T.moment));
    T.loaded = true;
    need({ all: true, scroll: first || T.follow ? (T.follow ? "end" : "center") : null });
    timesEnd(LT);
    schedule(atOnce);
  }
  function schedule(atOnce) {
    clearTimeout(timer);
    const running = T.sessions.some(s => s.running);
    if (running) { if (atOnce) want(); else timer = setTimeout(want, Math.max(10, LIVE_MS - (performance.now() - lookStart))); }  // at least 10 Hz
    else if (T.live) { T.live = false; T.follow = false; render(false); vscode.postMessage({ type: "ended" }); }
  }
  function remerge() { T.merged = mergeByTime(T.sessions.map(s => s.hidden ? { count: 0, ts: [] } : s)); }

  /* An answer of a look marks what must be drawn; it is drawn once in the next
     animation frame (frame), sizes read first. An action of the user draws at once (render). */
  let dirty = {}, frameId = 0, drawnTop = -1, listNote = true, columnsTimer = null, columnsAt = -Infinity, barHtml = "";
  const drawn = new Map();
  let rowHtml = new Map();
  function need(what) {
    for (const [k, v] of Object.entries(what)) if (v) dirty[k] = v;
    if (!frameId) frameId = requestAnimationFrame(() => { frameId = 0; frame(); });
  }
  function render(first) { need({ all: true, scroll: first || T.follow ? (T.follow ? "end" : "center") : null }); frame(); }
  function frame() {
    if (frameId) { cancelAnimationFrame(frameId); frameId = 0; }
    const d = dirty; dirty = {};
    if (!T.merged) return;
    if (d.all || d.scroll) timed(LT, "draw", () => {
      const list = $("list"), cv = /** @type {HTMLCanvasElement} */ ($("tl"));
      const height = list.clientHeight || 400, W = cv.clientWidth, H = cv.clientHeight;
      timed(LT, "bar", drawBar);
      const geo = listGeometry(T.merged.count, ROW, height), spacer = $("spacer");
      if (spacer.style.height !== `${geo.spacer}px`) spacer.style.height = `${geo.spacer}px`;
      let top = list.scrollTop;
      if (d.scroll) {
        const target = scrollTarget(d.scroll, geo, top, height);
        if (target !== null && Math.abs(target - top) >= 1) { list.scrollTop = target; top = list.scrollTop; }
      }
      timed(LT, "rows", () => drawRows(geo, top, height));
      timed(LT, "lanes", () => drawLanes(W, H));
    });
    // Following live, the columns (every field of each session's latest message) are drawn at
    // most every COLUMNS_MS; the latest messages are shown at most so late.
    const wait = T.live && T.follow && !d.columnsNow ? COLUMNS_MS - (performance.now() - columnsAt) : 0;
    if (wait > 0) { if (!columnsTimer) columnsTimer = setTimeout(() => { columnsTimer = null; need({ columnsNow: true }); }, wait); }
    else { columnsAt = performance.now(); timed(LT, "columns", drawColumns); }
  }
  function drawBar() {
    const html = `${T.live ? '<span class="live">● LIVE</span>' : ""}<span class="name">${esc(T.title)}</span>
      ${T.sessions.map(s => `<button class="chip" data-a="hide" data-v="${s.k}" aria-pressed="${!s.hidden}" title="Hide or show ${esc(s.name)}"><i style="background:${color(COLORS[s.k % COLORS.length])}"></i>${esc(s.name)} ${s.count.toLocaleString("en-US")}</button>`).join("")}
      <span class="sp"></span>${T.live && !T.follow ? '<button class="chip" data-a="follow">↓ latest</button>' : ""}<span class="mut">a name hides or shows it · a click: that moment side by side</span>`;
    if (html !== barHtml) { barHtml = html; $("bar").innerHTML = html; }
  }
  function scrollTarget(where, geo, top, height) {
    if (where === "end") return Math.max(0, geo.spacer - height);
    const y = T.sel * ROW, seen = geo.at(top);
    if (where === "center") return geo.scroll(y - height / 2);
    if (y < seen) return geo.scroll(y);
    if (y + ROW > seen + height) return geo.scroll(y + ROW - height);
    return null;
  }
  /** The lanes: the marks of each session from its time bins (timelineOn), counted on. */
  function drawLanes(W, H) {
    const cv = /** @type {HTMLCanvasElement} */ ($("tl")), dpr = window.devicePixelRatio || 1;
    if (W === undefined) { W = cv.clientWidth; H = cv.clientHeight; }
    const w = Math.max(1, Math.round(W * dpr)), h = Math.max(1, Math.round(H * dpr));
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    const g = cv.getContext("2d"); if (!g) return; g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    const shown = T.sessions.filter(s => !s.hidden && s.count);
    if (!shown.length) return;
    const start = Math.min(...shown.map(s => s.ts[0])), end = Math.max(...shown.map(s => s.ts[s.count - 1])), span = Math.max(1, end - start);
    const lane = (H - 4) / T.sessions.length, X = t => 1 + (t - start) / span * (W - 3);
    const marks = { 1: color("--warn"), 2: color("--err"), 3: color("--unm") };
    T.sessions.forEach(s => {
      const y = 2 + s.k * lane;
      g.fillStyle = color(COLORS[s.k % COLORS.length]); g.globalAlpha = s.hidden ? 0.04 : 0.14; g.fillRect(0, y, W, lane - 2); g.globalAlpha = 1;
      if (s.hidden || !s.count) return;
      const B = timelineOn(s.bins, s.ts, s.status, s.count, s.epoch || 0);
      const used = Math.min(TL_BINS, Math.floor((s.ts[s.count - 1] - B.start) / B.width) + 1), step = B.width / span * (W - 3);
      for (const k of [1, 3, 2]) {
        g.fillStyle = marks[k];
        const counts = B.kinds.subarray(k * TL_BINS, k * TL_BINS + used);
        for (let b = 0; b < used; b++) if (counts[b]) g.fillRect(Math.floor(X(B.start + b * B.width)), y, Math.max(2, step), lane - 2);
      }
    });
    g.fillStyle = color("--vscode-foreground"); g.fillRect(Math.floor(X(T.moment)), 0, 2, H);
    cv.dataset.start = String(start); cv.dataset.span = String(span);
  }
  /** The rows in view; only those that changed are written (rowsInto). */
  function drawRows(geo, top, height) {
    const list = $("list"), M = T.merged; if (!M) return;
    height = height || list.clientHeight || 400;
    geo = geo || listGeometry(M.count, ROW, height);
    top = top === undefined ? list.scrollTop : top;
    drawnTop = top;
    const seen = geo.at(top);
    const first = Math.max(0, Math.floor(seen / ROW) - 10), last = Math.min(M.count, Math.ceil((seen + height) / ROW) + 10);
    const rows = [], made = new Map();
    for (let i = first; i < last; i++) {
      const s = T.sessions[M.session[i]], n = M.number[i], st = s.status[n], sel = i === T.sel, old = rowHtml.get(i);
      // The html of a row is made again only when what it shows changed.
      let html = old && old.s === s && old.n === n && old.st === st && old.sel === sel && old.ts === M.ts[i] ? old.html : null;
      if (html === null) {
        const mark = st === 1 ? '<span class="mk w">⚠</span>' : st === 2 ? '<span class="mk e">✗</span>' : st === 3 ? '<span class="mk u">≠</span>' : "<span></span>";
        const ctx = togetherRowContext(s.path, n, togetherRowText(clock(M.ts[i]), s.name, n, st));
        // D-54: the session's colour only as a dot before its name
        html = `<div class="row trow ${sel ? "sel" : ""}" data-i="${i}" data-vscode-context="${esc(ctx)}"><span class="t">${clock(M.ts[i])}</span><span class="sn"><i class="dot" style="background:${color(COLORS[s.k % COLORS.length])}"></i>${esc(s.name)}</span><span>#${(n + 1).toLocaleString("en-US")}</span>${mark}</div>`;
      }
      made.set(i, { s, n, st, sel, ts: M.ts[i], html });
      rows.push([i, Math.round(top + i * ROW - seen), html]);
    }
    rowHtml = made;
    if (LT.on && T.live && T.follow && last > first) timesSet(LT, "age", Date.now() - M.ts[last - 1] / 1000);  // drawn in this frame: painted at its end
    const spacer = $("spacer");
    if (!rows.length) { drawn.clear(); listNote = true; spacer.innerHTML = `<div class="empty">${T.live ? "No message yet." : "No message."}</div>`; return; }
    if (listNote) { spacer.textContent = ""; listNote = false; drawn.clear(); }
    rowsInto(spacer, drawn, rows);
  }
  function scrollTo(where) { need({ scroll: where }); frame(); }
  let columnsNo = 0;
  async function drawColumns() {
    const my = ++columnsNo;
    const shown = T.sessions.filter(s => !s.hidden);
    $("cols").style.gridTemplateColumns = `repeat(${Math.max(1, shown.length)}, minmax(0, 1fr))`;
    const parts = await Promise.all(shown.map(async s => {
      const n = latestAt(s.ts, s.count, T.moment);
      // D-54: each column a card; the session's colour only as the dot in its head
      const dot = `<i class="dot" style="background:${color(COLORS[s.k % COLORS.length])}"></i>`;
      if (n < 0) return `<div class="col"><div class="chead">${dot}<b>${esc(s.name)}</b></div><div class="note">no message yet at this moment</div></div>`;
      // The message of the look (following live), or the one shown before: not asked again.
      let answer = s.shown && s.shown.n === n ? s.shown.answer : null;
      if (!answer) {
        try { answer = parseExact(await call("message", { path: s.path, n }, "text")); s.shown = { n, answer }; } catch (e) { /* gone */ }
      }
      const r = (answer && answer.record) || {}, fields = r.fields || r.partial_fields;
      const warned = (r.warnings || []).map(w => String(w.field));
      const ago = T.moment - s.ts[n];
      // The header has the menu of the message (as its row); each field its own.
      const head = togetherRowContext(s.path, n, togetherRowText(clock(s.ts[n]), s.name, n, s.status[n]));
      const rows = fieldRows(fields, T.fold).map(f => {
        // a warned field, or a folded node with one in it
        const bad = warned.includes(f.path) || (f.branch && !f.open && warned.some(w => w.startsWith(`${f.path}.`) || w.startsWith(`${f.path}[`)));
        return `<div class="f ${bad ? "bad" : ""}" style="padding-left:${8 + f.depth * 14}px"${f.branch ? ` data-branch="${esc(f.path)}" data-depth="${f.depth}"` : ""} title="${esc(f.path)}" data-vscode-context="${esc(togetherFieldContext(s.path, f.path, f.value, n))}"><span class="tw">${f.branch ? (f.open ? "⌄" : "›") : ""}</span><span class="k">${esc(f.label)}</span><span class="v${f.branch ? " mut" : ""}">${esc(f.value)}</span></div>`;
      });
      return `<div class="col"><div class="chead" data-vscode-context="${esc(head)}">${dot}<b>${esc(s.name)}</b><span class="no">#${(n + 1).toLocaleString("en-US")}</span><span class="tp">${clock(s.ts[n])}</span>${ago > 0 ? `<span class="ago" title="${beforeText(ago)} the chosen moment">${beforeText(ago)}</span>` : ""}
        <button class="ib open" data-a="openIn" data-v="${s.k}:${n}" title="Open this message in its session tab">↗</button></div>
        ${r.error ? `<div class="alert e">✗ ${esc(r.error.kind)}: ${esc(r.error.message)}</div>` : ""}${(r.warnings || []).map(w => `<div class="alert w">⚠ ${esc(w.field)}: ${esc(w.message)}</div>`).join("")}
        <div class="cbody" data-k="${s.k}">${rows.join("")}</div></div>`;
    }));
    if (my !== columnsNo) return;
    timed(LT, "columns", () => {
      // Each column keeps where it is scrolled to (live, it is drawn again every COLUMNS_MS)
      const cols = $("cols"), tops = new Map();
      cols.querySelectorAll(".cbody").forEach(b => { if (b.scrollTop) tops.set(b.getAttribute("data-k"), b.scrollTop); });
      cols.innerHTML = parts.join("");
      if (tops.size) cols.querySelectorAll(".cbody").forEach(b => { const top = tops.get(b.getAttribute("data-k")); if (top) b.scrollTop = top; });
    });
    sendBytes();
  }
  /* Show bytes (p), as in the session tab. While the Bytes view of SIRR Details is
     shown and this tab is the active one, the page sends the selected message (the selected row:
     its session and number) as the session tab does (media/session.js sendBytes): the message its
     column has (no request of its own then), each message once. */
  async function sendBytes() {
    if (!T.bytesWanted) return;
    const M = T.merged, i = M && T.sel >= 0 && T.sel < M.count ? T.sel : -1;
    const s = i >= 0 ? T.sessions[M.session[i]] : T.sessions[0], n = i >= 0 ? M.number[i] : -1;
    if (!s) return;
    const key = `${s.path}#${n}#${s.epoch || 0}`;
    if (T.bytesSent === key) return;
    T.bytesSent = key;
    if (n < 0) { vscode.postMessage({ type: "message", path: s.path, n: -1 }); return; }
    let answer = s.shown && s.shown.n === n ? s.shown.answer : null;
    if (!answer) { try { answer = parseExact(await call("message", { path: s.path, n }, "text")); } catch (e) { T.bytesSent = ""; return; } }
    if (T.bytesSent !== key || !T.bytesWanted) return;  // another message selected meanwhile
    vscode.postMessage({ type: "message", path: s.path, n, record: withoutFields(answer.record) });
  }
  /** Show bytes from the menu of a row, a column's header or a field: that message is selected first. */
  function selectMessage(path, n) {
    const s = T.sessions.find(x => x.path === path); if (!s || !(n >= 0) || n >= s.count) return;
    const i = rowOf(T.merged, s.k, n, s.ts[n]);
    if (i >= 0 && i !== T.sel) choose(i);
  }
  /** The columns again at once (a node folded or unfolded, Expand all, Collapse all). */
  function columnsNow() { columnsAt = performance.now(); timed(LT, "columns", drawColumns); }
  function choose(i, how = "near") {
    const M = T.merged; if (!M || i < 0 || i >= M.count) return;
    T.sel = i; T.moment = M.ts[i];
    if (T.live && T.follow && i < M.count - 1) T.follow = false;
    render(false); scrollTo(how);
  }

  document.addEventListener("click", event => {
    const t = /** @type {HTMLElement} */ (event.target), a = t.closest("[data-a]");
    if (a) {
      const act = a.getAttribute("data-a"), v = a.getAttribute("data-v") || "";
      if (act === "hide") { const s = T.sessions[Number(v)]; s.hidden = !s.hidden; remerge(); T.sel = Math.max(0, latestAt(T.merged.ts, T.merged.count, T.moment)); render(false); }
      else if (act === "follow") { T.follow = true; want(); }
      else if (act === "openIn") { const [k, n] = v.split(":").map(Number); vscode.postMessage({ type: "openIn", path: T.sessions[k].path, n }); }
      else if (act === "expand") { foldAll(T.fold, true); columnsNow(); } else if (act === "collapse") { foldAll(T.fold, false); columnsNow(); }
      return;
    }
    // A node of a column's tree folds or unfolds in every column
    const br = t.closest("[data-branch]");
    if (br) { foldToggle(T.fold, br.getAttribute("data-branch") || "", Number(br.getAttribute("data-depth"))); columnsNow(); return; }
    const row = t.closest(".trow"); if (row) { choose(Number(row.getAttribute("data-i"))); $("list").focus(); }
  });
  $("tl").addEventListener("click", event => {
    const cv = $("tl"), r = cv.getBoundingClientRect();
    const ts = Number(cv.dataset.start) + (event.clientX - r.left - 1) / Math.max(1, r.width - 3) * Number(cv.dataset.span);
    const i = Math.max(0, latestAt(T.merged.ts, T.merged.count, ts)); choose(i, "center");
  });
  // A right-click on a row selects it, as a click; no menu on the timeline and the chips.
  // A column's header and its fields carry their context (read by VS Code at the
  // right-click, so a live column drawn again meanwhile still gives the field right-clicked).
  document.addEventListener("contextmenu", event => {
    const t = /** @type {HTMLElement} */ (event.target);
    if (t.closest("#tl, #bar")) { event.preventDefault(); return; }
    const row = t.closest(".trow"); if (row) choose(Number(row.getAttribute("data-i")));
  });
  $("list").addEventListener("scroll", () => {
    const list = $("list");
    if (Math.abs(list.scrollTop - drawnTop) < 1) return;  // a frame's own scroll: drawn
    drawRows();
    // As the session tab: scrolled up from the end while following live, the list stays where the
    // user is (before, the next messages took it back to the end); "↓ latest" or End follows again.
    if (T.live && T.follow && list.scrollTop + list.clientHeight < list.scrollHeight - 2 * ROW) { T.follow = false; drawBar(); }
  });
  window.addEventListener("resize", () => need({ all: true }));
  /** g: a time of day, +N / -N rows or +Ns / -Ns seconds (parseTogetherGoTo). */
  function goTo(text) {
    const i = goToRow(T.merged, T.sel, parseTogetherGoTo(text));
    if (i < 0) { vscode.postMessage({ type: "info", text: `No message ${text.trim()} in Together.` }); return; }
    choose(i, "center");
  }
  // The keys of docs/KEYS.md that Together has: one meaning each, the same as in the session tab.
  document.addEventListener("keydown", event => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (keysKey(event)) return;  // the keys guide is open: ? and Esc close it (media/look.js)
    const k = event.key.length === 1 ? event.key.toLowerCase() : event.key, back = event.shiftKey;
    const M = T.merged, page = Math.max(1, Math.floor(($("list").clientHeight || 400) / ROW) - 1);
    if (k === "ArrowDown" || k === "ArrowUp") { event.preventDefault(); choose(T.sel + (k === "ArrowDown" ? 1 : -1)); }
    else if (k === "PageDown" || k === "PageUp") {  // A page, to the first or the last row at most
      event.preventDefault(); if (M && M.count) choose(Math.max(0, Math.min(M.count - 1, T.sel + (k === "PageDown" ? page : -page))));
    }
    else if (k === "End") { event.preventDefault(); if (T.live) { T.follow = true; want(); } else choose(T.merged.count - 1); }
    else if (k === "Home") { event.preventDefault(); choose(0); }
    else if (k === "n") {  // N and N (Shift+n), the next and the previous anomaly
      event.preventDefault();
      const i = anomalyRow(M, T.sessions, Math.max(0, T.sel), back ? -1 : 1);
      if (i < 0) vscode.postMessage({ type: "info", text: back ? "No anomaly before this message." : "No anomaly after this message." });
      else choose(i, "center");
    }
    else if (k === "g") { event.preventDefault(); if (M && M.count) vscode.postMessage({ type: "goTo" }); }
    else if (k === "p") {  // P, the bytes of the selected row's message
      event.preventDefault();
      const i = M && T.sel >= 0 && T.sel < M.count ? T.sel : -1;
      vscode.postMessage(i >= 0 ? { type: "showBytes", session: T.sessions[M.session[i]].path, n: M.number[i] } : { type: "showBytes" });
    }
    else if (k === "e") { event.preventDefault(); foldAll(T.fold, true); columnsNow(); }  // E and c, as in the session tab
    else if (k === "c") { event.preventDefault(); foldAll(T.fold, false); columnsNow(); }
    else if (k === "?") { event.preventDefault(); keysToggle("together"); }  // the keys guide
  });
  vscode.postMessage({ type: "ready" });
})();
