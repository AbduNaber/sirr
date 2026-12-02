// @ts-check
/* The session tab of SIRR for VS Code (D-34): a webview page. It asks the
   control API through the extension ("call"); it never sees the server's address or its secret.
   Header and filters, a timeline, a virtualized message list whose rows say what changed,
   and a column with Rule hits and the selected message. Live sessions grow while they are
   recorded: the list follows the latest message until the user clicks one.

   The pure functions at the top are tested in JavaScriptCore (tests/test_vscode_extension.py). */
"use strict";

/* ------------------------------------------------------------------ pure ---- */

const ROW = 20, BLOCK = 100, LIVE_MS = 80;
// Following live, VS Code is told the state at most every STATE_MS, and the
// message panel is drawn at most every MESSAGE_MS (the latest message is shown at most so late).
const STATE_MS = 250, MESSAGE_MS = 200;
// While recording, whether the rules file changed is asked at most this often when the looks do not say it.
const RULES_ASK_MS = 15000;
const DECODED = 0, WARNING = 1, ERROR = 2, UNMATCHED = 3;

/** The columns of /api/index (13 bytes a message: float64 µs, uint32 length, uint8 status). */
function indexColumns(buffer, summaryCount) {
  const rows = Math.floor(buffer.byteLength / 13);
  const count = Math.min(summaryCount, rows);
  return { count, ts: new Float64Array(buffer, 0, count), length: new Uint32Array(buffer, 8 * rows, count),
           status: new Uint8Array(buffer, 12 * rows, count) };
}

/** Adds the index columns of `buffer` (messages from S.count on, `wanted` of them at most) to
    S's columns. They grow by doubling, so each look reads and copies only what is new; only
    S.count of them count. Pure but for S. */
function appendColumns(S, buffer, wanted) {
  const add = indexColumns(buffer, Math.max(0, wanted));
  const need = S.count + add.count;
  if (S.ts.length < need) {
    const capacity = Math.max(need, S.ts.length * 2, 1024);
    const grow = (Type, old) => { const array = new Type(capacity); array.set(old.subarray(0, S.count)); return array; };
    S.ts = grow(Float64Array, S.ts); S.length = grow(Uint32Array, S.length); S.status = grow(Uint8Array, S.status);
  }
  S.ts.set(add.ts, S.count); S.length.set(add.length, S.count); S.status.set(add.status, S.count);
  S.count = need;
}

/** The index part of a look's answer `a` (/api/live) into S's columns: from 0
    when the messages were numbered again (a.reset) or when the tab has none; else what is new.
    Pure but for S. */
function takeIndex(S, a, index) {
  if (a.reset) S.count = 0;
  if (a.reset || a.from === 0) S.epoch = (S.epoch || 0) + 1;  // What counts on starts again
  if (a.from === 0) Object.assign(S, indexColumns(index, a.to - a.from));
  else appendColumns(S, index, a.to - a.from);
  S.first = a.first;
}

/** JSON whose integers beyond 2^53 stay exact (as strings). */
function parseExactJson(text) {
  return JSON.parse(String(text).replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,
    t => t[0] === '"' || /[.eE]/.test(t) || Number.isSafeInteger(Number(t)) ? t : `"${t}"`));
}

/** The messages a filter shows: null for all; otherwise their numbers, in order. The messages
    of a rule come in order (a typed array): those of the messages known are a part of it. */
function visibleOf(status, count, mode, kinds, ruleMessages, delta) {
  if (ruleMessages) {
    const sorted = ArrayBuffer.isView(ruleMessages) ? ruleMessages : Uint32Array.from(ruleMessages).sort();
    return sorted.subarray(0, lowerBound(sorted, count));
  }
  if (mode === "all") return null;
  const out = [];
  for (let n = 0; n < count; n++) if ((status[n] !== DECODED && kinds[status[n]]) || (delta && delta.has(n))) out.push(n);
  return Uint32Array.from(out);
}

/** The messages the Anomalies filter shows, counted on in `V` (visibleState): only
    the messages new since the last call are looked at; all again when the kinds shown, the marks
    (`delta` and its `version`: numbers added to the Set) or `epoch` (a reset) changed. Equal to visibleOf. Pure but for V. */
function visibleState() { return { epoch: null, key: "", delta: null, version: 0, list: new Uint32Array(0), n: 0, upto: 0 }; }
function visibleOn(V, status, count, epoch, mode, kinds, ruleMessages, delta, version = 0) {
  if (ruleMessages || mode === "all") return visibleOf(status, count, mode, kinds, ruleMessages, delta);
  const key = `${Boolean(kinds[1])}${Boolean(kinds[2])}${Boolean(kinds[3])}`;
  if (V.epoch !== epoch || V.key !== key || V.delta !== delta || V.version !== version || count < V.upto) {
    V.epoch = epoch; V.key = key; V.delta = delta; V.version = version; V.n = 0; V.upto = 0;
  }
  if (V.list.length < V.n + count - V.upto) {
    const list = new Uint32Array(Math.max(V.n + count - V.upto, V.list.length * 2, 1024)); list.set(V.list.subarray(0, V.n)); V.list = list;
  }
  for (let n = V.upto; n < count; n++) if ((status[n] !== DECODED && kinds[status[n]]) || (delta && delta.has(n))) V.list[V.n++] = n;
  V.upto = count;
  return V.list.subarray(0, V.n);
}
/** The counts of the statuses of the first `count` messages, counted on in `t`
    from the last call; all again when `epoch` changed (a reset) or there are fewer. Pure but for t. */
function tally() { return { epoch: null, n: 0, 1: 0, 2: 0, 3: 0 }; }
function tallyOn(t, status, count, epoch) {
  if (t.epoch !== epoch || count < t.n) { t.epoch = epoch; t.n = 0; t[1] = t[2] = t[3] = 0; }
  for (let n = t.n; n < count; n++) { const s = status[n]; if (s > 0 && s < 4) t[s]++; }
  t.n = count;
  return t;
}

/** The row text of a message (from /api/rows): [css class, mark, text]. */
function rowSummary(status, row) {
  if (status === WARNING) return ["w", "⚠", row ? `${row.w || "warning"}${row.wn > 1 ? `  (+${row.wn - 1})` : ""}` : ""];
  if (status === ERROR) return ["e", "✗", row ? row.e || "decoding error" : ""];
  if (status === UNMATCHED) return ["u", "≠", "another message type (unmatched)"];
  if (!row) return ["", "", ""];
  if (row.first) return ["", "", "the first message"];
  if (!row.cn) return ["", "", ""];
  return ["", "", row.c.join(", ") + (row.cn > row.c.length ? `  +${row.cn - row.c.length}` : "")];
}

/** Local time of day of a time in µs: 09:12:14.840. */
function timeText(us) {
  const d = new Date(us / 1000), p = (x, n = 2) => String(x).padStart(n, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

/** The leaves of decoded fields by path ("a.b[0].c"); an enum is one leaf. */
function leaves(fields, prefix = "", out = {}) {
  if (fields === null || fields === undefined) return out;
  if (isEnum(fields) || typeof fields !== "object") { out[prefix] = fields; return out; }
  if (Array.isArray(fields)) { fields.forEach((v, i) => leaves(v, `${prefix}[${i}]`, out)); if (!fields.length) out[prefix] = "[]"; return out; }
  for (const [k, v] of Object.entries(fields)) if (k !== "_raw") leaves(v, prefix ? `${prefix}.${k}` : k, out);
  return out;
}
function isEnum(v) { return v && typeof v === "object" && !Array.isArray(v) && "name" in v && "value" in v && Object.keys(v).length === 2; }
function valueText(v) {
  if (isEnum(v)) return `${v.name} (${v.value})`;
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

/** Two messages compared (Ctrl+click a row, ⇄): the leaves of the selected message `now` that
    differ from the compared message `ref` (or that it has not), and the paths only `ref` has. */
function compareLeaves(now, ref) {
  let differ = 0; const only = [];
  for (const [p, v] of Object.entries(now)) if (!(p in ref) || JSON.stringify(ref[p]) !== JSON.stringify(v)) differ++;
  for (const p of Object.keys(ref)) if (!(p in now)) only.push(p);
  return { differ, only };
}
/** The time from the compared message to the selected one: "+1.250 s", "-0.004 s". */
function compareTime(us) { const s = us / 1e6; return `${s < 0 ? "-" : "+"}${Math.abs(s).toFixed(3)} s`; }

/** The next message to stop at from ``from`` in direction ``dir``: an anomaly of a kind shown. */
function nextAnomaly(status, count, from, dir, kinds, visible, delta) {
  if (visible) {
    let i = lowerBound(visible, from);
    if (dir > 0) { if (i < visible.length && visible[i] === from) i++; return i < visible.length ? visible[i] : -1; }
    return i - 1 >= 0 ? visible[i - 1] : -1;
  }
  for (let n = from + dir; n >= 0 && n < count; n += dir) if ((status[n] !== DECODED && kinds[status[n]]) || (delta && delta.has(n))) return n;
  return -1;
}
/* The messages of a rule come in pages of /api/rule-hits (rule= or field= and when=).
   A store keeps at most `limit` of them (RULE_LIMIT): the LATEST ones. It is filled from the end
   (last=1, to=: pages before what it has, addLatest) until the limit or the first message, then
   it follows the session (from=: pages after what it has, addPage); over the limit the oldest go.
   Every message of the rule from `from` to `to` is in the store. Pure. */
const RULE_LIMIT = 1000000;
function ruleStore(key, limit = RULE_LIMIT) { return { key, limit, list: new Uint32Array(0), n: 0, from: null, to: 0, count: 0, messageCount: 0, done: false }; }
function addLatest(store, page) {
  const first = store.n ? store.list[0] : Infinity, room = store.limit - store.n;
  const older = (page.messages || []).filter(n => n < first), taken = older.slice(Math.max(0, older.length - room));
  const list = new Uint32Array(Math.max(store.n + taken.length, Math.min(store.limit, store.list.length * 2), 256));
  list.set(taken, 0); list.set(store.list.subarray(0, store.n), taken.length);
  store.list = list; store.n += taken.length;
  if (store.from === null) { store.to = page.to; store.done = page.to >= page.total; }
  store.from = taken.length < older.length ? (store.n ? store.list[0] : page.to) : page.from;  // over the limit: from the first kept
  store.count = page.count; store.messageCount = page.messageCount;
  return store;
}
function addPage(store, page) {
  const numbers = page.messages || [];
  if (store.list.length < store.n + numbers.length) {
    const grown = new Uint32Array(Math.max(store.n + numbers.length, Math.min(store.list.length * 2, store.limit + numbers.length), 256));
    grown.set(store.list.subarray(0, store.n)); store.list = grown;
  }
  for (const n of numbers) if (!store.n || n > store.list[store.n - 1]) store.list[store.n++] = n;
  if (store.n > store.limit) {  // the oldest go
    store.list.copyWithin(0, store.n - store.limit, store.n); store.n = store.limit; store.from = store.list[0];
  }
  if (store.from === null) store.from = page.from;
  store.to = Math.max(store.to, page.to); store.count = page.count; store.messageCount = page.messageCount;
  store.done = page.to >= page.total;
  return store;
}
/** What the tab says when a rule has more messages than it keeps (empty when it has all). */
function ruleNote(store) {
  if (!store || store.from === null || store.n >= store.messageCount) return "";
  return `the latest ${store.n.toLocaleString("en-US")} of ${store.messageCount.toLocaleString("en-US")} messages of this rule`;
}
/** The messages of a field's changes that count as anomalies (As anomalies): at most `limit`, the latest. */
function deltaOf(arg, limit = RULE_LIMIT) {
  if (!arg) return null;
  const changed = arg.changed || [], kept = changed.length > limit ? changed.slice(changed.length - limit) : changed;
  const list = Uint32Array.from(kept).sort();
  return { field: arg.field, set: new Set(list), list, last: list.length ? list[list.length - 1] : null, total: Math.max(arg.total || 0, list.length),
           id: {}, version: 0 };
}
/** The Field panel sends only the numbers after the last it sent (`after`); they are
    added to the marks `old` (at most `limit`, the latest). Without `after`: all numbers (deltaOf).
    The caller checks that `after` is the last number of `old` (else it asks for all again). */
function deltaMore(old, arg, limit = RULE_LIMIT) {
  if (!arg || arg.after === undefined || arg.after === null || !old || old.field !== arg.field) return deltaOf(arg, limit);
  const fresh = Uint32Array.from((arg.changed || []).filter(n => n > arg.after)).sort();
  let list = old.list, set = old.set;
  if (fresh.length) {
    list = new Uint32Array(old.list.length + fresh.length); list.set(old.list); list.set(fresh, old.list.length);
    for (const n of fresh) set.add(n);
    if (list.length > limit) { const gone = list.length - limit; for (let i = 0; i < gone; i++) set.delete(list[i]); list = list.slice(gone); }
  }
  return { field: old.field, set, list, last: list.length ? list[list.length - 1] : null, total: Math.max(arg.total || 0, list.length),
           id: old.id, version: old.version + (fresh.length ? 1 : 0) };
}
/** The query of a rule chosen: one rule of the Rule hits list, or a section of a rules file (its
    CodeLens); or a field and a value (the value filter). */
function ruleQuery(sel) {
  if (isValueFilter(sel)) return { field: sel.field, value: sel.value };
  return sel.rule !== undefined ? { rule: sel.rule } : { field: sel.field, when: sel.when || "" };
}
/* D-38 point 11: the value filter, "Show only messages with this value": the
   messages in which a field (the path clicked, samples[1].kind) has the value of the message
   shown (its JSON text as the server wrote it: 64-bit numbers exact), from pages of
   /api/value-matches, kept as a rule's (ruleStore). It is the one place for a filter: it takes
   the rule chip and Esc, so one filter is on at a time (S.rule is the chip's text, S.ruleSel
   says which filter). Pure. */
function isValueFilter(sel) { return Boolean(sel && sel.value !== undefined); }
/** The request of the filter's pages, and its name in a look (/api/live). */
function filterRequest(sel) { return isValueFilter(sel) ? "value-matches" : "rule-hits"; }
function filterLook(sel) { return isValueFilter(sel) ? "value" : "rule"; }
/** The chip of the filter on: "rule: … ✕", or "status.mode = fault ✕". */
function filterChip(label, sel) { return isValueFilter(sel) ? `${label} ✕` : `rule: ${label} ✕`; }
/** What the tab says about a value filter's messages: how many; the latest it keeps of more (as
    ruleNote; also when the server keeps only the latest, VALUE_RUNS); nothing before the first page. */
function valueNote(store) {
  if (!store || store.from === null) return "";
  const all = store.messageCount.toLocaleString("en-US");
  if (store.n < store.messageCount) return `the latest ${store.n.toLocaleString("en-US")} of ${all} messages with this value`;
  return `${all} message${store.messageCount === 1 ? "" : "s"}`;
}
/** The note next to the chip of the filter on. */
function filterNote(store, sel) { return isValueFilter(sel) ? valueNote(store) : ruleNote(store); }
function lowerBound(arr, value) { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m] < value) lo = m + 1; else hi = m; } return lo; }
/** The message to select when the list shown changes (a filter: All ↔ Anomalies, a rule, its ✕,
    Changes as anomalies; a rule's messages arriving): `visible` the new list (sorted; null: every
    message), `selected` the selected message, `follow` the tab follows the live session, `count`
    the messages. Following: the latest message of the list (it keeps following). Else the selected
    one when the list has it, otherwise the nearest one: the last at or before it, or, with none
    before, the first after it; the user stays where they were in time (never "the first of the
    list"). An empty list keeps the selection. Pure. */
function filterSelection(visible, selected, follow, count) {
  if (!visible) return follow && count > 0 ? count - 1 : selected;
  if (!visible.length) return selected;
  if (follow) return visible[visible.length - 1];
  if (selected < 0) return visible[0];
  const i = lowerBound(visible, selected);
  if (i < visible.length && visible[i] === selected) return selected;
  return i > 0 ? visible[i - 1] : visible[0];
}
function nearestTs(ts, count, value) {
  if (!count) return -1;
  let lo = 0, hi = count - 1;
  while (lo < hi) { const m = (lo + hi) >> 1; if (ts[m] < value) lo = m + 1; else hi = m; }
  if (lo > 0 && value - ts[lo - 1] <= ts[lo] - value) lo--;
  return lo;
}
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* D-38 point 6: the jump keys. Pure. */

/** The message a time jump of `delta` µs from message `from` selects: forward, the first message
    at or after the target time; back, the last one at or before it (by the receive times `ts`,
    in order). With `visible` (a filter's ordered numbers) only one of them; -1 when there is none. */
function timeTarget(ts, count, from, delta, visible) {
  if (!(from >= 0 && from < count) || !delta) return -1;
  const target = ts[from] + delta;
  let lo = 0, hi = count;
  if (delta > 0) { while (lo < hi) { const m = (lo + hi) >> 1; if (ts[m] < target) lo = m + 1; else hi = m; } }
  else { while (lo < hi) { const m = (lo + hi) >> 1; if (ts[m] <= target) lo = m + 1; else hi = m; } lo--; }
  const n = lo >= 0 && lo < count ? lo : -1;
  if (n < 0 || !visible) return n;
  if (delta > 0) { const i = lowerBound(visible, n); return i < visible.length ? visible[i] : -1; }
  const i = lowerBound(visible, n + 1) - 1;
  return i >= 0 ? visible[i] : -1;
}

/** The places a jump left (message numbers, the latest last), at most PLACES; Backspace goes back. */
const PLACES = 20;
function placesPush(places, n, limit = PLACES) {
  if (!(n >= 0) || places[places.length - 1] === n) return places;
  places.push(n);
  if (places.length > limit) places.splice(0, places.length - limit);
  return places;
}
/** The place to go back to from message `current` (taken from the list); -1 when there is none. */
function placesBack(places, current, count) {
  while (places.length) { const n = places.pop(); if (n !== current && n < count) return n; }
  return -1;
}
/** The places without the first `removed` messages (a removal for the disk limit). */
function placesShift(places, removed) { return places.map(n => n - removed).filter(n => n >= 0); }

/** The next (dir 1) or previous (dir -1) change of a field from message `from`, out of a page of
    /api/chart-changes kept by the tab ({field, first, from, to, count, list}: every change of the
    messages from..to-1 is in `list`). -1: there is none (up to `count`, the messages the tab has);
    undefined: the page does not say (another field or numbering, or outside it): ask the server. */
function changeNear(page, field, first, from, dir, count) {
  if (!page || page.field !== field || page.first !== first) return undefined;
  const list = page.list;
  if (dir > 0) {
    const start = from + 1;
    if (start < page.from) return undefined;
    if (start < page.to) { const i = lowerBound(list, start); if (i < list.length && list[i] < page.to) return list[i]; }
    return page.to >= page.count && page.count >= count ? -1 : undefined;
  }
  if (from > page.to) return undefined;
  if (from > page.from) { const i = lowerBound(list, from) - 1; if (i >= 0 && list[i] >= page.from) return list[i]; }
  return page.from === 0 ? -1 : undefined;
}

/** What `g` was given: a message number (#1200), a time of day (09:12:14), messages from the
    selected one (+5, -5) or seconds from it (+10s, -1.5s). null: none of them. */
/** g with a time of day (09:12, 9:12, 09:12:14, 09:12:14.250) on the day of the first message
    (local time): the first message at or after it; -1 when there is none or the text is not a
    time. Compared as numbers (a string compare skipped 09:12:14.250 for 09:12:14
    and never matched a one-digit hour). Pure. */
function timeOfDayAt(ts, count, text) {
  const m = /^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,3}))?)?$/.exec(String(text || "").trim());
  if (!m || !count) return -1;
  const d = new Date(ts[0] / 1000);
  d.setHours(Number(m[1]), Number(m[2]), Number(m[3] || 0), Number((m[4] || "0").padEnd(3, "0")));
  const target = d.getTime() * 1000;
  for (let i = 0; i < count; i++) if (ts[i] >= target) return i;
  return -1;
}
function parseGoTo(text) {
  const t = String(text || "").trim();
  let m;
  if ((m = /^([+-])\s*(\d+(?:\.\d+)?)\s*s$/i.exec(t))) return { kind: "seconds", by: (m[1] === "-" ? -1 : 1) * Number(m[2]) };
  if ((m = /^([+-])\s*(\d[\d,]*)$/.exec(t))) return { kind: "messages", by: (m[1] === "-" ? -1 : 1) * Number(m[2].replace(/,/g, "")) };
  if (/^\d{1,2}:\d{2}/.test(t)) return { kind: "time", text: t };
  if ((m = /^#?\s*(\d[\d,\s]*)$/.exec(t))) { const k = Number(m[1].replace(/[,\s]/g, "")); return k >= 1 ? { kind: "number", n: k - 1 } : null; }
  return null;
}

/* A removal for the disk limit. The oldest data files of a session at its disk
   limit are removed (with the default limits one every 82 s); every message gets a smaller
   number. When the server knows how many messages the removed files had, the answer of a look
   says so (a.removed): the tab takes that many away from the start of what it has, and keeps
   the rest, instead of reading everything again. These functions do it for each thing the tab
   keeps by number; each result equals what a fresh build from the messages left gives (tested
   in JavaScriptCore). The cost follows what is kept, not the session: the columns and the
   lists of numbers are typed arrays moved in place. Pure but for their argument. */

/** The index columns without their first `removed` messages. */
function shiftColumns(S, removed) {
  const n = Math.min(removed, S.count);
  S.ts.copyWithin(0, n, S.count); S.length.copyWithin(0, n, S.count); S.status.copyWithin(0, n, S.count);
  S.count -= n;
}
/** The chips' counts without the first `removed` messages (before shiftColumns: their statuses are read). */
function tallyShift(t, status, removed) {
  if (t.n < removed) { t.epoch = null; return t; }  // not counted that far: all again
  for (let n = 0; n < removed; n++) { const s = status[n]; if (s > 0 && s < 4) t[s]--; }
  t.n -= removed;
  return t;
}
/** The first position of an ordered list of numbers at or above `removed`; the rest moved down by it. */
function shiftNumbers(list, n, removed) {
  const k = lowerBound(list.subarray(0, n), removed);
  for (let i = k; i < n; i++) list[i - k] = list[i] - removed;
  return n - k;
}
/** The Anomalies filter's list (visibleState) without the first `removed` messages. */
function visibleShift(V, removed) {
  if (V.upto < removed) { V.epoch = null; return V; }
  V.n = shiftNumbers(V.list, V.n, removed);
  V.upto -= removed;
  return V;
}
/** A rule's store (ruleStore) without the messages removed. */
function storeShift(store, removed) {
  const before = store.n;
  store.n = shiftNumbers(store.list, store.n, removed);
  if (store.from !== null) store.from = Math.max(0, store.from - removed);
  store.to = Math.max(0, store.to - removed);
  store.messageCount = Math.max(store.n, store.messageCount - (before - store.n));
  return store;
}
/** The As anomalies marks (deltaOf) without the messages removed: a new list and Set. */
function deltaShift(delta, removed) {
  const list = delta.list.slice(), n = shiftNumbers(list, list.length, removed), kept = list.slice(0, n);
  return { field: delta.field, set: new Set(kept), list: kept, last: n ? kept[n - 1] : null,
           total: Math.max(n, delta.total - (delta.list.length - n)), id: delta.id, version: delta.version + 1 };
}
/** The rows read (blocks of BLOCK by number) without those removed; only those `keep(n)` wants
    (the rows near what is seen: the others are asked for again when they are seen). */
function rowsShift(rows, removed, keep = () => true) {
  const out = new Map();
  for (const block of rows.values()) for (const [n, row] of block) {
    const m = n - removed;
    if (m < 0 || !keep(m)) continue;
    const b = Math.floor(m / BLOCK), into = out.get(b) || new Map();
    into.set(m, { ...row, n: m }); out.set(b, into);
  }
  return out;
}
/** The drop events of a look's session part (only the new ones, from dropsFrom)
    into `S.drops`; at most DROPS_LIMIT, the latest. `S.dropCount`: how many there are in all,
    `S.dropped`: the datagrams and records they lost. Whether anything changed. */
const DROPS_LIMIT = 10000;
function takeDrops(S, summary) {
  const fresh = (summary.drops || []).map(d => ({ ts: Date.parse(d.timestamp) * 1000, count: d.count || 1 })).filter(d => !isNaN(d.ts));
  if (summary.dropCount === undefined) {  // an older server: all of them each time
    const changed = fresh.length !== S.drops.length;
    S.drops = fresh; S.dropCount = fresh.length; S.dropped = fresh.reduce((sum, d) => sum + d.count, 0);
    return changed;
  }
  if (summary.dropsFrom === S.dropCount && summary.dropCount === S.dropCount + (summary.drops || []).length) {
    if (!fresh.length) return false;
    for (const d of fresh) S.drops.push(d);
  } else S.drops = fresh;  // not after what it has: the latest ones
  if (S.drops.length > DROPS_LIMIT) S.drops = S.drops.slice(S.drops.length - DROPS_LIMIT);
  S.dropCount = summary.dropCount; S.dropped = summary.dropped;
  return true;
}

/* D-38 point 4: the bar of a live tab, as the terminal monitor shows it
   (src/sirr/core/state.py): the rate over the last RATE_WINDOW_US, the time since the last
   datagram, its source, and NO DATA after the run's timeout. From the receive times of the
   index the tab has; `nowUs` is the time now in µs since the epoch (the clock of this
   computer, which received them). Pure. */
const RATE_WINDOW_US = 2e6;  // the terminal's RATE_WINDOW_SECONDS
const NO_DATA_DEFAULT_S = 5;  // the default no_data_timeout_seconds, for a run of 0.25 or before

/** Messages a second over the last window: the messages received in it, over the window (or
    over the time since `startUs`, the session's start, when that is shorter). */
function liveRate(ts, count, nowUs, startUs, windowUs = RATE_WINDOW_US) {
  if (!count) return 0;
  const since = nowUs - windowUs;
  let lo = 0, hi = count;
  while (lo < hi) { const m = (lo + hi) >> 1; if (ts[m] <= since) lo = m + 1; else hi = m; }
  const start = startUs > 0 ? Math.min(startUs, ts[0]) : ts[0];
  const span = Math.min(windowUs, nowUs - start);
  return span > 0 ? (count - lo) / (span / 1e6) : 0;
}

/** What the bar of a live tab says now: the rate, the seconds since the last datagram (since the
    session's start before the first one, as the terminal counts), whether that is NO DATA
    (`timeoutS` null: the run shows no NO DATA, as the unmatched session of a port). */
function liveNow(ts, count, nowUs, startUs, timeoutS) {
  const last = count ? ts[count - 1] : startUs > 0 ? startUs : null;
  const since = last === null ? null : Math.max(0, (nowUs - last) / 1e6);
  const noData = timeoutS !== null && timeoutS !== undefined && timeoutS > 0 && since !== null && since >= timeoutS;
  return { rate: liveRate(ts, count, nowUs, startUs), since, noData, any: count > 0 };
}

/** A time since: "< 1 s", "12 s", "3 min 4 s", "2 h 5 min". */
function sinceText(seconds) {
  if (!(seconds >= 1)) return "< 1 s";
  const s = Math.floor(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

/** The texts of the bar's live part from liveNow and the source of the last datagram. */
function liveBar(now, source) {
  return {
    badge: now.noData ? `NO DATA ${sinceText(now.since)}` : "● LIVE", warn: now.noData,
    rate: `${now.rate.toFixed(1)} msg/s`,
    last: now.any ? `last ${sinceText(now.since)} ago` : "no datagram yet",
    from: now.any && source && source.ip ? `from ${source.ip}:${source.port}` : "",
  };
}

/* D-38 point 4: a changed field stays lit for LIT_DRAWS draws of the message
   panel after its last change in any message: the terminal's rule (HighlightTracker,
   HIGHLIGHT_STABLE_REFRESHES). `lit`: path -> the draws since its last change. Pure but for lit. */
const LIT_DRAWS = 4, LIT_ROWS = 500;  // the rows looked at between two draws, at most
function litStep(lit, changed, draws = LIT_DRAWS) {
  for (const [path, k] of lit) { if (k + 1 >= draws) lit.delete(path); else lit.set(path, k + 1); }
  for (const path of changed) lit.set(path, 0);
  return lit;
}
/** The leaves that differ between two leaves() maps (new leaves too); none without `prev`. */
function changedLeaves(prev, now) {
  if (!prev) return [];
  return Object.keys(now).filter(p => !(p in prev) || JSON.stringify(prev[p]) !== JSON.stringify(now[p]));
}
/** The paths the rows of messages `from` to `to` (both included) say changed; `rowOf(n)` gives a
    row or undefined (a row lists at most a few paths: the drawn message is compared whole). */
function rowsChanged(rowOf, from, to, out = new Set()) {
  for (let n = Math.max(0, from); n <= to; n++) { const r = rowOf(n); if (r && r.c) for (const p of r.c) out.add(p); }
  return out;
}

/* D-38 point 11: the right-click menus of the tab. An element of a menu
   carries its whole context in data-vscode-context (VS Code gives it to the command), so a row
   drawn again while the menu opens changes nothing. Cut, Copy and Paste are not shown there. */
/** The data-vscode-context of an element of a SIRR menu. */
function menuContext(section, data) { return JSON.stringify({ webviewSection: section, ...data, preventDefaultContextMenuItems: true }); }
/** No right-click menu at all, not even Cut, Copy, Paste (as NO_MENU of src/session.js). */
const NO_MENU = JSON.stringify({ preventDefaultContextMenuItems: true });

/* D-55, the warning lines: the warnings of a message are one line, always there, as high with
   none as with many, so the rows below it do not move from message to message. */
/** The line of the warnings `warnings` ([{field, message}]) of a message: "⚠ 2 warnings ▸" and
    the first warning's text (cut to the width by the page's style), or "No warnings". `open`:
    their list is shown below the line (the arrow ⌄, the first text not repeated). A button
    (data-a "warnings") with no menu; with no warnings it does nothing (aria-disabled). */
function warningsLine(warnings, open) {
  const list = warnings || [], count = list.length;
  const attrs = `data-a="warnings" data-vscode-context="${esc(NO_MENU)}"`;
  if (!count) return `<button class="wline none" ${attrs} aria-disabled="true" title="This message has no warnings"><span class="n">No warnings</span></button>`;
  const what = `${count} warning${count === 1 ? "" : "s"}`, first = list[0];
  return `<button class="wline w" ${attrs} aria-expanded="${open}" title="${open ? `Hide the ${what}` : `Show the ${what} of this message`}">`
    + `<span class="n">⚠ ${what} ${open ? "⌄" : "▸"}</span>${open ? "" : `<span class="lb">${esc(first.field)}: ${esc(first.message)}</span>`}</button>`;
}
/** Copy row: the message number, its time and the row text (its mark first), tab separated. */
function rowCopyText(n, ts, mark, text) { return `#${n + 1}\t${timeText(ts)}\t${mark ? `${mark} ` : ""}${text || ""}`.replace(/\s+$/, ""); }

/** D-38 point 12: the part of a message's record that the Bytes view of SIRR
    Details draws (src/bytes.js, bytesLines): the bytes, the time, the source and why decoding
    stopped; not the fields. Pure. */
function bytesPart(record) {
  const r = record || {}, e = r.error;
  return { payload_hex: String(r.payload_hex || ""), timestamp: r.timestamp || "", source_ip: r.source_ip, source_port: r.source_port,
           decode_status: r.decode_status, error: e ? { kind: e.kind, message: e.message, offset: e.offset } : null };
}

const pageEsc = text => String(text).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/** The chip in the bar of a session that is still recorded while its rules file was changed
    (/api/session's rules_changed): "rules changed · restart the port", in the warning colour; its
    tooltip says it whole (with `problem`, rules_problem, first: the file is not there or does not
    parse). Only a restart of the port loads the file again (a new session keeps the rules of the
    run). An ended session, or a server that does not say, shows nothing. Pure. */
function rulesNotice(running, changed, problem) {
  if (!running || (changed !== true && !problem)) return "";
  const tip = `${problem ? `${problem}\n` : ""}The rules file changed. This session keeps the rules it started with. Stop and start the port to use the new rules.`;
  return `<span class="chip warnchip" title="${pageEsc(tip)}">rules changed · restart the port</span>`;
}

/** The one line of the rule hits in the tab (the list is the Rule hits view of SIRR Details): the
    rule broken most, how many more, and the warnings of all of them; a link (`link`) that shows
    the view. No rule broken: the text of the list as before, no link. `hits`, `info`: the
    overview of /api/rule-hits (hits most first; rules, more, other); `noRules`: the session had
    no rules. {link, text, total, tip}. Pure. */
function hitsLine(hits, info, noRules) {
  const list = hits || [], i = info || {};
  const rules = Number.isFinite(i.rules) ? i.rules : list.length;
  const total = list.reduce((sum, h) => sum + (Number(h.count) || 0), 0) + (Number(i.more) || 0) + (Number(i.other) || 0);
  if (!list.length && !(rules > 0)) return { link: false, text: noRules ? "No rules were active." : "No rule was broken.", total: 0, tip: "" };
  const top = list.length ? list[0].field : `${rules.toLocaleString("en-US")} rules`;
  const others = list.length ? rules - 1 : 0;
  return { link: true, text: `⚠ ${top}${others > 0 ? ` · +${others.toLocaleString("en-US")} more` : ""} ›`, total,
           tip: `${rules.toLocaleString("en-US")} rule${rules === 1 ? "" : "s"} broken, ${total.toLocaleString("en-US")} warnings. Click: the list in SIRR Details (Rule hits).` };
}

/* D-53 point 1: with no message, the message panel shows the protocol's structure from its schema
   (/api/schema, as the Bytes view asks it): each field with its type instead of a value, an
   array as one branch `name[*]`; several protocols: one branch for each. Pure. */

/** The protocols of a session: none for the unmatched session of a port (port-N-unmatched: no
    structure), else those its session.json names (`protocols`, or `protocol`), else the name of
    its run (meter@5005: meter). */
function protocolsOf(info, path) {
  const run = String(path || "").split("/")[0];
  if (/^port-\d+-unmatched$/.test(run) || (info && info.unmatched_port !== undefined && info.unmatched_port !== null)) return [];
  if (info && Array.isArray(info.protocols) && info.protocols.length) return info.protocols.map(String);
  if (info && info.protocol) return [String(info.protocol)];
  const at = run.lastIndexOf("@");
  return at > 0 && !run.startsWith("port-") ? [run.slice(0, at)] : [];
}
/** The type text of a field of /api/schema: "u4", "enum mode · u1", "f4be", "str", a structure's
    type name, "computed"; the same text as the Bytes view's (schemaTypes in src/bytes.js). */
function schemaTypeText(f) {
  return f.kind === "enum" ? String(f.describe || "enum").split(":")[0] + (f.type ? ` · ${f.type}` : "") : f.type || f.kind || "";
}
/** The fields of /api/schema (a flat list by path, a structure before its fields) as a tree:
    [{name, path, type, children}]; `samples[*]` is one node, its fields under it. */
function schemaTree(fields) {
  const root = [], byPath = new Map();
  const nodeOf = path => {
    if (byPath.has(path)) return byPath.get(path);
    const cut = path.lastIndexOf("."), node = { name: cut < 0 ? path : path.slice(cut + 1), path, type: "", children: [] };
    byPath.set(path, node);
    (cut < 0 ? root : nodeOf(path.slice(0, cut)).children).push(node);
    return node;
  };
  for (const f of fields || []) {
    if (!f || !f.path || byPath.has(String(f.path))) continue;  // a path twice (cases of a switch): the first
    nodeOf(String(f.path)).type = schemaTypeText(f);
  }
  return root;
}
/** The title of the message panel over the structure. */
function structureTitle(protocols) { return `Protocol structure · ${protocols.join(", ")}`; }

/* D-53 point 2: the search box of the message panel, for the message's tree and the structure.
   A row is {key, path, name, parents}: `parents` the keys of the branches that hold it. Every row
   of the whole tree is looked at (closed branches too), in the order it is drawn. Pure. */

/** The words of the box: lower case; a space, `_` and `.` separate them (D-53: `_` and a space
    are the same; a path pasted whole gives its names). */
function findWords(text) { return String(text || "").toLowerCase().split(/[\s_.]+/).filter(Boolean); }
/** Whether a row agrees with the words: each is in its path, and one of them in its own name (the
    last part of the path; an item's own name is its index, [3]). [*] typed agrees with every index. */
function findAgrees(words, path, name) {
  if (!words.length || !path) return false;
  const p = String(path).toLowerCase(), pg = p.replace(/\[\d+\]/g, "[*]");
  const n = String(name).toLowerCase(), ng = n.replace(/\[\d+\]/g, "[*]");
  let own = false;
  for (const w of words) {
    if (!p.includes(w) && !pg.includes(w)) return false;
    if (!own && (n.includes(w) || ng.includes(w))) own = true;
  }
  return own;
}
/** The rows of decoded fields, as the message panel draws them (tree()): an item is `[3]`. */
function messageRows(fields) {
  const rows = [];
  const walk = (value, path, parents) => {
    const entries = Array.isArray(value) ? value.map((v, i) => [`[${i}]`, v, `${path}[${i}]`])
      : Object.entries(value).filter(([k]) => k !== "_raw").map(([k, v]) => [k, v, path ? `${path}.${k}` : k]);
    for (const [name, v, p] of entries) {
      rows.push({ key: p, path: p, name, parents });
      if (v && typeof v === "object" && !isEnum(v) && !(Array.isArray(v) && !v.length)) walk(v, p, parents.concat(p));
    }
  };
  if (fields && typeof fields === "object") walk(fields, "", []);
  return rows;
}
/** The rows of the structure of `protocols` ([{name, tree}]); with several, each protocol is a
    branch of its own (key "name|", never a match). A field's key is "protocol|path". */
function structureRows(protocols) {
  const rows = [], several = protocols.length > 1;
  for (const pr of protocols) {
    const top = several ? [`${pr.name}|`] : [];
    if (several) rows.push({ key: top[0], path: "", name: pr.name, parents: [] });
    const walk = (nodes, parents) => {
      for (const node of nodes) {
        const key = `${pr.name}|${node.path}`;
        rows.push({ key, path: node.path, name: node.name, parents });
        if (node.children.length) walk(node.children, parents.concat(key));
      }
    };
    walk(pr.tree || [], top);
  }
  return rows;
}
/** The rows that agree, in order, their keys, and the branches that hold one (opened). */
function findOn(rows, words) {
  const matches = [], keys = new Set(), open = new Set();
  if (words.length) for (const r of rows) if (findAgrees(words, r.path, r.name)) { matches.push(r); keys.add(r.key); for (const p of r.parents) open.add(p); }
  return { matches, keys, open };
}
/** The next (dir 1) or previous (dir -1) match from `cur` of `count`; both ends wrap. */
function findStep(cur, count, dir) { return count ? ((cur + dir) % count + count) % count : 0; }
/** The counter of the box: "3 / 60"; "No match"; nothing while the box is empty. */
function findCountText(cur, count, searching) {
  if (!searching) return "";
  return count ? `${(cur + 1).toLocaleString("en-US")} / ${count.toLocaleString("en-US")}` : "No match";
}

/* D-55: the message panel is updated in place. A draw makes its blocks as before
   (the info line, the alerts, the notes, a row for each field and branch: the same html), each
   with a key; the elements of the last draw are kept by key and only what changed is touched.
   So a row pressed (mousedown to mouseup) stays the same element, a selected value that did not
   change keeps its selection, and the row at the top keeps its place (anchorTake, anchorShift).
   They work on any DOM-like nodes (the tests give them small fake ones). Pure but for the nodes. */

/** Puts the blocks `rows` ([{key, html}] in order, keys unique) into `box`. `kept`: key -> {el,
    html} of the last draw. A key kept with the same html: its element as it is; with another
    html: `patch(el, row)` changes it in place (false: it cannot, a new one); a new key: `make(row)`.
    Elements go in or out only where the keys changed; anything else in `box` goes. Returns the
    new `kept` and what was done ({made, patched, removed, moved}). */
function panelReconcile(box, kept, rows, make, patch) {
  const next = new Map(), els = [], stale = [], stats = { made: 0, patched: 0, removed: 0, moved: 0 };
  for (const row of rows) {
    const old = kept.get(row.key);
    let el;
    if (!old) { el = make(row); stats.made++; }
    else if (old.html === row.html) el = old.el;
    else if (patch(old.el, row)) { el = old.el; stats.patched++; }
    else { stale.push(old.el); el = make(row); stats.made++; }
    next.set(row.key, { el, html: row.html });
    els.push(el);
  }
  for (const [key, old] of kept) if (!next.has(key)) stale.push(old.el);
  for (const el of stale) if (el.parentNode === box) { box.removeChild(el); stats.removed++; }
  let cursor = box.firstChild;
  for (const el of els) {
    if (el === cursor) { cursor = cursor.nextSibling; continue; }
    if (el.parentNode === box) stats.moved++;
    box.insertBefore(el, cursor);
  }
  while (cursor) { const after = cursor.nextSibling; box.removeChild(cursor); cursor = after; stats.removed++; }
  return { kept: next, stats };
}
/** Makes the node `el` as `model` (a node of the same html parsed anew) without replacing it: its
    attributes and texts are changed; a child that came (the old value of a lit field) goes in and
    one that went goes out, by its tag and class, so the children after it stay; a child of another
    kind is replaced. `model` gives its children away. False when `el` is of another kind. */
function morph(el, model) {
  if (el.nodeType !== model.nodeType || el.nodeName !== model.nodeName) return false;
  if (el.nodeType !== 1) { if (el.nodeValue !== model.nodeValue) el.nodeValue = model.nodeValue; return true; }
  for (const a of Array.from(el.attributes)) if (!model.hasAttribute(a.name)) el.removeAttribute(a.name);
  for (const a of Array.from(model.attributes)) if (el.getAttribute(a.name) !== a.value) el.setAttribute(a.name, a.value);
  const wanted = Array.from(model.childNodes), kind = n => n.nodeType === 1 ? `${n.nodeName}.${n.getAttribute("class") || ""}` : "#";
  const later = (list, from, k) => { for (let j = from; j < list.length; j++) if (kind(list[j]) === k) return true; return false; };
  for (let i = 0; i < wanted.length; i++) {
    const want = kind(wanted[i]);
    let mine = el.childNodes[i];
    while (mine && kind(mine) !== want && !later(wanted, i + 1, kind(mine)) && later(el.childNodes, i + 1, want)) { el.removeChild(mine); mine = el.childNodes[i]; }
    if (!mine) el.appendChild(wanted[i]);
    else if (kind(mine) !== want && later(wanted, i + 1, kind(mine))) el.insertBefore(wanted[i], mine);
    else if (!morph(mine, wanted[i])) el.replaceChild(wanted[i], mine);
  }
  while (el.childNodes.length > wanted.length) el.removeChild(el.lastChild);
  return true;
}
/** The place to keep: the first of the blocks `keys` (in order: their tops and bottoms rise) seen
    at the top edge `edge` of the scroll box and up to `max` after it, each with its offset from
    the edge (`topOf(i)`, `bottomOf(i)`: where block i is now). */
function anchorTake(keys, topOf, bottomOf, edge, max = 40) {
  let lo = 0, hi = keys.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (bottomOf(m) > edge) hi = m; else lo = m + 1; }
  const out = [];
  for (let i = lo; i < keys.length && out.length < max; i++) out.push({ key: keys[i], offset: topOf(i) - edge });
  return out;
}
/** How far to scroll (added to scrollTop) so that the first block of `anchor` still there
    (`topOf(key)`: its top now, or null when it is gone) is at its offset again; 0 when none is. */
function anchorShift(anchor, topOf, edge) {
  for (const a of anchor) { const top = topOf(a.key); if (top !== null && top !== undefined) return top - edge - a.offset; }
  return 0;
}

if (typeof module !== "undefined") module.exports = { compareLeaves, compareTime, panelReconcile, morph, anchorTake, anchorShift, warningsLine, NO_MENU, protocolsOf, schemaTypeText, schemaTree, structureTitle, findWords, findAgrees, messageRows, structureRows, findOn, findStep, findCountText,
  filterSelection, rulesNotice, hitsLine, bytesPart, menuContext, rowCopyText, indexColumns, appendColumns, takeIndex, parseExactJson, visibleOf, visibleState, visibleOn, tally, tallyOn, rowSummary, timeText, leaves, valueText, nextAnomaly, nearestTs, ruleStore, addLatest, addPage, ruleQuery, ruleNote, deltaOf, deltaMore, RULE_LIMIT,
  isValueFilter, filterRequest, filterLook, filterChip, valueNote, filterNote,
  shiftColumns, tallyShift, visibleShift, storeShift, deltaShift, rowsShift, takeDrops, DROPS_LIMIT, BLOCK,
  timeTarget, PLACES, placesPush, placesBack, placesShift, changeNear, parseGoTo, timeOfDayAt,
  RATE_WINDOW_US, NO_DATA_DEFAULT_S, liveRate, liveNow, sinceText, liveBar, LIT_DRAWS, LIT_ROWS, litStep, changedLeaves, rowsChanged };

/* ------------------------------------------------------------------ page ---- */

if (typeof acquireVsCodeApi === "function") (function page() {
  const vscode = acquireVsCodeApi();
  const saved = vscode.getState() || {};
  const $ = id => document.getElementById(id);
  const S = {
    path: "", title: "", date: "", info: null, running: false, live: false, count: 0, ts: new Float64Array(0), length: new Uint32Array(0),
    status: new Uint8Array(0), drops: [], hits: [], hitsInfo: null, rule: null, ruleSel: null, ruleMsgs: null, mode: "all", kinds: { 1: true, 2: true, 3: true, drop: true },
    visible: null, sel: -1, follow: true, pausedAt: 0, rows: new Map(), asked: new Set(), message: null, messageFor: -1,
    toggled: {}, right: saved.right || 330, delta: null, loaded: false, queue: [], focusPath: null, polls: 0, error: null,
    first: null, gen: 0, hitsAt: 0, hitsFor: -1,
    // The rules file changed after the session started (rulesNotice); rulesAskedAt: the last ask of /api/session for it.
    rulesChanged: undefined, rulesProblem: "", rulesAskedAt: -Infinity,
    // The drop events kept (the latest) and counted, the data file ranges had, the
    // place in the list to keep when the oldest messages are removed, and a note about it.
    dropCount: 0, dropped: 0, parts: 0, anchor: null, removedNote: "",
    // What counts on (the chips, the timeline, the Anomalies filter) and the rows drawn.
    epoch: 0, tally: tally(), bins: timelineBins(), shown: visibleState(), drawn: new Map(), listNote: true, drawnTop: -1, listHeight: 0,
    barHtml: "", barNums: {}, rightSet: null, hitsHtml: "", hitsKey: null, rowHtml: new Map(),
    // The places the jumps left (Backspace), and the last page of the selected
    // field's changes (] and [). S.focusPath is the tab's one selected field.
    places: [], changes: null,
    // The source of the last datagram (/api/live "source"), the run's NO DATA
    // timeout in seconds (undefined: not known yet; null: none), and the lit fields of the
    // message panel (path -> draws since its last change) with the message drawn last for them.
    source: null, noDataAfter: undefined, lit: new Map(), litN: -1,
    // Whether the Bytes view of SIRR Details is shown for this tab, and what it got last.
    bytesWanted: false, bytesSent: null, bytesSentFor: -1,
    // D-53: the structure the message panel shows with no message ({note, protocols}; null: none),
    // whether the panel shows no message now, and the branches of the structure the user opened or closed.
    structure: null, noMessage: false, structToggled: {},
    // D-55: the list of the message's warnings is open below their line (kept for the next messages, and in the tab's state)
    warnOpen: saved.warnOpen === true,
    // The message compared with the selected one (Ctrl+click a row, ⇄; -1: none) and its answer ({n, record, error}).
    cmp: -1, cmpMsg: null,
  };
  /* D-53 point 2: the search box. `words` (findWords) and `wordsKey` of the box; `source` the tree
     its rows (`rows`) were made of (S.message or S.structure: made again only when it changes);
     `found` (findOn) for `foundFor`, the words it was found for; `cur` the current match and `at`
     its key (kept from message to message while it agrees); `toggled` the branches opened or
     closed while searching (the user's own, S.toggled, come back when the box is emptied);
     `scroll`: the current match is scrolled into view at the next draw. */
  const F = { words: [], wordsKey: "", source: null, rows: [], found: findOn([], []), foundFor: null, cur: 0, at: null, toggled: {}, scroll: false, countText: null };
  let callNo = 0;
  const pending = new Map();
  function call(name, query = {}, as = "json") {
    const id = ++callNo;
    vscode.postMessage({ type: "call", id, name, query, as });
    return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
  }
  const post = message => vscode.postMessage(message);

  window.addEventListener("message", event => {
    const m = event.data || {};
    if (m.type === "reply") {
      const p = pending.get(m.id); if (!p) return; pending.delete(m.id);
      if (m.ok) p.resolve(m.data); else p.reject(new Error(m.error));
    } else if (m.type === "open") { S.path = m.path; S.title = m.title; S.date = m.date || ""; want(true); }
    else if (m.type === "visible") shown(Boolean(m.visible));  // A hidden tab does not look
    else if (m.type === "command") command(m.name, m.arg);
    else if (m.type === "lookTimes") lookTimesOn(Boolean(m.on));  // Setting sirr.logLookTimes
  });

  /* The times of the looks (media/look.js), sent to the SIRR output channel about
     every 5 s while the setting sirr.logLookTimes is on. Off: nothing is measured. */
  const LT = lookTimes();
  const PARTS = ["take", "draw", "counts", "bar", "timeline", "rows", "hits", "message"];
  let longFrames = null;
  function lookTimesOn(on) {
    LT.on = on; LT.since = performance.now(); LT.looks = []; LT.frames = []; LT.cur = LT.last = null;
    if (on && !longFrames) longFrames = timesObserve(LT);
    else if (!on && longFrames) { longFrames.disconnect(); longFrames = null; }
  }
  function lookTimesReport() {
    if (!LT.on || performance.now() - LT.since < LOOK_TIMES_MS) return;
    const line = timesLine(tabName(), LT, performance.now(), PARTS);
    if (line) post({ type: "lookTimes", line });
  }

  /* ---------------- loading ---------------- */
  /* A look is one request, /api/live (media/look.js): the new part of the index
     and, in the same answer, the session, the rows of the new messages and the latest message
     (following live), the rule hits about once a second with the new messages of the rule
     shown. One look at a time; none while the tab is hidden; when it is shown again, one at
     once. An answer of another state (another path, a count or a first data file the tab
     does not have any more, an older look) is not used. */
  const L = liveLooker();
  const decoder = new TextDecoder();
  let pollTimer = null, watchdog = null;
  let lookStart = 0;
  /** A look now, if one may start (else it starts when it may). */
  function want(first = false) {
    clearTimeout(pollTimer);
    if (!liveMay(L, performance.now())) return;
    clearTimeout(watchdog);
    watchdog = setTimeout(() => want(), LOOK_TIMEOUT_MS + 50);  // an answer that never comes: given up
    load(first, L.no);
  }
  /** VS Code shows or hides the tab: shown again, it looks at once (a session that ended: no more). */
  function shown(visible) { if (liveShown(L, visible) && (S.running || !S.loaded)) want(); }
  /** What the look asks for. */
  function lookSpec(first) {
    // Only the drop events and data file ranges the tab does not have.
    const spec = { path: S.path, from: S.count, first: S.first, drops: S.dropCount, parts: S.parts };
    // The source of the latest message for the bar (only when it is new).
    if (first || S.running) spec.source = true;
    // 0.23.1: following live, the new rows come before they are drawn (no empty rows that fill
    // a moment later); and the latest message, which is selected.
    if (first || (S.live && S.follow)) { spec.rows = { tail: Math.ceil((S.listHeight || $("list").clientHeight || 400) / ROW) + 10 }; spec.message = "last"; }
    // The hits about once a second when new messages came since; hits asked
    // before the last new messages are asked once more (the rule shown gets its new messages).
    if (first || (S.hitsFor !== S.count && !(Date.now() - S.hitsAt < 900))) {
      spec.hits = true;
      const store = S.ruleMsgs;
      if (S.rule && S.ruleSel && store && !store.loading && store.from !== null && !(store.from > 0 && store.n < store.limit))
        spec[filterLook(S.ruleSel)] = { ...ruleQuery(S.ruleSel), from: store.to };  // Or "value"
    }
    return spec;
  }
  async function load(first, no) {
    lookStart = performance.now();
    timesBegin(LT);
    first = first || !S.loaded;  // until the first look has its whole index (it may come in parts)
    const spec = lookSpec(first), sent = { no, path: S.path, from: S.count, first: S.first }, store = S.ruleMsgs;
    let atOnce = false;
    try {
      const answer = await call("live", { looks: JSON.stringify([spec]) }, "bytes");
      timesAdd(LT, "request", performance.now() - lookStart);
      const parts = liveParts(toBuffer(answer), parseExactJson, b => decoder.decode(b));
      if (!liveFresh(L, sent, S.path, S.count, S.first)) return;  // another state meanwhile: not used
      const { look: a, index } = parts[0];
      if (a.error) throw new Error(a.error);
      atOnce = a.more;  // the index in parts: the rest at once
      timed(LT, "take", () => take(first, spec, store, a, index));
      timesEnd(LT);
    } catch (error) {
      if (no !== L.no) return;
      S.error = String(error && error.message || error);
      // 0.23.2: a run that ends without a message leaves no session (SIRR keeps no empty
      // one), so the tab cannot read it. When its run no longer listens, the session ended.
      if (S.running && !(await stillListens())) {
        S.running = false; S.gone = true;  // not "(not ended properly)": it ended, and is gone
        if (!S.count) S.error = "This session ended without a message: SIRR keeps no empty session.";
      }
      renderError();
    } finally {
      if (no === L.no) { clearTimeout(watchdog); schedule(liveDone(L, no) || atOnce); }
      if (LT.cur) LT.cur = null;  // a look whose answer was not used
      lookTimesReport();
    }
  }
  /** Uses the answer `a` of a look (and its index bytes); `sentStore`: the rule's store when it asked.
      It only changes the state; what changed is drawn once in the next animation
      frame (frame()), so several answers in one frame are one drawing. */
  function take(first, spec, sentStore, a, index) {
    const summary = a.session;
    S.info = summary.info; S.running = Boolean(summary.running);
    if ("rules_changed" in summary) rulesTake(summary);
    else if (S.running) rulesAsk();  // the look's summary does not say: /api/session, now and then
    if (first) S.live = S.running;
    if (first && S.live && S.noDataAfter === undefined) runTimeout();  // Once
    if (a.source && !a.source.error) S.source = a.source;
    const removed = !a.reset && a.removed ? a.removed : 0;
    if (a.reset) renumbered();  // the oldest data files were removed: every number is new
    else if (removed) shifted(removed);  // The messages removed are taken away
    const before = S.count;
    takeIndex(S, a, index);
    if (summary.parts) S.parts = (summary.partsFrom || 0) + summary.parts.length;
    const dropsChanged = takeDrops(S, summary);
    if (a.more) return;  // drawn when the last part comes
    const quiet = !first && !a.reset && !removed && !S.error && S.running && S.count === before && !dropsChanged;
    if (a.hits && !a.hits.error) { S.hits = a.hits.hits || []; S.hitsInfo = a.hits; S.hitsAt = Date.now(); S.hitsFor = S.count; }
    const store = S.ruleMsgs;
    let ruleGrew = false;
    const asked = spec.rule || spec.value, page = spec.rule ? a.rule : spec.value ? a.value : undefined;
    if (asked && page && !page.error && store && store === sentStore && !store.loading && store.to === Math.max(0, asked.from - removed)) {
      const had = store.n;
      addPage(store, page);
      ruleGrew = store.n !== had;
      if (!store.done) loadRule();  // more than a page came: the rest in pages
    } else if (spec.hits && S.rule && store) loadRule();
    if (a.rows && !a.rows.error) for (const r of a.rows.rows) { const b = Math.floor(r.n / BLOCK); const block = S.rows.get(b) || new Map(); block.set(r.n, r); S.rows.set(b, block); }
    if (quiet && !ruleGrew) { need({ live: true, hits: Boolean(a.hits) }); return; }  // The time since, NO DATA
    // The last block may have been read while it was still filling: it may be asked for again,
    // once per look. Its rows stay on the screen meanwhile (0.23.1: deleting them made the
    // list blank for a moment every second, a flicker).
    if (before && !a.reset) S.asked.delete(Math.floor((before - 1) / BLOCK));
    S.visible = visibleNow();
    if (S.live && S.follow && S.count) S.sel = filterSelection(S.visible, S.count - 1, true, S.count);  // with a filter: the latest of its list
    else if (first && S.count && S.sel < 0) S.sel = 0;
    else if (S.sel >= S.count) S.sel = S.count - 1;
    S.error = null;
    need({ all: true, scroll: S.live && S.follow ? "end" : first ? "center" : S.anchor ? "anchor" : null });
    if (S.sel >= 0 && (first || (S.follow && S.live))) {
      if (a.message && !a.message.error && spec.message === "last" && S.sel === a.count - 1) { ++messageNo; S.message = a.message; S.messageFor = S.sel; need({ message: true }); sendBytes(); }
      else showMessage(S.sel);
    } else if ((a.reset || removed) && S.sel >= 0 && S.messageFor !== S.sel) showMessage(S.sel);
    else if (removed && S.sel >= 0) { need({ message: true }); sendBytes(); }  // the same message, its new number
    if (first) { S.loaded = true; for (const [name, arg] of S.queue.splice(0)) command(name, arg); }
    if (S.sel < 0 && !S.noMessage) showMessage(-1);  // D-53: no message (a new session, after r): the structure
    postState();
  }
  /** The first `removed` messages were removed for the disk limit and the others
      numbered again. The tab takes them away from what it has (shiftColumns and the others): the
      selected message stays selected (when it was removed, the first message left is, and the
      tab says so), a paused list keeps the rows it shows where they are (S.anchor), and only the
      timeline is counted again (its bins start at the first time). Answers asked before are not
      used (S.gen); rows far from what is seen are read again when they are seen. */
  function shifted(removed) {
    S.gen++;
    const anchor = S.live && S.follow ? null : topAnchor();
    tallyShift(S.tally, S.status, Math.min(removed, S.count));
    shiftColumns(S, removed);
    const focus = anchor ? anchor.n - removed : S.count - 1, sel = S.sel - removed;
    S.rows = rowsShift(S.rows, removed, m => Math.abs(m - focus) <= 1000 || Math.abs(m - sel) <= BLOCK);
    S.asked.clear(); S.rowHtml = new Map();
    visibleShift(S.shown, removed);
    S.bins.epoch = null;  // the timeline: counted again once
    if (S.ruleMsgs) storeShift(S.ruleMsgs, removed);
    if (S.delta) S.delta = deltaShift(S.delta, removed);
    S.places = placesShift(S.places, removed); S.changes = null;
    if (S.litN >= 0) S.litN = Math.max(-1, S.litN - removed);
    S.pausedAt = Math.max(0, S.pausedAt - removed);
    S.hitsFor = -1;
    if (S.messageFor >= 0) { S.messageFor -= removed; if (S.messageFor < 0) { S.message = null; S.messageFor = -1; } }
    if (S.cmp >= 0) { S.cmp -= removed; if (S.cmp < 0) { S.cmp = -1; S.cmpMsg = null; } else if (S.cmpMsg) S.cmpMsg.n = S.cmp; }
    S.removedNote = "";
    if (S.sel >= 0) {
      if (sel < 0 && !(S.live && S.follow)) {
        S.removedNote = `Message #${(S.sel + 1).toLocaleString("en-US")} was removed for the disk limit (with the oldest data file of the session); the first message left is selected.`;
        post({ type: "info", text: `SIRR: ${S.removedNote}` });
      }
      S.sel = sel < 0 ? (S.count ? 0 : -1) : sel;
    }
    S.anchor = anchor && anchor.n - removed >= 0 ? { n: anchor.n - removed, offset: anchor.offset } : anchor ? { n: 0, offset: 0 } : null;
  }
  /** The message at the top of the list now, and how far its row is scrolled out (a paused list). */
  function topAnchor() {
    const list = $("list"), height = S.listHeight || list.clientHeight || 400;
    if (!vlen()) return null;
    const seen = listGeometry(vlen(), ROW, height).at(list.scrollTop), i = Math.min(vlen() - 1, Math.floor(seen / ROW));
    return { n: at(i), offset: seen - i * ROW };
  }
  /** The messages were numbered again: what the tab knows by number is read
      again; answers asked before are not used (S.gen). */
  function renumbered() {
    S.gen++; S.count = 0; S.rows.clear(); S.asked.clear();
    if (S.ruleMsgs) S.ruleMsgs = ruleStore(S.ruleMsgs.key);
    if (S.delta) S.delta = deltaOf({ field: S.delta.field, changed: [], total: 0 });  // the Field panel sends them again
    S.message = null; S.messageFor = -1; S.anchor = null; S.removedNote = "";
    S.places = []; S.changes = null;  // Places and changes by the old numbers
    S.lit.clear(); S.litN = -1;
    S.cmp = -1; S.cmpMsg = null;  // by the old numbers
  }
  /** The next look at a session that is being recorded; at its end, the tab is told once. */
  function schedule(atOnce) {
    clearTimeout(pollTimer);
    // From the start of this look, not its end: the looks keep their rate however long one takes.
    if (S.running) {
      if (atOnce) want();
      else pollTimer = setTimeout(() => { S.polls++; want(); }, Math.max(10, LIVE_MS - (performance.now() - lookStart)));
    } else if (S.live) { S.live = false; S.follow = false; render(false); postState(true); post({ type: "ended", ...stateOf() }); }
  }
  /* VS Code is told the state (the status bar, the Session view, the Field
     panel's selection) at once after an action, but while the tab follows live at most every
     STATE_MS: each look changes the count, and each message redraws those views. */
  let stateTimer = null, stateAt = -Infinity;
  function postState(now = false) {
    clearTimeout(stateTimer); stateTimer = null;
    const wait = now || !(S.live && S.follow) ? 0 : STATE_MS - (performance.now() - stateAt);
    if (wait > 0) { stateTimer = setTimeout(() => postState(true), wait); return; }
    stateAt = performance.now();
    post({ type: "state", ...stateOf() });
  }
  /** The run's NO DATA timeout (no_data_timeout_seconds) from /api/running, asked
      once. A run that is not listed (the unmatched session of a port) shows no NO DATA;
      a run of 0.25 or before has the default. */
  async function runTimeout() {
    S.noDataAfter = null;
    try {
      const run = ((await call("running")).runs || []).find(r => r.name === S.path.split("/")[0]);
      S.noDataAfter = !run ? null : run.no_data_timeout === undefined ? NO_DATA_DEFAULT_S : run.no_data_timeout;
    } catch (error) { S.noDataAfter = NO_DATA_DEFAULT_S; }
    need({ live: true });
  }
  /** Whether the rules file changed after the session started (rules_changed of the session's
      summary): the notice in the bar (rulesNotice) follows it. */
  function rulesTake(summary) {
    const changed = summary.rules_changed === true, problem = String(summary.rules_problem || "");
    if (changed === S.rulesChanged && problem === S.rulesProblem) return;
    S.rulesChanged = changed; S.rulesProblem = problem;
    need({ bar: true });
  }
  /** /api/session at most every RULES_ASK_MS while recording, when the looks do not carry
      rules_changed; a server that does not know it answers without it: nothing is shown. */
  async function rulesAsk() {
    if (performance.now() - S.rulesAskedAt < RULES_ASK_MS) return;
    S.rulesAskedAt = performance.now();
    try { const summary = await call("session", { path: S.path }); if (summary && "rules_changed" in summary) rulesTake(summary); }
    catch (error) { /* the next ask tells */ }
  }
  /** Whether the run of this session still listens (/api/running); true when that is unknown. */
  async function stillListens() {
    try { return ((await call("running")).runs || []).some(run => run.name === S.path.split("/")[0]); }
    catch (error) { return true; }
  }
  function toBuffer(raw) {
    if (raw instanceof ArrayBuffer) return raw;
    if (ArrayBuffer.isView(raw)) return raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength);
    if (typeof raw === "string") { const b = atob(raw), u = new Uint8Array(b.length); for (let i = 0; i < b.length; i++) u[i] = b.charCodeAt(i); return u.buffer; }
    if (raw && typeof raw === "object") return Uint8Array.from(Object.values(raw)).buffer;
    return new ArrayBuffer(0);
  }
  /* The overview gives each rule its count and latest messages (in the answer of
     a look, about once a second); ALL the messages of a rule chosen are asked for in pages
     (loadRule), and while live the new ones with the hits. */
  function deltaSet() { return S.delta && S.kinds.delta !== false ? S.delta.set : null; }
  function ruleMessages() {
    if (!S.rule || !S.ruleSel) return null;
    return S.ruleMsgs ? S.ruleMsgs.list.subarray(0, S.ruleMsgs.n) : new Uint32Array(0);
  }
  /** The messages the filter shows (the Anomalies filter counts on; visibleOn). */
  function visibleNow() { return visibleOn(S.shown, S.status, S.count, S.epoch, S.mode, S.kinds, ruleMessages(), deltaSet(), S.delta ? S.delta.version : 0); }
  /** Asks for the pages of the rule chosen from where its store stopped, one after the other,
      drawing as they come (at most every 150 ms), so that a rule of a million messages does not
      freeze the tab. */
  async function loadRule() {
    const store = S.ruleMsgs; if (!store || store.loading) return;
    store.loading = true;
    const gen = S.gen;
    let drawn = 0, waiting = false, first = store.n === 0;
    try {
      for (;;) {
        // From the end until the limit or the first message; then what comes after.
        const back = store.from === null || (store.from > 0 && store.n < store.limit);
        const page = await call(filterRequest(S.ruleSel), { path: S.path, ...ruleQuery(S.ruleSel),
          ...(back ? { last: "1", ...(store.from === null ? {} : { to: store.from }) } : { from: store.to }) });
        if (S.ruleMsgs !== store || S.gen !== gen) return;  // another rule, or none, or numbered again meanwhile
        const before = store.n, had = store.from !== null;
        if (back) addLatest(store, page); else addPage(store, page);
        waiting = waiting || store.n !== before || !had;  // The first page also when empty (its count: 0 messages)
        const finished = store.done && !(store.from > 0 && store.n < store.limit);
        if (waiting && (Date.now() - drawn > 150 || finished)) {
          drawn = Date.now(); waiting = false;
          // a later page (older or newer messages of the rule) does not move the selection, and the
          // rows seen stay where they are (S.anchor) unless the tab follows the live session
          const anchor = !first && !(S.live && S.follow) ? topAnchor() : null;
          S.visible = visibleNow();
          if (first && S.visible.length) { first = false; render(false); placeInList(); }
          else { if (anchor) { S.anchor = anchor; need({ scroll: "anchor" }); } render(false); }
        }
        if (finished) break;
      }
    } catch (e) { /* the next look asks again */ } finally { store.loading = false; }
  }
  function stateOf() {
    const c = counts();
    return { path: S.path, sel: S.sel, number: S.sel, ts: S.sel >= 0 ? S.ts[S.sel] : null, count: S.count, live: S.live, running: S.running,
             warnings: c[1], errors: c[2], unmatched: c[3], dropped: c.drop, info: S.info, rule: S.rule, first: S.first };
  }
  /** The counts of the chips. Counted on from the last time (tallyOn); all again after a reset. */
  function counts() {
    return timed(LT, "counts", () => {
      const t = tallyOn(S.tally, S.status, S.count, S.epoch), c = { 1: t[1], 2: t[2], 3: t[3], drop: S.dropped };
      return c;
    });
  }

  async function rowOf(n) {
    const b = Math.floor(n / BLOCK);
    const known = S.rows.get(b);
    if (S.asked.has(b) || (known && known.has(n))) return;
    S.asked.add(b);  // until the next poll: a block is asked for at most once per poll
    const gen = S.gen;
    try {
      const answer = await call("rows", { path: S.path, from: b * BLOCK, to: Math.min(S.count, (b + 1) * BLOCK) });
      if (gen !== S.gen) return;  // numbered again meanwhile
      const block = S.rows.get(b) || new Map(); for (const r of answer.rows) block.set(r.n, r);
      S.rows.set(b, block);
      need({ rows: true });
    } catch (e) { S.asked.delete(b); }
  }
  const rowData = n => { const b = S.rows.get(Math.floor(n / BLOCK)); return b ? b.get(n) : undefined; };

  /* ---------------- rendering ---------------- */
  /* What changed is marked (need) and drawn once in the next animation frame
     (frame): an answer of a look only marks; an action of the user draws at once (render, or
     need and frame). A frame reads the sizes first and then writes, so that the page is laid out
     once; the bar and the texts are written only when they changed; the rows that did not change
     stay (rowsInto). */
  const vlen = () => S.visible ? S.visible.length : S.count;
  const at = i => S.visible ? S.visible[i] : i;
  const posOf = n => S.visible ? lowerBound(S.visible, n) : n;
  let dirty = {}, frameId = 0, messageTimer = null, messageAt = -Infinity;
  /** Marks what must be drawn ({all, bar, timeline, rows, hits, pill, message, scroll: "end" | "center" | "near"}); drawn in the next frame. */
  function need(what) {
    for (const [k, v] of Object.entries(what)) if (v) dirty[k] = v;
    if (!frameId) frameId = requestAnimationFrame(() => { frameId = 0; frame(); });
  }

  /** The name of the tab's run: demo@5005. */
  function tabName() {
    return S.info ? `${S.info.protocol || (S.path.split("/")[0] || "").split("@")[0]}@${S.info.port || (S.path.split("@")[1] || "").split("/")[0]}` : S.path.split("/")[0];
  }
  /** Draws everything now (an action of the user, or the end of the session). */
  function render(first) {
    need({ all: true, scroll: first || (S.live && S.follow) ? (S.live && S.follow ? "end" : "center") : null });
    frame();
  }
  /** Draws what was marked. */
  function frame() {
    if (frameId) { cancelAnimationFrame(frameId); frameId = 0; }
    const d = dirty, all = d.all; dirty = {};
    timed(LT, "draw", () => {
      // The sizes first (reading them after a write would lay the page out again).
      const list = $("list"), cv = /** @type {HTMLCanvasElement} */ ($("tl"));
      const height = list.clientHeight || 400, W = cv.clientWidth, H = cv.clientHeight;
      S.listHeight = height;
      if (all || d.bar) timed(LT, "bar", drawBar);
      if (all || d.bar || d.live) drawLive();
      const geo = listGeometry(vlen(), ROW, height);
      const spacer = $("spacer"), want = `${geo.spacer}px`;
      if (spacer.style.height !== want && !S.error) spacer.style.height = want;
      let top = list.scrollTop;
      if (d.scroll) {
        const target = scrollTarget(d.scroll, geo, top, height);
        if (target !== null && Math.abs(target - top) >= 1) { list.scrollTop = target; top = list.scrollTop; }
      }
      if (all || d.rows || d.scroll) timed(LT, "rows", () => drawRows(geo, top, height));
      if (all || d.timeline) timed(LT, "timeline", () => drawTimeline(W, H));
      if (d.hits || (all && hitsChanged())) timed(LT, "hits", drawHits);
      if (all || d.pill) drawPill();
      if (S.error) renderError();
    });
    if (d.message) {
      // Following live, the message is drawn at most every MESSAGE_MS (a message of many fields
      // costs more than the rest of a look); the latest one is shown at most that late.
      const wait = S.live && S.follow ? MESSAGE_MS - (performance.now() - messageAt) : 0;
      if (wait > 0) { if (!messageTimer) messageTimer = setTimeout(() => { messageTimer = null; need({ message: true }); }, wait); }
      else drawMessage();
    }
  }
  /** Where the list scrolls to: the end, the selected message in the middle, or just into view. */
  function scrollTarget(where, geo, top, height) {
    if (where === "end") return Math.max(0, geo.spacer - height);
    if (where === "anchor") {  // The rows seen stay where they were
      const anchor = S.anchor; S.anchor = null;
      if (!anchor) return null;
      return geo.scroll(posOf(anchor.n) * ROW + anchor.offset);
    }
    if (S.sel < 0) return null;
    const y = posOf(S.sel) * ROW, seen = geo.at(top);
    if (where === "center") return geo.scroll(y - height / 2);
    if (y < seen) return geo.scroll(y);
    if (y + ROW > seen + height) return geo.scroll(y + ROW - height);
    return null;
  }
  /** The bar: its buttons are written when they change, its numbers when they change. */
  function drawBar() {
    const c = counts();
    // The saved run the session was started from ("lab, line 1"); nothing when there is none.
    const origin = S.info && S.info.saved ? `${String(S.info.saved.file || "").replace(/\.run$/, "")}, line ${S.info.saved.line}` : "";
    // A live tab's rate, time since the last datagram and source (drawLive).
    const html = `${S.live ? '<span class="live" data-live>● LIVE</span>' : ""}<span class="name">${esc(tabName())}</span>
      <span class="mut" title="${esc(S.path.split("/")[1] || "")}">${esc(S.date || S.path.split("/")[1] || "")}</span>${origin ? `<span class="mut">${esc(origin)}</span>` : ""}
      <span class="mut"><span data-num="count"></span> messages</span>${S.live ? '<span class="mut" data-rate title="Messages a second over the last 2 s"></span><span class="mut" data-last></span><span class="mut" data-from title="The source of the last datagram"></span>' : ""}${!S.live && S.info && !S.info.end && !S.running && !S.gone ? '<span class="mut">(not ended properly)</span>' : ""}
      <span class="sp"></span>
      <button class="chip" data-a="key" data-v="f" title="Chart a field of this session in the SIRR Field panel (f)">∿ Chart a field</button>
      <button class="chip" data-a="key" data-v="w" title="What changes in this session, in the SIRR Field panel (w)">What changes</button>
      <span class="seg" role="group" aria-label="Show"><button data-a="mode" data-v="all" aria-pressed="${S.mode === "all" && !S.rule}" title="All messages (a)">All</button><button data-a="mode" data-v="anom" aria-pressed="${S.mode === "anom" || (!!S.rule && !isValueFilter(S.ruleSel))}" title="Anomalies only (a)">Anomalies</button></span>
      ${S.rule ? `<button class="chip rule" data-a="clearRule" title="${isValueFilter(S.ruleSel) ? `Only the messages in which ${esc(S.ruleSel.field)} has this value. ` : ""}Show all again (Esc)">${esc(filterChip(S.rule, S.ruleSel))}</button>${filterNote(S.ruleMsgs, S.ruleSel) ? `<span class="mut" id="ruleNote">${esc(filterNote(S.ruleMsgs, S.ruleSel))}</span>` : ""}` : ""}
      ${rulesNotice(S.running, S.rulesChanged, S.rulesProblem)}<button class="chip" data-a="kind" data-v="1" aria-pressed="${S.kinds[1]}"><i style="background:var(--warn)"></i>Warnings <span data-num="1"></span></button>
      <button class="chip" data-a="kind" data-v="2" aria-pressed="${S.kinds[2]}"><i style="background:var(--err)"></i>Errors <span data-num="2"></span></button>
      ${c[3] ? `<button class="chip" data-a="kind" data-v="3" aria-pressed="${S.kinds[3]}"><i style="background:var(--unm)"></i>Unmatched <span data-num="3"></span></button>` : ""}
      <button class="chip" data-a="kind" data-v="drop" aria-pressed="${S.kinds.drop}"><i style="background:var(--drop)"></i>Dropped <span data-num="drop"></span></button>
      ${S.delta ? `<button class="chip" data-a="deltaOff" title="Changes as anomalies (d): the changes of ${esc(S.delta.field)} count as anomalies. Click: no more."><i style="background:var(--acc)"></i>Changes of ${esc(S.delta.field)} ${S.delta.total > S.delta.set.size ? `: the latest ${S.delta.set.size.toLocaleString("en-US")} of ${S.delta.total.toLocaleString("en-US")}` : S.delta.set.size.toLocaleString("en-US")} ✕</button>` : ""}`;
    const bar = $("bar");
    if (html !== S.barHtml) { S.barHtml = html; bar.innerHTML = html; S.barNums = {}; }
    const nums = { count: S.count, 1: c[1], 2: c[2], 3: c[3], drop: c.drop };
    for (const el of bar.querySelectorAll("[data-num]")) {
      const k = el.getAttribute("data-num"), text = nums[k].toLocaleString("en-US");
      if (S.barNums[k] !== text) { S.barNums[k] = text; el.textContent = text; }
    }
    const warnChip = bar.querySelector('[data-a="kind"][data-v="1"]');  // D-52: an amber pill above zero
    if (warnChip && warnChip.classList.contains("has") !== c[1] > 0) warnChip.classList.toggle("has", c[1] > 0);
    if (S.right !== S.rightSet) { S.rightSet = S.right; document.body.style.setProperty("--right", S.right + "px"); }
  }
  /** The live part of the bar, written only where its text changed. */
  function drawLive() {
    const bar = $("bar"), badge = bar.querySelector("[data-live]");
    if (!badge) return;
    const start = S.info && S.info.start ? Date.parse(String(S.info.start).replace(/(\.\d{3})\d+/, "$1")) * 1000 : 0;
    const timeout = S.noDataAfter === undefined ? null : S.noDataAfter;
    const t = liveBar(liveNow(S.ts, S.count, Date.now() * 1000, start || 0, timeout), S.source);
    const put = (el, text) => { if (el && el.textContent !== text) el.textContent = text; };
    put(badge, t.badge);
    if (badge.classList.contains("nodata") !== t.warn) {
      badge.classList.toggle("nodata", t.warn);
      badge.title = t.warn ? `No datagram for ${timeout} s or more (the run's no_data_timeout_seconds)` : "";
    }
    put(bar.querySelector("[data-rate]"), t.rate); put(bar.querySelector("[data-last]"), t.last); put(bar.querySelector("[data-from]"), t.from);
  }
  /* In the list's spacer, not instead of it: 0.23.1 replaced the list's content, so after one
     failed answer nothing could be drawn again, and the end of a live session was not told
     to VS Code (the tab kept "· live"). */
  function renderError() { const spacer = $("spacer"); spacer.style.height = "auto"; spacer.innerHTML = `<div class="err">${esc(S.error)}</div>`; S.drawn.clear(); S.listNote = true; }

  /** The rows in view (and 10 before and after) at scroll position `top`; only the rows that
      changed are written. Without arguments: at the list's scroll position now. */
  function drawRows(geo, top, height) {
    const list = $("list"), spacer = $("spacer");
    height = height || list.clientHeight || 400;
    geo = geo || listGeometry(vlen(), ROW, height);
    top = top === undefined ? list.scrollTop : top;
    S.drawnTop = top;
    const seen = geo.at(top);
    const first = Math.max(0, Math.floor(seen / ROW) - 10), last = Math.min(vlen(), Math.ceil((seen + height) / ROW) + 10);
    const rows = [], made = new Map(), ended = S.loaded && !S.running;
    for (let i = first; i < last; i++) {
      const n = at(i), r = rowData(n);
      if (!r && S.status[n] !== undefined) rowOf(n);
      // The html of a row is made again only when its data, its selection or its mark changed.
      const sel = n === S.sel, cmp = n === S.cmp, delta = Boolean(S.delta && S.delta.set.has(n)), old = S.rowHtml.get(n);
      let html = old && old.r === r && old.sel === sel && old.cmp === cmp && old.delta === delta && old.ts === S.ts[n] && old.st === S.status[n] && old.ended === ended ? old.html : null;
      if (html === null) {
        let [cls, mark, text] = rowSummary(S.status[n], r);
        if (!mark && delta) { cls = "c"; mark = "Δ"; }
        // Its menu (Replay from #N… only when the session has ended)
        const ctx = menuContext("row", { session: S.path, n, ts: S.ts[n], row: rowCopyText(n, S.ts[n], mark, text), sirrEnded: ended });
        html = `<div class="row ${sel ? "sel" : ""}${cmp ? " cmp" : ""}" data-n="${n}" data-vscode-context="${esc(ctx)}"><span>#${(n + 1).toLocaleString("en-US")}</span><span class="t">${timeText(S.ts[n])}</span><span class="mk ${cls}">${mark}</span><span class="s ${cls}" title="${esc(text)}">${esc(text)}</span></div>`;
      }
      made.set(n, { r, sel, cmp, delta, ts: S.ts[n], st: S.status[n], ended, html });
      rows.push([n, Math.round(top + i * ROW - seen), html]);
    }
    S.rowHtml = made;
    if (LT.on && S.live && S.follow && last > first) timesSet(LT, "age", Date.now() - S.ts[at(last - 1)] / 1000);  // drawn in this frame: painted at its end
    if (!rows.length) {
      S.drawn.clear(); S.listNote = true;
      spacer.innerHTML = S.count ? '<div class="empty">No message in this filter.</div>' : `<div class="empty">${S.live ? "No message yet. SIRR records every datagram that arrives." : "This session has no message."}</div>`;
      return;
    }
    if (S.listNote) { spacer.textContent = ""; S.listNote = false; S.drawn.clear(); }
    rowsInto(spacer, S.drawn, rows);
  }
  /** Scrolls the list so that the selected message is seen (or to the end) and draws its rows now. */
  function scrollToSel(where) { need({ scroll: where }); frame(); }
  function drawPill() {
    const n = S.live && !S.follow ? S.count - S.pausedAt : 0, pill = $("pill");
    const hidden = !(S.live && !S.follow), text = n > 0 ? `↓ ${n.toLocaleString("en-US")} new` : "↓ latest";
    if (pill.hidden !== hidden) pill.hidden = hidden;
    if (pill.textContent !== text) pill.textContent = text;
  }
  /* The colours of the theme, read once (reading a computed style after a write lays the page
     out); read again when VS Code changes the theme (the body's class and style). */
  let colors = {};
  new MutationObserver(() => { colors = {}; need({ timeline: true }); }).observe(document.body, { attributes: true, attributeFilter: ["class", "style"] });
  function color(name) { return colors[name] || (colors[name] = getComputedStyle(document.body).getPropertyValue(name).trim() || "#888"); }
  /** The timeline: its marks from the time bins (timelineOn, media/look.js), counted on; at most
      TL_BINS marks of each kind are drawn, however long the session. */
  function drawTimeline(W, H) {
    const cv = /** @type {HTMLCanvasElement} */ ($("tl")), dpr = window.devicePixelRatio || 1;
    if (W === undefined) { W = cv.clientWidth; H = cv.clientHeight; }
    const w = Math.max(1, Math.round(W * dpr)), h = Math.max(1, Math.round(H * dpr));
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }  // a new size clears it
    const g = cv.getContext("2d"); if (!g) return;
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    if (!S.count && !S.drops.length) return;
    let start = S.count ? S.ts[0] : Infinity, end = S.count ? S.ts[S.count - 1] : -Infinity;
    for (const d of S.drops) { start = Math.min(start, d.ts); end = Math.max(end, d.ts); }
    const span = Math.max(1, end - start), X = t => 1 + (t - start) / span * (W - 3);
    const rule = S.rule && S.ruleMsgs ? { id: S.ruleMsgs, list: ruleMessages() } : S.rule ? { id: "none", list: new Uint32Array(0) } : null;
    const B = timelineOn(S.bins, S.ts, S.status, S.count, S.epoch, rule, S.delta ? { id: S.delta.id, list: S.delta.list } : null);
    const used = Math.min(TL_BINS, Math.floor((end - B.start) / B.width) + 1), step = B.width / span * (W - 3);
    for (const s of [1, 3, 2]) {  // errors on top
      if (!S.kinds[s]) continue;
      g.fillStyle = color(s === 1 ? "--warn" : s === 2 ? "--err" : "--unm");
      const lane = B.kinds.subarray(s * TL_BINS, s * TL_BINS + used);
      for (let b = 0; b < used; b++) if (lane[b]) g.fillRect(Math.floor(X(B.start + b * B.width)), 6, Math.max(2, step), H - 16);
    }
    if (S.delta) { g.fillStyle = color("--acc"); for (let b = 0; b < used; b++) if (B.marks[b]) g.fillRect(Math.floor(X(B.start + b * B.width)), H - 9, Math.max(1.5, step), 7); }
    if (S.kinds.drop) { g.fillStyle = color("--drop"); for (const d of S.drops) g.fillRect(Math.floor(X(d.ts)), H - 9, 3, 7); }
    if (S.sel >= 0 && S.sel < S.count) { g.fillStyle = color("--acc"); g.fillRect(Math.floor(X(S.ts[S.sel])), 0, 2, H); }
    cv.dataset.start = String(start); cv.dataset.span = String(span);
  }
  /** Whether what the Rule hits line and view show changed since they were drawn (the list costs about 2 ms with many rules). */
  function hitsChanged() {
    const key = [S.hits, S.hitsInfo, S.rule, S.info && S.info.rules ? S.info.rules.length : -1];
    return !S.hitsKey || key.some((k, i) => k !== S.hitsKey[i]);
  }
  /** The one line of the rule hits (hitsLine; a click or Enter on it: the Rule hits view), and
      the whole list to the extension for that view (the overview lists the rules
      most hit, at most 200 within 60 KB; the others are counted), with the rule that filters. */
  function drawHits() {
    S.hitsKey = [S.hits, S.hitsInfo, S.rule, S.info && S.info.rules ? S.info.rules.length : -1];
    const info = S.hitsInfo || {}, noRules = Boolean(S.info && S.info.rules && S.info.rules.length === 0);
    const line = hitsLine(S.hits, info, noRules);
    const html = line.link
      ? `<button class="hitline" data-a="ruleHits" title="${esc(line.tip)}"><span class="lb">${esc(line.text)}</span><span class="n badge w">${line.total.toLocaleString("en-US")}</span></button>`
      : `<div class="note">${esc(line.text)}</div>`;
    if (html !== S.hitsHtml) { S.hitsHtml = html; $("hits").innerHTML = html; }  // unchanged: not rewritten (no flicker)
    const rule = S.ruleSel && S.ruleSel.rule ? S.rule : null;
    post({ type: "hits", path: S.path, hits: S.hits, info: { rules: info.rules, more: info.more, other: info.other }, rule, noRules });
  }

  /* ---------------- the message ---------------- */
  let messageNo = 0;
  /* D-55: the elements of the message panel kept between its draws (panelReconcile). Whatever
     else writes the panel (the structure, an error) empties `kept`, and the next draw builds it. */
  const P = { kept: new Map(), order: [], drawnFor: -1, parser: document.createElement("template") };
  function msgHtml(html) { P.kept = new Map(); P.order = []; P.drawnFor = -1; $("msg").innerHTML = html; }
  /** The Bytes view gets the message this tab has (its own /api/message answer, or
      the one of a look): no request of its own, and each message once. */
  function sendBytes() {
    if (!S.bytesWanted) return;
    const n = S.message ? S.messageFor : -1;
    if (S.bytesSent === S.message && S.bytesSentFor === n) return;
    S.bytesSent = S.message; S.bytesSentFor = n;
    post(n >= 0 ? { type: "message", n, record: bytesPart(S.message.record) } : { type: "message", n: -1 });
  }
  async function showMessage(n) {
    const my = ++messageNo;
    if (n < 0 || n >= S.count) {
      S.message = null; S.messageFor = -1; sendBytes();
      showStructure(my);
      return;
    }
    let answer;
    const gen = S.gen;
    try { answer = parseExactJson(await call("message", { path: S.path, n }, "text")); } catch (e) { if (my === messageNo) msgHtml(`<div class="err">${esc(e.message)}</div>`); return; }
    if (my !== messageNo || gen !== S.gen) return;
    S.message = answer; S.messageFor = n;
    if (F.words.length && !(S.live && S.follow)) F.scroll = true;  // D-53: another message chosen: its current match is seen
    drawMessage();
    sendBytes();
  }

  /* D-53 point 1: no message: the structure of the session's protocol(s) from its schema, asked
     once a protocol (/api/schema); the unmatched session of a port keeps the note alone. */
  const schemas = new Map();
  function schemaOf(protocol) {
    if (!schemas.has(protocol)) {
      schemas.set(protocol, call("schema", { protocol }).then(answer => ({ tree: schemaTree(answer && answer.fields) }),
                                                            error => { schemas.delete(protocol); return { error: String(error && error.message || error) }; }));
    }
    return schemas.get(protocol);
  }
  async function showStructure(my) {
    const note = S.count ? "No message selected." : "No message yet.", protocols = protocolsOf(S.info, S.path);
    S.noMessage = true;
    if (!S.structure || S.structure.note !== note || S.structure.names !== protocols.join(",")) {
      S.structure = null;
      $("msgTitle").textContent = protocols.length ? structureTitle(protocols) : "Message";
      msgHtml(`<div class="note">${note}</div>`);
      findDraw();
    }
    if (!protocols.length) return;
    const got = await Promise.all(protocols.map(schemaOf));
    if (my !== messageNo) return;  // a message (or another state) meanwhile
    S.structure = { note, names: protocols.join(","), protocols: protocols.map((name, i) => ({ name, ...got[i] })) };
    drawStructure();
  }
  function drawStructure() {
    const st = S.structure; if (!st || S.message) return;
    findUpdate(st, () => structureRows(st.protocols.map(pr => ({ name: pr.name, tree: pr.tree || [] }))));
    const several = st.protocols.length > 1;
    $("msgTitle").textContent = structureTitle(st.protocols.map(pr => pr.name));
    let h = `<div class="minfo">${esc(st.note)} The fields of the protocol and their types:</div>`;
    for (const pr of st.protocols) {
      const key = `${pr.name}|`;
      let depth = 0;
      if (several) {
        const open = findOpen(key, S.structToggled, true);
        h += `<div class="f proto" style="padding-left:8px" data-sbranch="${esc(key)}"><span class="tw">${open ? "⌄" : "›"}</span><span class="k">${esc(pr.name)}</span></div>`;
        if (!open) continue;
        depth = 1;
      }
      if (pr.error) h += `<div class="note">The structure of ${esc(pr.name)} is not known: ${esc(pr.error)}</div>`;
      else if (!pr.tree.length) h += `<div class="note">${esc(pr.name)} has no fields.</div>`;
      else h += structureHtml(pr.tree, pr.name, depth, 0);
    }
    msgHtml(h);
    findDraw();
  }
  /** The rows of a structure: each field with its type; a structure (and `name[*]`) a branch. Each
      row has the menu of a field of the message panel, with the path as the schema writes it
      ([*] for every item) and `noMessage` (the menu leaves out what needs a message); a branch
      also `branch` (the menu leaves out what needs a value). */
  function structureHtml(nodes, protocol, depth, level) {
    let h = "";
    for (const node of nodes) {
      const key = `${protocol}|${node.path}`, pad = `padding-left:${8 + depth * 14}px`, branch = node.children.length > 0;
      const ctx = esc(menuContext("field", { session: S.path, field: node.path, noMessage: true, ...(branch ? { branch: true } : {}) }));
      const open = branch && findOpen(key, S.structToggled, level === 0);
      h += `<div class="f${findMark(key)}" style="${pad}" ${branch ? `data-sbranch="${esc(key)}"` : `data-spath="${esc(node.path)}"`} data-vscode-context="${ctx}" title="${esc(node.path)}">`
        + `<span class="tw">${branch ? open ? "⌄" : "›" : ""}</span><span class="k">${esc(node.name)}</span><span class="v ty">${esc(node.type)}</span></div>`;
      if (open) h += structureHtml(node.children, protocol, depth + 1, level + 1);
    }
    return h;
  }

  /* D-53 point 2: the search box (findWords, findOn). Its matches are found again only when the
     tree drawn (S.message, S.structure) or the words change, not at each draw. */
  /** Finds the matches in the tree `source` (its rows made by `makeRows` when it is new). */
  function findUpdate(source, makeRows) {
    if (!F.words.length) { F.source = null; F.rows = []; F.found = findOn([], []); F.foundFor = null; F.cur = 0; F.at = null; return; }
    const fresh = F.source !== source;
    if (!fresh && F.foundFor === F.wordsKey) return;
    if (fresh) { F.source = source; F.rows = makeRows(); }
    const at = F.foundFor === F.wordsKey ? F.at : null;  // the same words in another tree: the same row when it agrees there
    F.found = findOn(F.rows, F.words); F.foundFor = F.wordsKey;
    const i = at === null ? -1 : F.found.matches.findIndex(r => r.key === at);
    F.cur = i >= 0 ? i : 0;
    F.at = F.found.matches.length ? F.found.matches[F.cur].key : null;
  }
  /** Whether a branch is open: while searching, as the user set it then, or open when it holds a
      match; else as the user set it (`own`), or `byDefault`. */
  function findOpen(key, own, byDefault) {
    if (F.words.length && key in F.toggled) return F.toggled[key];
    if (F.words.length && F.found.open.has(key)) return true;
    return key in own ? own[key] : byDefault;
  }
  /** The classes of a row that agrees (fm), and of the current match (fcur). */
  function findMark(key) { return !F.found.keys.has(key) ? "" : key === F.at ? " fm fcur" : " fm"; }
  /** After a draw of the panel: the counter, and the current match into view (when wanted). */
  function findDraw() {
    if (!S.message && !S.structure) { F.source = null; F.rows = []; F.found = findOn([], []); F.foundFor = null; F.cur = 0; F.at = null; }
    const count = F.found.matches.length, text = findCountText(F.cur, count, F.words.length > 0);
    if (text !== F.countText) {
      F.countText = text;
      const counter = $("findCount"); counter.textContent = text; counter.classList.toggle("none", F.words.length > 0 && !count);
      $("findPrev").disabled = $("findNext").disabled = count === 0;
    }
    if (!F.scroll) return;
    F.scroll = false;
    const msg = $("msg"), el = msg.querySelector(".fcur");
    if (!el) return;
    const box = msg.getBoundingClientRect(), r = el.getBoundingClientRect();
    if (r.top < box.top || r.bottom > box.bottom) msg.scrollTop += r.top - box.top - (box.height - r.height) / 2;  // in the middle
  }
  /** The message panel drawn again (the box changed). */
  function drawPanel() { if (S.message) drawMessage(); else if (S.structure) drawStructure(); else findDraw(); }
  /** The text of the box changed. */
  function findSet(text) {
    const words = findWords(text), key = words.join(" ");
    if (key === F.wordsKey) return;  // a space more: nothing changes
    F.words = words; F.wordsKey = key; F.at = null; F.toggled = {}; F.scroll = words.length > 0;
    drawPanel();
  }
  /** Enter (dir 1), Shift+Enter (-1), ↓ and ↑: the next or the previous match; both ends wrap. */
  function findGo(dir) {
    const matches = F.found.matches; if (!matches.length) return;
    F.cur = findStep(F.cur, matches.length, dir); F.at = matches[F.cur].key;
    for (const p of matches[F.cur].parents) delete F.toggled[p];  // a branch closed while searching opens for it
    F.scroll = true;
    drawPanel();
  }

  function drawMessage() { timed(LT, "message", drawMessageNow); }
  function drawMessageNow() {
    const n = S.messageFor, answer = S.message; if (!answer) return;
    messageAt = performance.now();
    S.structure = null; S.noMessage = false;
    const r = answer.record || {};
    // Compared with another message (S.cmp): its values take the place of the previous message's
    const comparing = S.cmp >= 0 && S.cmp !== n, ref = comparing && S.cmpMsg && S.cmpMsg.n === S.cmp && !S.cmpMsg.error ? S.cmpMsg.record : null;
    $("msgTitle").textContent = `Message #${(n + 1).toLocaleString("en-US")}${comparing ? ` ⇄ #${(S.cmp + 1).toLocaleString("en-US")}` : ""}`;
    cmpButton();
    if (S.removedNote && n !== S.sel) S.removedNote = "";
    const prev = comparing ? (ref ? leaves(ref.fields || ref.partial_fields) : null) : answer.previous ? leaves(answer.previous) : null;
    drawLit = comparing ? null : litFor(n, prev, r.fields ? leaves(r.fields) : null);
    const warned = {}; (r.warnings || []).forEach(w => { (warned[w.field] = warned[w.field] || []).push(w.message); });
    // D-55: the blocks of the panel, each with its key (a field's row: its path), the same html as before
    const blocks = [], seen = new Map();
    const add = (key, html) => { const k = seen.get(key) || 0; seen.set(key, k + 1); blocks.push({ key: k ? `${key}#${k}` : key, html }); };
    if (S.removedNote) add("removed", `<div class="note" id="removedNote">${esc(S.removedNote)}</div>`);
    add("info", `<div class="minfo">${timeText(S.ts[n])} · ${r.payload_size ?? S.length[n]} bytes · from ${esc(r.source_ip || "?")}:${esc(r.source_port ?? "")}</div>`);
    // D-55: the warnings one line, always there; their list below it while it is open
    const compared = prev && comparing ? compareLeaves(leaves(r.fields || r.partial_fields), prev) : null;
    if (S.cmp >= 0) add("compare", compareLine(n, compared));
    add("warnings", warningsLine(r.warnings, S.warnOpen));
    if (S.warnOpen) (r.warnings || []).forEach(w => { add(`w ${w.field} ${w.message}`, `<div class="alert w">⚠ ${esc(w.field)}: ${esc(w.message)}</div>`); });
    if (r.error) add("error", `<div class="alert e">✗ ${esc(r.error.kind)}: ${esc(r.error.message)}${r.error.offset != null ? ` (at byte ${r.error.offset})` : ""}${r.error.field_path ? ` · ${esc(r.error.field_path)}` : ""}</div>`);
    if (r.decode_status === "unmatched") add("unmatched", `<div class="alert u">≠ Unmatched: not a message of this protocol.</div>`);
    if (r.partial_fields) add("partial", `<div class="note">Fields read before the error:</div>`);
    const fields = r.fields || r.partial_fields;
    findUpdate(answer, () => messageRows(fields));  // D-53: only when the message or the words changed
    if (fields) tree(fields, "", 0, prev, warned, add);
    else if (!r.error && r.decode_status !== "unmatched") add("nofields", `<div class="note">No fields.</div>`);
    // The fields only the compared message has (an optional field, a longer array)
    if (compared) for (const p of compared.only.slice(0, 200))
      add(`only ${p}`, `<div class="f chg" style="padding-left:8px" title="${esc(`${p}: only in #${S.cmp + 1}`)}"><span class="tw"></span><span class="k">${esc(p)}</span><span class="v mut">—</span><span class="old">← ${esc(valueText(prev[p]))}</span></div>`);
    // The place is kept for a draw of the same message, and following live; not when the find box
    // scrolls to its match, nor for another message chosen (its scroll as before).
    msgPut(blocks, !F.scroll && (P.drawnFor === n || (S.live && S.follow)));
    P.drawnFor = n;
    findDraw();
  }
  /** The line of a comparison above the tree: what is compared, the time between, how many fields differ. */
  function compareLine(n, compared) {
    const N = x => (x + 1).toLocaleString("en-US"), off = `<button class="ib" data-a="compareOff" title="End the comparison (Esc)" aria-label="End the comparison (Esc)">✕</button>`;
    let text;
    if (S.cmp === n) text = `#${N(n)} is marked for compare: select another message (or Ctrl+click its row) to compare it with this one.`;
    else if (S.cmpMsg && S.cmpMsg.n === S.cmp && S.cmpMsg.error) text = `#${N(S.cmp)} could not be read: ${S.cmpMsg.error}`;
    else if (!compared) text = `Compared with #${N(S.cmp)}…`;
    else {
      const d = compared.differ, o = compared.only.length;
      text = `Compared with #${N(S.cmp)} (${compareTime(S.ts[n] - S.ts[S.cmp])}; ← its values) · ${d ? `${d.toLocaleString("en-US")} field${d === 1 ? "" : "s"} differ${d === 1 ? "s" : ""}` : "no field differs"}${o ? ` · ${o.toLocaleString("en-US")} only in #${N(S.cmp)}` : ""}`;
    }
    return `<div class="cmpline"><span class="lb">⇄ ${esc(text)}</span>${off}</div>`;
  }
  /** Ctrl+click a row, ⇄, Select for compare: message `n` is compared with the selected one; the
      same message again ends the comparison. The selected message and the keys stay as they are. */
  function compareWith(n) {
    if (!(n >= 0 && n < S.count) || n === S.cmp) { compareOff(); return; }
    S.cmp = n; S.cmpMsg = null;
    need({ rows: true }); frame();
    if (S.message) drawMessage();
    compareLoad(n);
  }
  function compareOff() {
    if (S.cmp < 0) return false;
    S.cmp = -1; S.cmpMsg = null;
    need({ rows: true }); frame();
    if (S.message) drawMessage(); else cmpButton();
    return true;
  }
  /** ⇄ in the Message header is pressed while a message is compared. */
  function cmpButton() { const b = $("cmpBtn"); if (b) b.classList.toggle("on", S.cmp >= 0); }
  async function compareLoad(n) {
    const gen = S.gen;
    let got;
    try { got = { n, record: parseExactJson(await call("message", { path: S.path, n }, "text")).record || {} }; }
    catch (e) { got = { n, record: {}, error: String(e && e.message || e) }; }
    if (gen !== S.gen || S.cmp !== n) return;  // numbered again, or another message meanwhile
    S.cmpMsg = got;
    if (S.message) drawMessage();
  }
  /** The blocks into the panel in place; with `keepPlace`, the block at its top stays where it is. */
  function msgPut(blocks, keepPlace) {
    const box = $("msg");
    let anchor = null, edge = 0;
    if (keepPlace && P.order.length && box.scrollTop > 0) {
      edge = box.getBoundingClientRect().top + box.clientTop;
      const rect = i => P.kept.get(P.order[i]).el.getBoundingClientRect();
      anchor = anchorTake(P.order, i => rect(i).top, i => rect(i).bottom, edge);
    }
    // the html of the blocks new or changed, parsed at once
    const fresh = blocks.filter(b => { const old = P.kept.get(b.key); return !old || old.html !== b.html; });
    P.parser.innerHTML = fresh.map(b => b.html).join("");
    const parsed = new Map(), nodes = P.parser.content.children;
    if (nodes.length !== fresh.length) { msgHtml(blocks.map(b => b.html).join("")); return; }  // never: one element a block
    fresh.forEach((b, i) => parsed.set(b.key, nodes[i]));
    const done = panelReconcile(box, P.kept, blocks, b => parsed.get(b.key), (el, b) => morph(el, parsed.get(b.key)));
    P.kept = done.kept; P.order = blocks.map(b => b.key);
    P.parser.innerHTML = "";
    if (anchor) {
      const shift = anchorShift(anchor, key => { const k = P.kept.get(key); return k ? k.el.getBoundingClientRect().top : null; }, edge);
      if (Math.abs(shift) >= 0.5) box.scrollTop += shift;
    }
  }
  function branchHas(value, path, prev, warned) {
    const l = leaves(value, path);
    return Object.keys(l).some(p => (prev && JSON.stringify(prev[p]) !== JSON.stringify(l[p])) || warned[p] || (drawLit && drawLit.has(p)));
  }
  /* Following live, a changed field stays lit for LIT_DRAWS draws of the
     panel after its last change in any message (the rows of the messages since the last draw,
     and the drawn message compared whole with the one before it); with no new message the panel
     is drawn again every MESSAGE_MS until nothing is lit, as the terminal refreshes. Paused or
     ended: only what changed in the message shown, as before (null). */
  let drawLit = null, litTimer = null;
  function litFor(n, prev, now) {
    if (!(S.live && S.follow)) { S.lit.clear(); S.litN = -1; clearTimeout(litTimer); return null; }
    if (n !== S.litN) {
      const changed = S.litN >= 0 && S.litN < n ? rowsChanged(rowData, Math.max(S.litN + 1, n - LIT_ROWS), n - 1) : new Set();
      if (now) for (const p of changedLeaves(prev, now)) changed.add(p);
      litStep(S.lit, changed);
      S.litN = n;
      litFade();
    }
    return S.lit;
  }
  /** The next draw without a new message, while a field is lit. */
  function litFade(delay = MESSAGE_MS) {
    clearTimeout(litTimer);
    if (!S.lit.size) return;
    litTimer = setTimeout(() => {
      if (!(S.live && S.follow) || !S.message || !S.lit.size) return;
      const wait = MESSAGE_MS - (performance.now() - messageAt);
      if (wait > 5) { litFade(wait); return; }  // the panel was drawn meanwhile
      litStep(S.lit, []);
      drawMessage();
      litFade();
    }, delay);
  }
  /** The rows of the tree, each given to `add(key, html)` (D-55: a branch's key "b path", a field's "f path"). */
  function tree(value, path, depth, prev, warned, add) {
    const entries = Array.isArray(value) ? value.map((v, i) => [`[${i}]`, v, `${path}[${i}]`]) : Object.entries(value).filter(([k]) => k !== "_raw").map(([k, v]) => [k, v, path ? `${path}.${k}` : k]);
    for (const [label, v, p] of entries) {
      const pad = `padding-left:${8 + depth * 14}px`;
      if (v && typeof v === "object" && !isEnum(v) && !(Array.isArray(v) && !v.length)) {
        // D-53: while searching, a branch that holds a match is open (findOpen; the user's own state stays in S.toggled)
        const open = F.words.length && (p in F.toggled || F.found.open.has(p)) ? findOpen(p, S.toggled, true)
          : p in S.toggled ? S.toggled[p] : (depth === 0 || branchHas(v, p, prev, warned));
        // D-53 point 3: a branch has the menu of a field, less what needs a value (`branch`)
        const ctx = esc(menuContext("field", { session: S.path, field: p, n: S.messageFor, branch: true }));
        add(`b ${p}`, `<div class="f${findMark(p)}" style="${pad}" data-branch="${esc(p)}" data-vscode-context="${ctx}"><span class="tw">${open ? "⌄" : "›"}</span><span class="k">${esc(label)}</span><span class="v mut">${Array.isArray(v) ? `${v.length} items` : ""}</span></div>`);
        if (open) tree(v, p, depth + 1, prev, warned, add);
        continue;
      }
      const changedNow = prev && p in prev ? JSON.stringify(prev[p]) !== JSON.stringify(v) : prev ? true : false;
      const changed = drawLit ? drawLit.has(p) : changedNow;  // Lit for four draws
      const bad = warned[p];
      // `n`, the message shown (the value filter takes its value from it)
      const ctx = esc(menuContext("field", { session: S.path, field: p, value: valueText(v), n: S.messageFor }));
      add(`f ${p}`, `<div class="f ${bad ? "bad" : changed ? "chg" : ""} ${S.focusPath === p ? "on" : ""}${findMark(p)}" style="${pad}" data-path="${esc(p)}" data-vscode-context="${ctx}" title="${esc(bad ? `${p}: ${bad.join("; ")}` : p)}"><span class="tw"></span><span class="k">${esc(label)}</span><span class="v">${esc(valueText(v))}</span>${changedNow && prev && p in prev ? `<span class="old">← ${esc(valueText(prev[p]))}</span>` : ""}<span class="acts"><button class="ib" data-a="chart" data-v="${esc(p)}" title="Chart this field (f)">∿</button></span></div>`);
    }
  }

  /* ---------------- actions ---------------- */
  function select(n, how = "near") {
    if (n < 0 || n >= S.count) return;
    if (S.visible && !S.visible.includes(n)) { S.rule = null; S.mode = "all"; S.visible = null; render(false); }
    S.sel = n; S.removedNote = "";
    if (S.live && S.follow && n < S.count - 1) { S.follow = false; S.pausedAt = S.count; }
    need({ rows: true, timeline: true, pill: true, scroll: how }); frame();
    showMessage(n);
    postState(true);
  }
  function move(delta) {
    const v = vlen(); if (!v) return;
    let i = S.sel < 0 ? 0 : posOf(S.sel) + delta;
    if (S.visible && S.sel >= 0 && S.visible[posOf(S.sel)] !== S.sel && delta > 0) i = posOf(S.sel);
    select(at(Math.max(0, Math.min(v - 1, i))));
  }
  function setFilter() {
    if (!S.rule) { S.ruleSel = null; S.ruleMsgs = null; }
    const key = S.ruleSel ? JSON.stringify(ruleQuery(S.ruleSel)) : null;
    if (key && (!S.ruleMsgs || S.ruleMsgs.key !== key)) { S.ruleMsgs = ruleStore(key); loadRule(); }
    S.visible = visibleNow(); render(false);
    placeInList();
  }
  /** After the list shown changed: the selection by filterSelection (following: the latest of the
      list, at the end, still following; else the selected message or the nearest one, centred).
      Not select(): that would end following and drop a filter that lacks the message. */
  function placeInList() {
    const following = S.live && S.follow;
    if (S.visible && !S.visible.length) return;  // a rule's messages still to come: nothing moves
    const n = filterSelection(S.visible, S.sel, following, S.count);
    if (n >= 0 && n !== S.sel) { S.sel = n; S.removedNote = ""; showMessage(n); postState(true); }
    need({ rows: true, timeline: true, pill: true, scroll: following ? "end" : "center" }); frame();
  }
  function follow() { S.follow = true; if (S.count) { S.sel = S.count - 1; showMessage(S.sel); } render(false); scrollToSel("end"); postState(true); }
  function next(dir) {
    const n = nextAnomaly(S.status, S.count, Math.max(0, S.sel), dir, S.kinds, S.rule ? S.visible : null, deltaSet());
    if (n < 0) { post({ type: "info", text: dir > 0 ? "No anomaly after this message." : "No anomaly before this message." }); return; }
    jump(n);
  }
  /* D-38 point 6: the jump keys. A jump (] [ ← → g n F8 Home End, a timeline
     click) keeps the place it left; Backspace goes back to it. */
  function jump(n, how = "center") {
    if (n < 0 || n >= S.count) return;
    if (n !== S.sel) placesPush(S.places, S.sel);
    select(n, how);
  }
  function goBack() { const n = placesBack(S.places, S.sel, S.count); if (n >= 0) select(n, "center"); }
  /** A short note in the page (a jump that found nothing). */
  let noteTimer = null;
  function say(text) {
    const note = $("note"); if (!note) return;
    note.textContent = text; note.hidden = false;
    clearTimeout(noteTimer); noteTimer = setTimeout(() => { note.hidden = true; }, 3000);
  }
  /** ← → (one second) and Shift+← Shift+→ (one minute): the first message at or after the time
      (forward), the last one at or before it (back); in the filter shown. */
  function timeJump(seconds) {
    if (S.sel < 0) return;
    const n = timeTarget(S.ts, S.count, S.sel, seconds * 1e6, S.visible);
    const span = Math.abs(seconds) >= 60 ? `${Math.abs(seconds) / 60} min` : `${Math.abs(seconds)} s`;
    if (n < 0) { say(seconds > 0 ? `No message ${span} later.` : `No message ${span} earlier.`); return; }
    jump(n);
  }
  /** ] and [: the next and the previous message in which the selected field changed, from the
      selected message (/api/chart-changes, a page of message numbers; the last page is kept). */
  let changeNo = 0;
  async function changeJump(dir) {
    const field = S.focusPath;
    if (!field) { say("Select a field first (click it in the message panel)."); return; }
    if (S.sel < 0) return;
    const from = S.sel, gen = S.gen, my = ++changeNo;
    let n = changeNear(S.changes, field, S.first, from, dir, S.count);
    if (n === undefined) {
      const slow = setTimeout(() => say(`Looking for the ${dir > 0 ? "next" : "previous"} change of ${field}…`), 300);
      let page;
      try {
        page = await call("chart-changes", { path: S.path, field, numbers: "1", first: S.first,
                                             ...(dir > 0 ? { from: from + 1 } : { last: "1", to: from }) });
      } catch (error) { if (my === changeNo) say(`${field}: ${error && error.message || error}`); return; }
      finally { clearTimeout(slow); }
      if (my !== changeNo || gen !== S.gen || S.focusPath !== field || S.sel !== from) return;  // another state meanwhile
      if (page.first !== undefined && page.first !== S.first) { say("The oldest messages were just removed for the disk limit; press again."); return; }
      S.changes = { field, first: S.first, from: page.from, to: page.to, count: page.count, list: page.changed || [] };
      n = changeNear(S.changes, field, S.first, from, dir, S.count);
    }
    if (n === undefined || n < 0) { say(dir > 0 ? `No later change of ${field}.` : `No earlier change of ${field}.`); return; }
    $("note").hidden = true;
    jump(n);
  }
  /** The tab's selected field (a click in the message panel, or charted): its row is marked. */
  function selectField(path) {
    if (S.focusPath === path) return;
    S.focusPath = path || null;
    if (S.message) drawMessage();
  }
  function allBranches(open) {
    F.toggled = {};  // D-53: while searching too, every branch as asked
    if (!S.message) {  // D-53: the structure
      if (!S.structure) return;
      for (const row of structureRows(S.structure.protocols.map(pr => ({ name: pr.name, tree: pr.tree || [] }))))
        for (const p of row.parents) S.structToggled[p] = open;
      if (!open) for (const pr of S.structure.protocols) S.structToggled[`${pr.name}|`] = true;  // several: each protocol stays open
      drawStructure(); return;
    }
    const r = S.message.record || {}, f = r.fields || r.partial_fields; if (!f) return;
    const walk = (v, p) => { if (v && typeof v === "object" && !isEnum(v)) { if (p) S.toggled[p] = open; (Array.isArray(v) ? v.map((x, i) => [x, `${p}[${i}]`]) : Object.entries(v).map(([k, x]) => [x, p ? `${p}.${k}` : k])).forEach(([x, q]) => walk(x, q)); } };
    walk(f, ""); drawMessage();
  }
  function command(name, arg) {
    if (name === "selectField") { selectField(arg); return; }  // Charted in SIRR Field
    if (name === "bytesWanted") { S.bytesWanted = Boolean(arg); S.bytesSent = null; S.bytesSentFor = -1; sendBytes(); return; }
    if (name === "keys") { keysToggle("session"); return; }  // SIRR: Show the keys
    if (!S.loaded && name !== "focus") { S.queue.push([name, arg]); return; }
    if (name === "next") next(1); else if (name === "prev") next(-1);
    else if (name === "nextChange") changeJump(1); else if (name === "prevChange") changeJump(-1);  // ] [
    else if (name === "toggleAnomalies") { S.mode = S.mode === "all" ? "anom" : "all"; S.rule = null; setFilter(); }
    else if (name === "goto") goTo(String(arg || ""));
    else if (name === "follow") { if (S.live) follow(); }
    else if (name === "expandAll") allBranches(true); else if (name === "collapseAll") allBranches(false);
    else if (name === "hit") { const id = String(arg || ""); S.rule = S.rule === id || !id ? null : id; S.ruleSel = S.rule ? { rule: id } : null; S.mode = S.rule ? "anom" : "all"; setFilter(); }  // a rule of the Rule hits view (again: off)
    else if (name === "rule") { S.rule = arg || null; S.ruleSel = S.rule ? { rule: S.rule } : null; S.mode = S.rule ? "anom" : "all"; setFilter(); }
    else if (name === "rules") {  // a section of a rules file (its CodeLens): every rule of the field (and condition)
      S.rule = arg ? arg.label : null; S.ruleSel = arg ? { field: arg.field, when: arg.when || "" } : null;
      S.mode = S.rule ? "anom" : "all"; setFilter();
    }
    else if (name === "valueFilter") {  // Show only messages with this value (null: off)
      S.rule = arg ? String(arg.label) : null; S.ruleSel = arg ? { field: String(arg.field), value: String(arg.value) } : null;
      S.mode = "all"; setFilter();
    }
    else if (name === "select") select(Number(arg), "center");
    else if (name === "compare") compareWith(Number(arg));  // Select for compare (a row's menu)
    else if (name === "selectTs") { const n = nearestTs(S.ts, S.count, Number(arg)); if (n >= 0) select(n, "center"); }
    else if (name === "delta") {
      // Numbers of another first data file than the tab's (one of the two did not
      // see a removal yet): not used; the Field panel sends them again.
      if (arg && arg.first !== undefined && arg.first !== null && S.first !== null && arg.first !== S.first) { post({ type: "deltaAgain" }); return; }
      // The new numbers only; when they do not follow the ones the tab has, all again.
      if (arg && arg.after !== undefined && arg.after !== null && !(S.delta && S.delta.field === arg.field && S.delta.last === arg.after)) { post({ type: "deltaAgain" }); return; }
      S.delta = deltaMore(S.delta, arg); setFilter();
    }
    else if (name === "pointAt") {  // The message a click on the chart at this time selects
      const n = nearestTs(S.ts, S.count, Number(arg && arg.ts));
      post({ type: "answer", id: arg && arg.id, data: n >= 0 ? { n, ts: S.ts[n] } : null });
    }
    else if (name === "focus") $("list").focus();
  }
  function goTo(text) {
    const t = text.trim(), what = parseGoTo(t);
    let n = -1;
    if (!what) n = -1;
    else if (what.kind === "time") {
      n = timeOfDayAt(S.ts, S.count, t);  // Times as numbers (09:12:14.250 and 9:12 too)
    } else if (what.kind === "number") n = Math.min(S.count, what.n + 1) - 1;
    // From the selected message, N messages (to the first or the last) or N seconds.
    else if (what.kind === "messages") n = S.count ? Math.max(0, Math.min(S.count - 1, Math.max(0, S.sel) + what.by)) : -1;
    else if (what.kind === "seconds") n = timeTarget(S.ts, S.count, S.sel, what.by * 1e6, null);
    if (n < 0) { post({ type: "info", text: `No message ${t} in this session.` }); return; }
    jump(n);
  }

  document.addEventListener("click", event => {
    const t = /** @type {HTMLElement} */ (event.target);
    const a = t.closest("[data-a]");
    if (a) {
      const v = a.getAttribute("data-v") || "";
      const act = a.getAttribute("data-a");
      if (act === "mode") { S.mode = v; S.rule = null; setFilter(); }
      else if (act === "kind") { S.kinds[v] = !S.kinds[v]; setFilter(); }
      else if (act === "clearRule") { S.rule = null; S.mode = "all"; setFilter(); }
      else if (act === "deltaOff") { S.delta = null; setFilter(); post({ type: "deltaOff" }); }
      else if (act === "chart") { S.focusPath = v; drawMessage(); post({ type: "field", path: v }); }
      else if (act === "warnings") {  // D-55: the list of the warnings opened or closed, and so for the next messages
        if (a.getAttribute("aria-disabled") === "true") return;
        S.warnOpen = !S.warnOpen; vscode.setState({ ...(vscode.getState() || {}), warnOpen: S.warnOpen }); drawMessage();
      }
      else if (act === "follow") follow();
      else if (act === "compare") { if (!compareOff()) compareWith(S.sel); }  // ⇄: the selected message is marked; again: off
      else if (act === "compareOff") compareOff();
      else if (act === "expand") allBranches(true); else if (act === "collapse") allBranches(false);
      else if (act === "ruleHits") post({ type: "ruleHits" });  // the line of the rule hits: the Rule hits view comes forward
      else if (act === "key") post({ type: "key", key: v });  // 0.23.4: the f and w keys as buttons (D: the panel comes forward)
      else if (act === "findNext") findGo(1); else if (act === "findPrev") findGo(-1);  // D-53: ↓ ↑ of the search box
      return;
    }
    const row = t.closest(".row");
    if (row) {
      // Ctrl+click (Cmd+click): compare that message with the selected one; the selection stays
      if (event.ctrlKey || event.metaKey) { if (S.sel < 0) select(Number(row.getAttribute("data-n"))); else compareWith(Number(row.getAttribute("data-n"))); }
      else select(Number(row.getAttribute("data-n")));
      $("list").focus(); return;
    }
    // D-53: while searching, a branch opened or closed is kept apart (F.toggled): the box emptied, the user's own come back
    const br = t.closest("[data-branch]"); if (br) { const p = br.getAttribute("data-branch") || ""; const cur = br.querySelector(".tw").textContent === "⌄"; (F.words.length ? F.toggled : S.toggled)[p] = !cur; drawMessage(); return; }
    const sb = t.closest("[data-sbranch]"); if (sb) { const p = sb.getAttribute("data-sbranch") || ""; const cur = sb.querySelector(".tw").textContent === "⌄"; (F.words.length ? F.toggled : S.structToggled)[p] = !cur; drawStructure(); return; }
    const f = t.closest("[data-path]"); if (f) { S.focusPath = f.getAttribute("data-path"); drawMessage(); post({ type: "fieldFocus", path: S.focusPath }); }
  });
  $("tl").addEventListener("click", event => {
    const cv = $("tl"), r = cv.getBoundingClientRect();
    const ts = Number(cv.dataset.start) + (event.clientX - r.left - 1) / Math.max(1, r.width - 3) * Number(cv.dataset.span);
    const n = nearestTs(S.ts, S.count, ts); if (n >= 0) jump(n);
  });
  /* A right-click on a row selects it and on a field selects the field, as a
     click, before VS Code shows the menu (the element keeps its context when it is drawn
     again). No menu on the timeline and the chips. */
  document.addEventListener("contextmenu", event => {
    const t = /** @type {HTMLElement} */ (event.target);
    if (t.closest("#tl, #bar")) { event.preventDefault(); return; }
    const row = t.closest(".row[data-n]"); if (row) { select(Number(row.getAttribute("data-n"))); return; }
    const f = t.closest("[data-path]");
    if (f) { const p = f.getAttribute("data-path"); if (S.focusPath !== p) { S.focusPath = p; drawMessage(); } post({ type: "fieldFocus", path: p }); }
  });
  $("list").addEventListener("scroll", () => {
    const list = $("list");
    if (Math.abs(list.scrollTop - S.drawnTop) < 1) return;  // the scroll of a frame: its rows are drawn
    drawRows();
    if (S.live && S.follow && list.scrollTop + list.clientHeight < list.scrollHeight - 2 * ROW) { S.follow = false; S.pausedAt = S.count; drawPill(); }
  });
  $("pill").addEventListener("click", follow);
  /* D-53: the search box. While it has the focus the tab's keys do not work (the keydown below
     ends for an input); Enter and Shift+Enter go to the next and the previous match, Esc empties
     the box (an empty box: back to the list), never the tab's Esc (a filter). The box is never
     drawn again: its text and caret stay while the panel is drawn. */
  const findBox = /** @type {HTMLInputElement} */ ($("find"));
  findBox.addEventListener("input", () => findSet(findBox.value));
  findBox.addEventListener("keydown", event => {
    if (event.isComposing) return;
    if (event.key === "Enter") { event.preventDefault(); findGo(event.shiftKey ? -1 : 1); }
    else if (event.key === "Escape") {
      event.preventDefault(); event.stopPropagation();
      if (findBox.value) { findBox.value = ""; findSet(""); } else $("list").focus();
    }
  });
  window.addEventListener("resize", () => need({ timeline: true, rows: true }));
  // the divider between the list and the right column; its width is kept
  $("split").addEventListener("mousedown", event => {
    event.preventDefault(); $("split").classList.add("drag");
    const move = e => { S.right = Math.max(220, Math.min(window.innerWidth - 300, window.innerWidth - e.clientX)); document.body.style.setProperty("--right", S.right + "px"); drawTimeline(); };
    const up = () => { document.removeEventListener("mousemove", move); document.removeEventListener("mouseup", up); $("split").classList.remove("drag"); vscode.setState({ ...(vscode.getState() || {}), right: S.right }); drawRows(); };
    document.addEventListener("mousemove", move); document.addEventListener("mouseup", up);
  });
  // The keys of the viewer (D-34): they work while this tab has the focus.
  document.addEventListener("keydown", event => {
    // No key while the focus is in an input.
    const el = /** @type {HTMLElement | null} */ (document.activeElement);
    if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable)) return;
    const handled = () => event.preventDefault();
    if (keysKey(event)) return;  // the keys guide is open: ? and Esc close it (media/look.js)
    // ] and [: the next and the previous change of the selected field. On some
    // keyboard layouts (AltGr layouts) they are typed with AltGr (Windows: Ctrl+Alt) or Option (macOS): the
    // character counts, not the modifier; Ctrl+] and Cmd+] stay VS Code's.
    if ((event.key === "]" || event.key === "[") && !event.metaKey && !(event.ctrlKey && !event.altKey)) {
      handled(); changeJump(event.key === "]" ? 1 : -1); return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const k = event.key.length === 1 ? event.key.toLowerCase() : event.key, back = event.shiftKey;
    const page = Math.max(1, Math.floor(($("list").clientHeight || 400) / ROW) - 1);
    if (k === "ArrowDown") { handled(); move(1); } else if (k === "ArrowUp") { handled(); move(-1); }
    else if (k === "ArrowRight") { handled(); timeJump(back ? 60 : 1); } else if (k === "ArrowLeft") { handled(); timeJump(back ? -60 : -1); }
    else if (k === "Backspace") { handled(); goBack(); }
    else if (k === "PageDown") { handled(); move(page); } else if (k === "PageUp") { handled(); move(-page); }
    else if (k === "Home") { handled(); if (vlen()) jump(at(0), "near"); }
    else if (k === "End") {
      handled();
      if (S.live) { if (!S.follow) placesPush(S.places, S.sel); follow(); } else if (vlen()) jump(at(vlen() - 1), "near");
    }
    else if (k === "n" || k === "F8") { handled(); next(back ? -1 : 1); }
    else if (k === "a") { handled(); command("toggleAnomalies"); }
    else if (k === "Escape") { if (S.cmp >= 0) { handled(); compareOff(); } else if (S.rule) { handled(); S.rule = null; S.mode = "all"; setFilter(); } }
    else if (k === "e") { handled(); allBranches(true); } else if (k === "c") { handled(); allBranches(false); }
    else if (["g", "f", "d", "w", "t", "p", "s", "r"].includes(k)) { handled(); post({ type: "key", key: k }); }  // D-41: s and r of a live view
    else if (k === "?") { handled(); keysToggle("session"); }  // the keys guide
  });
  post({ type: "ready" });
})();
