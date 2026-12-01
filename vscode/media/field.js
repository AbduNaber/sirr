// @ts-check
/* The Field view of SIRR for VS Code (D-34): a webview view in the panel. For the
   active session tab and its chosen field: the chart over the session (from /api/chart: a band
   of numbers with the rule limits, or a lane per value, or for a structure a lane per field
   inside), every change, and What changes (/api/changes). It asks the control API through the
   extension, as the session tab does. The pure functions are tested in JavaScriptCore. */
"use strict";

const CHART_LANES = 12;
const ROW_H = 20;

function chartLanes(result) {
  let lanes = [...result.lanes];
  const other = { key: "other values", counts: Uint32Array.from(result.other || []), total: (result.totals || {}).other || 0, warned: 0, other: true };
  if (lanes.length > CHART_LANES) {
    lanes.sort((a, b) => b.total - a.total);
    for (const lane of lanes.slice(CHART_LANES - 1)) {
      for (let b = 0; b < other.counts.length; b++) other.counts[b] += lane.counts[b];
      other.total += lane.total; other.warned += lane.warned;
    }
    lanes = lanes.slice(0, CHART_LANES - 1);
  }
  const numbered = lanes.every(lane => lane.number !== undefined && lane.number !== null);
  lanes.sort((a, b) => numbered ? b.number - a.number : (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  if (other.total) lanes.push(other);
  return lanes;
}
function changeLanes(changes) {
  const fields = changes.fields.filter(f => f.changes).sort((a, b) => b.changes - a.changes || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  const lanes = fields.map(f => ({ key: f.relative || f.path, counts: f.counts, total: f.changes }));
  if (lanes.length <= CHART_LANES) return lanes;
  const rest = lanes.slice(CHART_LANES - 1);
  const other = { key: `${rest.length} other fields`, counts: new Uint32Array(changes.counts.length), total: 0, other: true };
  for (const lane of rest) { for (let b = 0; b < other.counts.length; b++) other.counts[b] += lane.counts[b]; other.total += lane.total; }
  return [...lanes.slice(0, CHART_LANES - 1), other];
}
const formatNumber = v => Number.isInteger(v) ? String(v) : Number(Number(v).toPrecision(6)).toString();
const plural = (n, w) => `${Number(n).toLocaleString("en-US")} ${w}${n === 1 ? "" : "s"}`;
/** The limits drawn as lines: none when a rule of the field has a condition (D-15). */
function chartLimits(rules) { return !rules || (rules.conditional || []).length ? {} : rules; }
/** D-54: the summary of a chart in parts, each a pill; `tone` "rule" or "bad" (a
    tint) for the rule and the warnings only, else "". */
function chartSummaryParts(result) {
  const t = result.totals, rules = result.rules;
  const parts = [{ text: `${plural(t.withValue, "message")} of ${Number(t.messages).toLocaleString("en-US")} have it`, tone: "" }];
  if (result.kind === "band") parts.push({ text: `range ${formatNumber(result.low)} … ${formatNumber(result.high)}`, tone: "" });
  if (result.kind === "states") parts.push({ text: t.other ? "more than 32 distinct values" : plural(result.lanes.length, "distinct value"), tone: "" });
  if (rules) {
    const limits = r => [r.min != null ? `min ${formatNumber(r.min)}` : "", r.max != null ? `max ${formatNumber(r.max)}` : "",
      (r.expected || []).length ? `expected ${r.expected.join(", ")}` : "", r.never_decreases ? "never decreases" : ""].filter(Boolean).join(", ");
    if (limits(rules)) parts.push({ text: `rule: ${limits(rules)}`, tone: "rule" });
    for (const r of rules.conditional || []) parts.push({ text: `rule: ${limits(r)} when ${r.when}`, tone: "rule" });
  }
  if (t.warned) parts.push({ text: `${plural(t.warned, "value")} warned about (red)`, tone: "bad" });
  if (t.structs === t.values && t.values) parts.push({ text: "a structure: the lanes show when the fields inside it changed", tone: "" });
  if (!t.withValue) parts.push({ text: "no message has this field", tone: "" });
  return parts;
}
function chartSummary(result) { return chartSummaryParts(result).map(p => p.text).join(" · "); }
/** "inner.flags 0 → 1, inner.mode 3 → 4" for the field "inner" reads "flags 0 → 1, mode 3 → 4". */
function shortChange(path, text) {
  const prefix = new RegExp("(^|, )" + String(path).replace(/[.*[\]]/g, "\\$&") + "(?:\\.| )", "g");
  return String(text).replace(prefix, "$1");
}
/* A chart lists its latest changes (changes.list; every change from listFrom on).
   Older ones come in pages of /api/chart-changes (last=1, to=), and the message numbers of all
   changes, for As anomalies, in pages too (numbers=1, from=). Pure. */
/* What the panel keeps has a limit. The changes listed: at most LIST_LIMIT,
   the latest. The message numbers of the changes (As anomalies): at most CHANGED_LIMIT, the
   latest; they are asked for from the end (last=1, to=) until the limit or the first change,
   then from where they stopped (from=); over the limit the oldest go. */
const LIST_LIMIT = 50000, CHANGED_LIMIT = 1000000;
/** The changes listed after a new chart: the older ones loaded before stay when they reach the
    new list (a running session: the new chart lists from later on). */
function mergeList(old, chart, limit = LIST_LIMIT) {
  const c = chart.changes, count = chart.totals.messages;
  const fresh = { entries: c.list, from: c.listFrom || 0, to: count };
  if (!old || old.to > count || old.from >= fresh.from || old.to < fresh.from) return keepLatest(fresh, limit);
  return keepLatest({ entries: old.entries.filter(([n]) => n < fresh.from).concat(c.list), from: old.from, to: count }, limit);
}
function keepLatest(list, limit) {
  if (list.entries.length <= limit) return list;
  const entries = list.entries.slice(list.entries.length - limit);
  return { entries, from: entries[0][0], to: list.to };
}
/** Older changes (a page asked with last=1 and to=list.from) before the ones listed, up to the limit. */
function olderPage(list, page, limit = LIST_LIMIT) {
  const older = page.list.filter(([n]) => n < list.from), room = Math.max(0, limit - list.entries.length);
  const taken = older.slice(Math.max(0, older.length - room));
  const entries = taken.concat(list.entries);
  return { entries, from: taken.length < older.length ? (entries.length ? entries[0][0] : list.from) : page.from, to: list.to };
}
/** Whether the list may load older changes: there are some, and the limit is not reached. */
const canLoadOlder = (list, limit = LIST_LIMIT) => Boolean(list && list.from > 0 && list.entries.length < limit);
function changedStore(key, limit = CHANGED_LIMIT) { return { key, limit, numbers: [], from: null, to: 0, total: 0, done: false }; }
/** A page of the message numbers before the ones kept (last=1). */
function addLatestChanged(store, page) {
  const first = store.numbers.length ? store.numbers[0] : Infinity, room = store.limit - store.numbers.length;
  const older = page.changed.filter(n => n < first), taken = older.slice(Math.max(0, older.length - room));
  store.numbers = taken.concat(store.numbers);
  if (store.from === null) { store.to = page.to; store.done = page.to >= page.count; }
  store.from = taken.length < older.length ? (store.numbers.length ? store.numbers[0] : page.to) : page.from;
  store.total = page.changes;
  return store;
}
/** A page of the message numbers after the ones kept (from=); over the limit the oldest go. */
function addChanged(store, page) {
  for (const n of page.changed) if (!store.numbers.length || n > store.numbers[store.numbers.length - 1]) store.numbers.push(n);
  if (store.numbers.length > store.limit) { store.numbers.splice(0, store.numbers.length - store.limit); store.from = store.numbers[0]; }
  if (store.from === null) store.from = page.from;
  store.to = Math.max(store.to, page.to); store.done = page.to >= page.count; store.total = page.changes;
  return store;
}
/** What the panel says when a field changed in more messages than it keeps (empty when it has all). */
function changedNote(store) {
  if (!store || store.from === null || store.numbers.length >= store.total) return "";
  return `the latest ${store.numbers.length.toLocaleString("en-US")} of ${store.total.toLocaleString("en-US")} messages in which it changed`;
}
/** Whether the messages were numbered again between two first data files a session tab saw:
    both known and not the same. */
function renumberedSince(before, now) { return before !== null && before !== undefined && now !== null && now !== undefined && before !== now; }
/* The chart's answer says how many messages were removed for the disk limit since
   the first data file of the panel's numbers (`removed`, asked with first=): the changes listed
   and the numbers of the changes are moved down by it instead of read again. Pure. */
/** The changes listed (mergeList) without the messages removed. */
function shiftList(list, removed) {
  if (!list) return list;
  const entries = list.entries.filter(([n]) => n >= removed).map(([n, ts, text]) => [n - removed, ts, text]);
  return { entries, from: Math.max(0, list.from - removed), to: Math.max(0, list.to - removed) };
}
/** The message numbers of the changes (changedStore) without those removed. */
function shiftChanged(store, removed) {
  if (!store) return store;
  const kept = store.numbers.filter(n => n >= removed).map(n => n - removed);
  return { ...store, numbers: kept, from: store.from === null ? null : Math.max(0, store.from - removed),
           to: Math.max(0, store.to - removed), total: Math.max(kept.length, store.total - (store.numbers.length - kept.length)) };
}
/** 0.25.1: the query of What changes. `group`: the elements of an array as one row
    (samples[*].value), as the browser viewer's "Group [*]"; off: a row for each element. */
function whatChangesQuery(path, group) { return { path, group: group ? "1" : "0" }; }
/** 0.25.1: the "Group [*]" switch of What changes (on unless the user turned it off). */
function groupSwitch(group) {
  // D-54: an On/Off segment (was a checkbox); the same state and behaviour
  return `<span class="seg quiet wcgroup" id="wcGroup" role="group" aria-label="Group [*]" title="The elements of an array as one row: samples[*].value. Off: a row for each element, samples[0].value, samples[1].value, …">`
    + `<button data-a="wcGroup" data-v="1" aria-pressed="${Boolean(group)}">On</button><button data-a="wcGroup" data-v="0" aria-pressed="${!group}">Off</button></span>`;
}
/** D-53 point 3: the filter of What changes. Each word of `text` (split on white space) must be
    in the path, case not counted; in a word, `[*]` agrees with any index at that place
    (boxes[*].status: boxes[3].status and the grouped row boxes[*].status) and `[N]` with
    the index N and with the grouped `[*]` at that place. Returns a test of a path. */
function wcFilter(text) {
  const words = String(text || "").split(/\s+/).filter(Boolean).map(word =>
    new RegExp(word.split(/(\[(?:\*|\d+)\])/).map(part => {
      if (part === "[*]") return "\\[(?:\\d+|\\*)\\]";
      const index = /^\[(\d+)\]$/.exec(part);
      if (index) return `\\[(?:${index[1]}|\\*)\\]`;
      return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }).join(""), "i"));
  return path => words.every(word => word.test(String(path)));
}
/** D-53 point 5: the rows of What changes, in order: each field (`fields`, filtered and sorted);
    under a grouped [*] row that is open (its path in `open`) the items that changed as /api/changes
    lists them (the most changed first), then "N never changed" when N > 0. `toggle`: null for a
    row that does not open, else whether it is open. Pure. */
function wcRows(fields, open) {
  const rows = [];
  for (const f of fields) {
    const opens = Array.isArray(f.items) && f.members > 0;
    const isOpen = opens && Boolean(open && open[f.path]);
    rows.push({ kind: "field", field: f, toggle: opens ? isOpen : null });
    if (!isOpen) continue;
    for (const item of f.items) rows.push({ kind: "item", field: item, group: f.path });
    const never = f.members - f.items.length;
    if (never > 0) rows.push({ kind: "never", never, group: f.path });
  }
  return rows;
}
/** D-54: the fields of What changes that never changed go into one row, "N fields
    never changed", which opens (`open`) on them; nothing when every field changed. Pure. */
function wcNeverRows(fields, open) {
  const never = fields.filter(f => !(f.changes > 0));
  if (!never.length) return [];
  return [{ kind: "nevers", count: never.length, toggle: Boolean(open) },
          ...(open ? never.map(f => ({ kind: "field", field: f, toggle: null, never: true })) : [])];
}
/* D-53 Watch: the list of the fields under a path that changed, grouped by the
   structure each belongs to. Pure. */
/** The parts of a path: names and indexes (`[*]`, `[N]`). */
function pathTokens(path) { return String(path).match(/\[(?:\*|\d+)\]|[^.[\]]+/g) || []; }
/** A path from its parts. */
function joinTokens(tokens) { return tokens.reduce((path, t) => t[0] === "[" ? path + t : path ? `${path}.${t}` : t, ""); }
/** Whether `path` is the watched path or under it: the names the same; at an index, `[*]`
    agrees with every index and `[N]` with N and with a grouped `[*]`. */
function watchUnder(watch, path) {
  const w = pathTokens(watch), p = pathTokens(path);
  if (!w.length || p.length < w.length) return false;
  return w.every((t, i) => t === p[i] || (t[0] === "[" && p[i][0] === "[" && (t === "[*]" || p[i] === "[*]")));
}
/** The structure a field belongs to: its path less its last name ("" at the top). */
function parentPath(path) { const at = String(path).lastIndexOf("."); return at < 0 ? "" : String(path).slice(0, at); }
/** The Watch list of `watch` from /api/changes asked with group=1 (`changes`: every field of the
    session with its changes, 0 for those that never changed; a [*] field with its `members` and
    the `items` that changed). The fields under the path are grouped by their structure, in the
    order of the session's fields; a group comes only when a field in it changed: its row says how
    many of its fields changed and their changes, and under it (open unless `open[path]` is false)
    the fields that changed, the most changed first. A [*] field opens (`items[path]`; at first only
    when it is the path watched) on the items that changed and "N items never changed". A path with
    an index (`samples[3]`) keeps the items of that index. Returns the rows, the number of fields
    under the path and the number of them that never changed. */
function watchList(changes, watch, open, items) {
  const w = pathTokens(watch), index = t => /^\[\d+\]$/.test(t), concrete = w.some(index);
  const fields = [];
  for (const f of (changes && changes.fields) || []) {
    if (!watchUnder(watch, f.path)) continue;
    if (!concrete || !String(f.path).includes("[*]")) { fields.push(f); continue; }
    // the index of the path watched instead of [*]: its items only
    const path = joinTokens(pathTokens(f.path).map((t, i) => i < w.length && index(w[i]) ? w[i] : t));
    const kept = (f.items || []).filter(item => watchUnder(path, item.path));
    if (!path.includes("[*]")) {
      const item = kept.find(it => it.path === path);
      fields.push({ path, changes: item ? item.changes : 0, first: item ? item.first : null, last: item ? item.last : null });
    } else fields.push({ path, changes: kept.reduce((sum, it) => sum + it.changes, 0), members: kept.length, items: kept });
  }
  const groups = new Map();
  for (const f of fields) { const key = parentPath(f.path); if (!groups.has(key)) groups.set(key, []); groups.get(key).push(f); }
  const rows = [];
  let never = 0;
  for (const [key, members] of groups) {
    const changed = members.filter(f => f.changes > 0).sort((a, b) => b.changes - a.changes || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
    never += members.length - changed.length;
    if (!changed.length) continue;
    const isOpen = !(open && open[key] === false);
    rows.push({ kind: "group", path: key, changed: changed.length, fields: members.length, changes: changed.reduce((sum, f) => sum + f.changes, 0), open: isOpen });
    if (!isOpen) continue;
    const prefix = parentPath(key);
    for (const f of changed) {
      const opens = Array.isArray(f.items) && f.members > 0;
      const itemsOpen = opens && (items && f.path in items ? Boolean(items[f.path]) : f.path === watch);
      rows.push({ kind: "field", field: f, name: key ? f.path.slice(key.length + 1) : f.path, group: key, toggle: opens ? itemsOpen : null });
      if (!itemsOpen) continue;
      for (const item of f.items) rows.push({ kind: "item", field: item, name: prefix && item.path.startsWith(`${prefix}.`) ? item.path.slice(prefix.length + 1) : item.path, group: f.path });
      if (f.members - f.items.length > 0) rows.push({ kind: "never", never: f.members - f.items.length, group: f.path });
    }
  }
  return { rows, fields: fields.length, never };
}
/* D-53, the chart follows the selected message: a line on the chart at the message
   selected in the session tab, the field's value at that message in the header, and the change at
   that message (or the last one before it) marked in the list. Pure. */
/** The left edge of the 2px line at the selected message (its time `ts`, µs) on a chart `width`
    wide; null when nothing is selected or the message is outside the chart's time range. A session
    being recorded (`running`): a message after the chart's end is at its right edge (the chart is
    asked again every 3 s and catches up). */
function selLineX(result, ts, width, running) {
  if (!result || ts === null || ts === undefined || !(width > 2)) return null;
  const end = result.start + result.span;
  if (ts < result.start || (ts > end && !running)) return null;
  const x = (Math.min(ts, end) - result.start) / result.span * (width - 1);
  return Math.max(0, Math.min(width - 2, Math.round(x - 1)));
}
/** The change marked in a list of changes ([n, ts, text], in the order of n): the one at message
    `n` or the last one before it; -1 when nothing is selected or no listed change is at or before it. */
function markedChange(entries, n) {
  if (n === null || n === undefined || n < 0 || !entries) return -1;
  let lo = 0, hi = entries.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (entries[m][0] <= n) lo = m + 1; else hi = m; }
  return lo - 1;
}
/** How long the value waits after a selection change before it is asked for (/api/message of that
    number; the latest selection wins): going down the list with ↓ asks once, at the end. */
const VALUE_WAIT_MS = 150;
/** The scrollTop that brings a row (at `rowTop`, `rowH` high) into a box (scrolled to `top`,
    `height` high): null when the row is seen whole already; else the row in the box's middle. */
function scrollToRow(top, height, rowTop, rowH) {
  if (rowTop >= top && rowTop + rowH <= top + height) return null;
  return Math.max(0, Math.round(rowTop - (height - rowH) / 2));
}
const isEnum = v => Boolean(v) && typeof v === "object" && !Array.isArray(v) && "name" in v && "value" in v && Object.keys(v).length === 2;
/** A value as the session tab's message tree shows it (media/session.js valueText). */
function valueText(v) { return isEnum(v) ? `${v.name} (${v.value})` : typeof v === "string" ? v : JSON.stringify(v); }
/** JSON whose integers beyond 2^53 stay exact, as strings (media/session.js parseExactJson). */
function parseExactJson(text) {
  return JSON.parse(String(text).replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,
    t => t[0] === '"' || /[.eE]/.test(t) || Number.isSafeInteger(Number(t)) ? t : `"${t}"`));
}
/** The value of `path` in the decoded fields of a message: {found: false} when the message does
    not have it; a path with an index ([3]) takes that item; [*] is not one value. */
function fieldAt(fields, path) {
  let v = fields;
  for (const t of pathTokens(path)) {
    if (v === null || typeof v !== "object" || isEnum(v)) return { found: false };
    if (t[0] === "[") {
      if (t === "[*]" || !Array.isArray(v) || Number(t.slice(1, -1)) >= v.length) return { found: false };
      v = v[Number(t.slice(1, -1))];
    } else {
      if (Array.isArray(v) || t === "_raw" || !Object.prototype.hasOwnProperty.call(v, t)) return { found: false };
      v = v[t];
    }
  }
  return { found: true, value: v };
}
/** Whether the header shows a value for a chart: one field (no [*] in its path, not a structure,
    by the chart's answer when there is one). */
function showsValue(field, result) {
  if (!field || String(field).includes("[*]")) return false;
  return !(result && result.kind === "none" && result.changes.fields.some(f => f.relative !== ""));
}
/** The header's text for the field's value at message `n` (0-based; #n+1 as the tab shows it):
    "fault (3) · #612", "— · #612" when the message does not have the field, "" for a structure
    (an object that is not an enum) or no message. `at`: fieldAt's answer. */
function headText(at, n) {
  if (n === null || n === undefined || n < 0 || !at) return "";
  const number = `#${(n + 1).toLocaleString("en-US")}`;
  if (!at.found) return `— · ${number}`;
  const v = at.value;
  if (v && typeof v === "object" && !isEnum(v)) return "";
  return `${valueText(v)} · ${number}`;
}

/* D-54: the look of SIRR Field; the time between two messages. Pure. */
/** A time between two messages (µs): under 1 s in ms ("850 ms", "2.5 ms"), under 60 s with one
    decimal ("23.8 s"), else "M min S s". */
function durationText(us) {
  const a = Math.abs(Number(us) || 0);
  if (a < 999500) { const ms = a / 1000; return `${ms < 10 ? Math.round(ms * 10) / 10 : Math.round(ms)} ms`; }
  const s = Math.round(a / 1e5) / 10;
  if (s < 60) return `${s.toFixed(1)} s`;
  let m = Math.floor(a / 6e7), rest = Math.round((a - m * 6e7) / 1e6);
  if (rest === 60) { m += 1; rest = 0; }
  return `${m} min ${rest} s`;
}
/** The line below the list of changes for the mark `a` and the selection `b` ({n, ts}):
    "#A → #B · 23.8 s · 238 messages · 31 changes between" (the lower number first). The changes
    counted are those listed after the first message up to the second one (`entries` [n, ts, text]
    in the order of n); "at least" when the list starts after the first (`listFrom`). */
function spanText(a, b, entries, listFrom = 0) {
  const lo = Math.min(a.n, b.n), hi = Math.max(a.n, b.n);
  const time = a.ts === null || a.ts === undefined || b.ts === null || b.ts === undefined ? "—" : durationText(b.ts - a.ts);
  const changes = Math.max(0, markedChange(entries, hi) - markedChange(entries, lo));
  const count = `${lo < listFrom ? "at least " : ""}${Number(changes).toLocaleString("en-US")} change${changes === 1 ? "" : "s"} between`;
  return `#${(lo + 1).toLocaleString("en-US")} → #${(hi + 1).toLocaleString("en-US")} · ${time} · ${plural(hi - lo, "message")} · ${count}`;
}
/** The changes listed with one transition ("idle → run"; the list's texts read "field idle → run"
    for one field); all of them when `transition` is empty. */
function changesWith(entries, field, transition) {
  return transition ? entries.filter(e => shortChange(field, e[2]) === transition) : entries;
}
/** The width of the list of changes: 360 px at first, dragged within 240 … 600. */
const LIST_W = 360;
function listWidth(w) { const n = Number(w); return Number.isFinite(n) && n > 0 ? Math.round(Math.max(240, Math.min(600, n))) : LIST_W; }
/** The left gutter of the chart (value axis, lane names, "changes"): the widest label and room,
    at least 44 px, at most 40% of the chart. */
function chartGutter(labelWidths, width) {
  return Math.round(Math.min(Math.max(44, Math.max(0, ...labelWidths) + 14), Math.max(44, width * 0.4)));
}
/** The three times under the chart: its start, middle and end; whole seconds when it spans 10 s or more. */
function axisTimes(result) {
  const cut = t => result.span >= 1e7 ? t.slice(0, 8) : t;
  return [0, 0.5, 1].map(f => cut(clock(result.start + f * result.span)));
}
/** Where the hover box goes: beside the pointer (`x`, `y`) inside a `width` × `height` chart; on the
    left of it when it would leave the chart on the right. */
function tipPlace(x, y, width, height, boxW, boxH) {
  const left = x + 14 + boxW <= width ? x + 14 : Math.max(0, x - 14 - boxW);
  return { left: Math.round(left), top: Math.round(Math.max(2, Math.min(height - boxH - 2, y - boxH - 8))) };
}

/* D-38 point 11: the right-click menus of the view. */
/** The data-vscode-context of an element of a SIRR menu (without Cut, Copy, Paste). */
function menuContext(section, data) { return JSON.stringify({ webviewSection: section, ...data, preventDefaultContextMenuItems: true }); }
/** The time of a bucket of a chart: its middle, where a click on it goes. */
function pointTs(result, bucket) { return result.start + (bucket + 0.5) * result.span / result.buckets; }
const NO_MENU = JSON.stringify({ preventDefaultContextMenuItems: true });
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
function clock(us) { const d = new Date(us / 1000), p = (x, n = 2) => String(x).padStart(n, "0"); return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`; }

if (typeof module !== "undefined") module.exports = { menuContext, pointTs, chartLanes, changeLanes, chartLimits, chartSummary, chartSummaryParts, shortChange, formatNumber, mergeList, olderPage, canLoadOlder,
  changedStore, addLatestChanged, addChanged, changedNote, renumberedSince, shiftList, shiftChanged, whatChangesQuery, groupSwitch, wcFilter, wcRows, wcNeverRows,
  pathTokens, joinTokens, watchUnder, parentPath, watchList, LIST_LIMIT, CHANGED_LIMIT,
  selLineX, markedChange, scrollToRow, valueText, parseExactJson, fieldAt, showsValue, headText, VALUE_WAIT_MS,
  durationText, spanText, changesWith, listWidth, LIST_W, chartGutter, axisTimes, tipPlace, clock };

if (typeof acquireVsCodeApi === "function") (function page() {
  const vscode = acquireVsCodeApi();
  const $ = id => document.getElementById(id);
  const F = { path: null, field: null, view: "chart", result: null, list: null, changed: null, wc: null, wcFind: "", selTs: null, selN: -1, running: false, delta: false, loading: 0, error: null, title: "",
              visible: true, missed: false, first: null, sent: null,
              chartFirst: null,  // The first data file of the numbers of the list and the store
              wcGroup: (vscode.getState() || {}).wcGroup !== false,  // 0.25.1: What changes' "Group [*]", kept
              wcOpen: { ...((vscode.getState() || {}).wcOpen || {}) },  // D-53 point 5: the grouped rows open, by path, kept
              // D-53 Watch: the path watched in this session tab, the Watch path the
              // chart was opened from (the ← button), the list's /api/changes, and by Watch path the
              // groups closed, the [*] fields opened and the scroll place, kept
              watch: null, back: null, watchData: null, watchUi: { ...((vscode.getState() || {}).watch || {}) },
              // The field's value at the selected message ({path, field, n, at, warned},
              // from /api/message), the key of the last one asked, and the change last brought into view
              value: null, valueKey: null, markSeen: null, listOf: null,
              // D-54: the mark of Shift+click ({n, ts}), the transition chip chosen,
              // the list's width and the row of the fields never changed open (both kept), the chart's frame
              mark: null, chip: null, listW: listWidth((vscode.getState() || {}).listW), wcNever: Boolean((vscode.getState() || {}).wcNever), frame: null };
  let callNo = 0;
  const pending = new Map();
  const call = (name, query, as) => { const id = ++callNo; vscode.postMessage({ type: "call", id, name, query, ...(as ? { as } : {}) }); return new Promise((ok, no) => pending.set(id, { ok, no })); };
  window.addEventListener("message", event => {
    const m = event.data || {};
    if (m.type === "reply") { const p = pending.get(m.id); if (!p) return; pending.delete(m.id); if (m.ok) p.ok(m.data); else p.no(new Error(m.error)); return; }
    if (m.type === "show") {
      const changed = m.path !== F.path || m.field !== F.field;
      if (m.path !== F.path || (m.watch || null) !== F.watch) F.watchData = null;
      Object.assign(F, { path: m.path, field: m.field, view: m.view || F.view, running: Boolean(m.running), delta: Boolean(m.delta), title: m.title || m.path || "",
                         watch: m.watch || null, back: m.back || null });
      if (m.selTs !== undefined) { F.selTs = m.selTs; F.selN = m.selN; }
      if (changed) { F.result = null; F.list = null; F.changed = null; F.wc = null; F.chartFirst = null; F.value = null; F.valueKey = null; F.markSeen = null; F.mark = null; F.chip = null; }
      // D-53 point 3, What changes here: the field's path in the filter box; a [*] path turns Group [*] on
      if (m.wcFind !== undefined) F.wcFind = String(m.wcFind);
      if (m.wcGroup && !F.wcGroup) { F.wcGroup = true; F.wc = null; vscode.setState({ ...(vscode.getState() || {}), wcGroup: true }); }
      F.first = m.first === undefined ? null : m.first;
      draw(); if (changed || m.reload) load();
      wantValue();
      return;
    }
    if (m.type === "selection") {
      F.selTs = m.ts; F.selN = m.n; F.running = Boolean(m.running);
      // The session tab saw that the messages were numbered again (the oldest data
      // files were removed): the changes listed and their message numbers are read again.
      const renumbered = renumberedSince(F.first, m.first);
      if (m.first !== undefined) F.first = m.first;
      // The next chart says how many messages were removed (the numbers move down).
      if (renumbered) F.mark = null;  // Its number is not that message any more
      if (renumbered && F.chartFirst !== null) { load(); return; }
      if (renumbered) { F.list = null; F.changed = null; load(); return; }
      // Only the selection changed: the line, the value and the marked change (not the chart)
      drawSel(); wantValue(); return;
    }
    if (m.type === "visible") { F.visible = Boolean(m.visible); if (F.visible && F.missed) load(); if (F.visible) wantValue(); return; }
    if (m.type === "none") { Object.assign(F, { path: null, field: null, result: null, list: null, changed: null, wc: null, chartFirst: null, watch: null, back: null, watchData: null, mark: null, chip: null }); draw(); }
    if (m.type === "toggleDelta" && F.field && F.view === "chart") { const b = document.querySelector('[data-a="delta"]'); if (b) /** @type {HTMLElement} */ (b).click(); }
    if (m.type === "deltaOff") { F.delta = false; draw(); }
    if (m.type === "deltaAgain") F.sent = null;  // the session tab asks for all the numbers again
  });

  let loadNo = 0, refresh = null;
  async function load() {
    clearTimeout(refresh);
    if (!F.visible) { F.missed = true; return; }  // Not visible: no look until it is shown
    F.missed = false;
    const my = ++loadNo;
    if (!F.path) return;
    F.error = null;
    try {
      if (F.view === "wc") {
        F.loading++; draw();
        const wc = await call("changes", whatChangesQuery(F.path, F.wcGroup));
        if (my === loadNo) F.wc = wc;  // an older answer (another grouping, another session) is not shown
      } else if (F.view === "watch" && F.watch) {
        F.loading++; draw();
        const data = await call("changes", whatChangesQuery(F.path, true));  // one request: every field, grouped [*] with its items
        if (my === loadNo) F.watchData = data;
      } else if (F.field) {
        F.loading++; draw();
        const result = await call("chart", { path: F.path, field: F.field, client: "vscode-field", seq: my, first: F.chartFirst });
        if (my === loadNo) {
          renumberedBy(result);
          F.list = mergeList(F.list, result); F.result = result;
          if (F.delta) {
            // Only the numbers after the last ones sent to the session tab (it had
            // a million sent again every 3 s); all of them when the numbers were read again.
            const changed = await changedNumbers(), store = F.changed, sent = F.sent;
            const after = sent && store && sent.store === store ? sent.last : null;
            const fresh = after === null ? changed : changed.slice(firstAfter(changed, after));
            vscode.postMessage({ type: "changed", path: F.path, field: F.field, changed: fresh, after, total: store ? store.total : changed.length, first: F.chartFirst });
            F.sent = store ? { store, last: changed.length ? changed[changed.length - 1] : after } : null;
            draw();
          }
        }
      }
    } catch (error) {
      if (my === loadNo && !/newer chart/.test(String(error.message))) F.error = String(error.message || error);
    } finally {
      if (F.loading) F.loading--;
    }
    if (my !== loadNo) return;
    draw();
    wantValue();  // The first chart of a field says whether it has a value
    if (F.running) refresh = setTimeout(load, 3000);  // a session being recorded: follow it
  }

  /** A chart (or a page) in the numbers of another first data file than the panel's:
      the changes listed and their numbers move down by the messages removed, or are read again
      when that is not known. */
  function renumberedBy(answer) {
    if (answer.first === undefined) return;  // asked without first (not a live session's answer)
    if (F.chartFirst !== null && answer.first !== F.chartFirst) {
      if (answer.removed !== undefined) {
        const removed = answer.removed;
        F.list = shiftList(F.list, removed); F.changed = shiftChanged(F.changed, removed);
        if (F.sent) F.sent = F.sent.store && F.sent.last !== null && F.sent.last >= removed ? { store: F.changed, last: F.sent.last - removed } : null;
      } else { F.list = null; F.changed = null; F.sent = null; }
    }
    F.chartFirst = answer.first;
  }
  /** The message numbers of all changes of the field (for As anomalies), asked for in pages
      from where the last ones stopped. */
  async function changedNumbers() {
    const key = `${F.path}|${F.field}`, count = F.result ? F.result.totals.messages : 0;
    if (!F.changed || F.changed.key !== key || F.changed.to > count) F.changed = changedStore(key);
    const store = F.changed;
    for (;;) {
      const back = store.from === null || (store.from > 0 && store.numbers.length < store.limit);
      const page = await call("chart-changes", { path: F.path, field: F.field, numbers: "1", first: F.chartFirst,
        ...(back ? { last: "1", ...(store.from === null ? {} : { to: store.from }) } : { from: store.to }) });
      if (F.changed !== store) return [];
      if (page.first !== undefined && page.first !== F.chartFirst) return [];  // numbered again meanwhile: the next load
      const before = [store.from, store.to];
      if (back) addLatestChanged(store, page); else addChanged(store, page);
      const finished = store.done && !(store.from > 0 && store.numbers.length < store.limit);
      if (finished || (store.from === before[0] && store.to === before[1])) break;
    }
    return store.numbers;
  }
  /** The position of the first number above `n` in the ordered `numbers`. */
  function firstAfter(numbers, n) { let lo = 0, hi = numbers.length; while (lo < hi) { const m = (lo + hi) >> 1; if (numbers[m] <= n) lo = m + 1; else hi = m; } return lo; }
  /** Load older changes: the page before the first listed. */
  async function loadOlder() {
    const list = F.list; if (!canLoadOlder(list) || list.loading) return;
    list.loading = true;
    try {
      const page = await call("chart-changes", { path: F.path, field: F.field, last: "1", to: list.from });
      if (F.list !== list) return;
      const box = $("clist"), before = shownEntries().length;
      F.list = olderPage(list, page);
      drawSummary(); drawList();
      if (box) box.scrollTop += (shownEntries().length - before) * ROW_H;  // the rows seen stay where they were
    } catch (error) { /* the row stays: it can be clicked again */ } finally { list.loading = false; }
  }

  function draw() {
    // D-54: the bar is a panel; the field picker a box with ∿; the views a quiet segment
    const fieldButton = `<button class="fbtn" data-a="pick" title="Chart a field (f)"><span class="ic" aria-hidden="true">∿</span><span class="fname">${F.field ? esc(F.field) : "Choose a field…"}</span><span class="dd" aria-hidden="true">▾</span></button>`;
    // Watch's header; on a chart opened from its list, ← back to that list
    const watching = F.view === "watch" && F.watch;
    const head = watching ? `<span class="wtitle mono" title="${esc(F.watch)}">Watch: ${esc(F.watch)}</span><span class="mut">the fields in it that changed, by structure</span>`
      : `${F.view === "chart" && F.field && F.back ? `<button class="back" data-a="back" title="Back to the Watch list as you left it">← Watch: ${esc(F.back)}</button>` : ""}${fieldButton}${F.view === "chart" && F.field ? '<span class="now" id="selValue" hidden></span>' : ""}`;
    $("bar").innerHTML = `${head}
      <span class="seg quiet">${F.watch ? `<button data-a="view" data-v="watch" aria-pressed="${F.view === "watch"}" title="Watch: ${esc(F.watch)}">Watch</button>` : ""}<button data-a="view" data-v="chart" aria-pressed="${F.view === "chart"}">Chart</button><button data-a="view" data-v="wc" aria-pressed="${F.view === "wc"}" title="What changes (w)">What changes</button></span>
      ${F.view === "chart" && F.field ? `<button class="tog" data-a="delta" aria-pressed="${F.delta}" title="Changes as anomalies (d): count the messages in which this field changed as anomalies">Changes as anomalies</button>` : ""}
      ${F.view === "chart" && F.delta && changedNote(F.changed) ? `<span class="mut" id="changedNote">Changes as anomalies: ${esc(changedNote(F.changed))}</span>` : ""}
      <span class="mut grow" title="${esc(F.title)}">${esc(F.title)}</span>${F.loading ? '<span class="mut">reading…</span>' : ""}`;
    const main = $("main");
    if (!F.path) { main.className = "main one"; main.innerHTML = `<div class="empty">Open a session. This view shows a field of the active session tab: its chart over the session, every change, and What changes.</div>`; return; }
    if (F.error) { main.className = "main one"; main.innerHTML = `<div class="err">${esc(F.error)}</div>`; return; }
    if (F.view === "wc") { main.className = "main one"; drawWhatChanges(); return; }
    if (watching) { main.className = "main one"; drawWatch(); return; }
    if (!F.field) { main.className = "main one"; main.innerHTML = `<div class="empty">Choose a field: ∿ next to a field of the message, or press f in the session tab.</div>`; return; }
    // the list of changes keeps its scroll place when it is drawn again (a running session: every 3 s)
    const listOf = `${F.path}|${F.field}`, oldBox = $("clist"), keep = oldBox && F.listOf === listOf ? oldBox.scrollTop : 0;
    F.listOf = listOf;
    main.className = "main";
    main.style.setProperty("--right", `${F.listW}px`);
    // The chart in a panel (value axis at the left, time axis below; on hover a dashed
    // line and a box at the pointer); the list of changes a panel with its transitions as chips, a
    // framed list with a dark head, and the time between the mark and the selection below it
    main.innerHTML = `<div class="chartbox"><div class="pills" id="sum">${F.result ? summaryPills(F.result) : '<span class="mut">Reading the session…</span>'}</div>
      <div class="plot"><canvas id="cv" data-vscode-context="${esc(NO_MENU)}" role="img" aria-label="Chart of ${esc(F.field)}. Click: the message at that time. Shift+click: the time from the selected message."></canvas><div class="range" id="range" hidden><span class="dur" id="rangeText"></span></div><div class="selline mark" id="markline" hidden></div><div class="selline" id="selline" hidden></div><div class="hline" id="hline" hidden></div><div class="tip mono" id="tip" hidden></div></div></div>
      <div class="split" id="split" title="Drag: a wider or narrower list" data-vscode-context="${esc(NO_MENU)}"></div>
      <div class="changes"><div class="chh" id="chh"></div><div class="trans" id="trans"></div>
        <div class="cframe"><div class="chead"><span>Time</span><span>Message</span><span>Change</span></div><div class="clist" id="clist"><div class="cspace" id="cspace"></div></div></div>
        <div class="span" id="span"></div></div>`;
    $("cv").addEventListener("click", chartClick);
    $("cv").addEventListener("contextmenu", chartMenu);
    $("cv").addEventListener("mousemove", chartHover);
    $("cv").addEventListener("mouseleave", () => { $("tip").hidden = true; $("hline").hidden = true; });
    $("clist").addEventListener("scroll", drawList);
    // The user scrolls the list: the marked change does not take the scroll for a while
    for (const type of ["wheel", "pointerdown", "keydown", "touchstart"]) $("clist").addEventListener(type, () => { userScrollAt = performance.now(); }, { passive: true });
    $("split").addEventListener("pointerdown", dragSplit);
    drawSummary(); drawList();
    if (keep) { $("clist").scrollTop = keep; drawList(); }
    drawChart();
  }
  function summaryPills(result) { return chartSummaryParts(result).map(p => `<span class="pill${p.tone ? ` ${p.tone}` : ""}">${esc(p.text)}</span>`).join(""); }
  /** The edge between the chart and the list of changes is dragged (240 … 600 px, kept). */
  function dragSplit(event) {
    event.preventDefault();
    const split = /** @type {HTMLElement} */ ($("split")), main = $("main"), x0 = event.clientX, w0 = F.listW;
    split.classList.add("drag");
    try { split.setPointerCapture(event.pointerId); } catch (error) { /* a pointer that is gone */ }
    let frame = 0;
    const move = e => {
      F.listW = listWidth(w0 - (e.clientX - x0)); main.style.setProperty("--right", `${F.listW}px`);
      cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { drawChart(); drawList(); });
    };
    const up = () => {
      split.removeEventListener("pointermove", move); split.removeEventListener("pointerup", up); split.removeEventListener("pointercancel", up);
      split.classList.remove("drag"); vscode.setState({ ...(vscode.getState() || {}), listW: F.listW }); drawChart(); drawList();
    };
    split.addEventListener("pointermove", move); split.addEventListener("pointerup", up); split.addEventListener("pointercancel", up);
  }
  let userScrollAt = -Infinity;
  const USER_SCROLL_MS = 1500;
  /** What follows the selected message: the line on the chart, the value in the
      header, the marked change in the list (brought into view when it is another change).
      Also the mark of Shift+click (a paler line, the range between with its time,
      the line below the list). */
  function drawSel() {
    const line = $("selline"), cv = $("cv"), fr = F.frame;
    if (line && cv && fr) {
      const x = selLineX(F.result, F.selN >= 0 ? F.selTs : null, fr.width, F.running);
      const mx = F.mark ? selLineX(F.result, F.mark.ts, fr.width, F.running) : null;
      placeLine(line, x); placeLine($("markline"), mx);
      const range = $("range");
      range.hidden = x === null || mx === null || x === mx;
      if (!range.hidden) {
        const a = Math.min(x, mx), b = Math.max(x, mx);
        range.style.left = `${fr.left + a + 2}px`; range.style.width = `${b - a - 2}px`; range.style.height = `${fr.height}px`;
        $("rangeText").textContent = durationText(F.selTs - F.mark.ts);
      }
    }
    drawValue();
    drawList();
    drawSpan();
    keepMarkSeen();
  }
  function placeLine(el, x) {
    el.hidden = x === null;
    if (x !== null) { el.style.left = `${F.frame.left + x}px`; el.style.height = `${F.frame.height}px`; }
  }
  /** Before a click in the panel selects a message (`n`; null on the chart): with
      Shift the message selected stays as the mark; a plain click takes the mark away. */
  function setMark(event, n) {
    if (event.shiftKey && F.selN >= 0) { if (n === null || n !== F.selN) F.mark = { n: F.selN, ts: F.selTs }; }
    else F.mark = null;
    drawSel();
  }
  /** The line below the list: the time between the mark and the selected message. */
  function drawSpan() {
    const box = $("span"); if (!box) return;
    if (!F.mark) { box.className = "span hint"; box.title = ""; box.textContent = "Shift+click another change: the time between the two"; return; }
    const text = F.selN >= 0 ? spanText(F.mark, { n: F.selN, ts: F.selTs }, listEntries(), F.list ? F.list.from : (F.result && F.result.changes.listFrom) || 0)
      : `#${(F.mark.n + 1).toLocaleString("en-US")} · select another message: the time between the two`;
    const at = text.indexOf(" · ");
    box.className = "span"; box.title = text;
    box.innerHTML = `<b class="mono">${esc(text.slice(0, at))}</b><span class="mut">${esc(text.slice(at + 3))}</span><button class="x" data-a="unmark" title="Take the mark away">✕</button>`;
  }
  function drawValue() {
    const chip = $("selValue"); if (!chip) return;
    const v = F.value;
    const text = v && v.path === F.path && v.field === F.field && F.selN >= 0 && showsValue(F.field, F.result) ? headText(v.at, v.n) : "";
    chip.hidden = !text;
    chip.textContent = text;
    chip.classList.toggle("bad", Boolean(text && v.warned.length));
    chip.title = text ? `${F.field} at message #${(v.n + 1).toLocaleString("en-US")}${v.warned.length ? `: ${v.warned.join("; ")}` : ""}` : "";
  }
  function listEntries() { return F.list ? F.list.entries : F.result ? F.result.changes.list : []; }
  /** The changes listed with the transition of the chip chosen (all without one). */
  let shownOf = null, shownList = [];
  function shownEntries() {
    const all = listEntries();
    if (!F.chip) return all;
    if (!shownOf || shownOf.all !== all || shownOf.chip !== F.chip || shownOf.field !== F.field) {
      shownList = changesWith(all, F.field, F.chip); shownOf = { all, chip: F.chip, field: F.field };
    }
    return shownList;
  }
  function keepMarkSeen() {
    const box = $("clist"); if (!box) return;
    const list = shownEntries(), mark = markedChange(list, F.selN);
    const key = mark < 0 ? null : `${F.path}|${F.field}|${F.chip}|${list[mark][0]}`;
    if (key === F.markSeen) return;
    F.markSeen = key;
    if (key === null || performance.now() - userScrollAt < USER_SCROLL_MS) return;
    const older = F.list && F.list.from ? 1 : 0;
    const top = scrollToRow(box.scrollTop, box.clientHeight, (mark + older) * ROW_H, ROW_H);
    if (top !== null) { box.scrollTop = top; drawList(); }
  }
  /** The field's value at the selected message: /api/message of that number, asked
      VALUE_WAIT_MS after the last selection change (the latest wins), once a message, never while
      the view is hidden, and not before the chart's answer; none for a structure or a [*] path. */
  let valueTimer = null, valueNo = 0;
  function wantValue() {
    clearTimeout(valueTimer);
    // not before the chart's answer: it says whether the field is a structure (no value, no request)
    if (!F.visible || F.view !== "chart" || !F.path || !F.result || F.selN < 0 || !showsValue(F.field, F.result)) return;
    const key = `${F.path}|${F.field}|${F.selN}|${F.first}`;
    if (key === F.valueKey) return;
    valueTimer = setTimeout(async () => {
      if (!F.visible) return;
      const my = ++valueNo, path = F.path, field = F.field, n = F.selN;
      F.valueKey = key;
      try {
        const answer = parseExactJson(await call("message", { path, n }, "text"));
        if (my !== valueNo || path !== F.path || field !== F.field) return;
        const r = (answer && answer.record) || {};
        F.value = { path, field, n, at: fieldAt(r.fields || r.partial_fields, field),
                    warned: (r.warnings || []).filter(w => w.field === field).map(w => String(w.message)) };
      } catch (error) {
        if (my !== valueNo) return;
        F.valueKey = null;  // asked again at the next selection
      }
      drawValue();
    }, VALUE_WAIT_MS);
  }
  /** A colour of the page as the canvas takes it: a variable (a theme colour, or a mix of them)
      read through a hidden element, so that color-mix() comes as rgb(). */
  let probe = null;
  function color(name) {
    if (!probe) { probe = document.createElement("i"); probe.style.display = "none"; document.body.appendChild(probe); }
    probe.style.color = ""; probe.style.color = `var(${name})`;
    return getComputedStyle(probe).color || "gray";
  }
  function drawChart() {
    const cv = /** @type {HTMLCanvasElement} */ ($("cv")); if (!cv) return;
    const result = F.result;
    const width = cv.clientWidth, height = cv.clientHeight, ratio = window.devicePixelRatio || 1;
    cv.width = Math.max(1, width * ratio); cv.height = Math.max(1, height * ratio);
    const g = cv.getContext("2d"); if (!g || !result) return;
    g.scale(ratio, ratio); g.clearRect(0, 0, width, height);
    const style = getComputedStyle(document.body), mono = style.getPropertyValue("--vscode-editor-font-family") || "monospace";
    const ui = style.getPropertyValue("--vscode-font-family") || "sans-serif";
    g.font = `11px ${mono}`; g.textBaseline = "middle";
    const changes = result.changes;
    const structure = result.kind === "none" && changes.fields.some(f => f.relative !== "");
    const lanes = structure ? changeLanes(changes) : result.kind === "states" ? chartLanes(result) : null;
    const strip = result.kind !== "none" && changes.compared ? 12 : 0;
    // D-54: a left gutter with the value axis or the names of the lanes, and "changes"
    const rules = chartLimits(result.rules);
    let low = result.low, high = result.high;
    if (!lanes && result.kind !== "none") {
      for (const limit of [rules.min, rules.max]) if (limit != null) { low = Math.min(low, limit); high = Math.max(high, limit); }
      if (low === high) { low -= 1; high += 1; }
    }
    const ticks = !lanes && result.kind !== "none" ? [high, (low + high) / 2, low] : [];
    const laneText = lane => `${lane.key}${structure ? ` ×${Number(lane.total).toLocaleString("en-US")}` : lane.warned ? " !" : ""}`;
    const names = lanes ? lanes.map(laneText) : ticks.map(formatNumber);
    const gutter = chartGutter([...names, ...(strip ? ["changes"] : [])].map(t => g.measureText(t).width), width);
    const AXIS = 16, x0 = gutter, w = Math.max(4, width - gutter - 8), bottom = Math.max(10, height - AXIS);
    const plotBottom = bottom - (strip ? strip + 3 : 0);
    F.frame = { left: x0, width: w, height: bottom };
    const left = b => x0 + b / result.buckets * (w - 1), slice = Math.max(1, (w - 1) / result.buckets);
    const fit = (text, max) => {
      if (g.measureText(text).width <= max) return text;
      let t = text; while (t.length > 1 && g.measureText(`${t}…`).width > max) t = t.slice(0, -1);
      return `${t}…`;
    };
    const label = (text, x, y, css, align) => { g.textAlign = align || "left"; g.fillStyle = color(css); g.fillText(text, x, y); g.textAlign = "left"; };
    const pill = (x, y, w2, h2) => { g.beginPath(); if (g.roundRect) g.roundRect(x, y, w2, h2, h2 / 2); else g.rect(x, y, w2, h2); g.fill(); };
    if (lanes) {
      const row = Math.max(10, Math.min(24, Math.floor((plotBottom - 6) / Math.max(1, lanes.length))));
      if (!lanes.length) label("no field inside changed", x0 + 6, 14, "--mut");
      lanes.forEach((lane, i) => {
        const y = 4 + i * row;
        g.fillStyle = color("--track"); g.fillRect(x0, y, w, row - 3);
        g.fillStyle = color(lane.other ? "--mut" : structure ? "--delta" : lane.warned ? "--err" : "--series");
        for (let b = 0; b < result.buckets; b++) if (lane.counts[b]) g.fillRect(Math.floor(left(b)), y, Math.ceil(slice), row - 3);
        label(fit(laneText(lane), gutter - 12), gutter - 6, y + (row - 3) / 2, lane.warned ? "--err" : lane.other ? "--mut" : "--fg", "right");
      });
    } else if (result.kind !== "none") {
      const top = 8, bot = plotBottom - 6, y = v => bot - (v - low) / (high - low) * (bot - top);
      const outside = b => (rules.min != null && result.min[b] < rules.min) || (rules.max != null && result.max[b] > rules.max);
      g.fillStyle = color("--grid");
      for (const v of ticks) g.fillRect(x0, Math.round(y(v)), w, 1);  // light grid lines at the values of the axis
      for (const v of ticks) label(fit(formatNumber(v), gutter - 12), gutter - 6, y(v), "--mut", "right");
      for (let b = 0; b < result.buckets; b++) {
        if (!result.count[b]) continue;
        g.fillStyle = color(result.warned[b] || outside(b) ? "--err" : "--series"); g.globalAlpha = 0.35;
        const y1 = y(result.max[b]), y2 = y(result.min[b]);
        g.fillRect(Math.floor(left(b)), y1 - 1, Math.ceil(slice), Math.max(2, y2 - y1 + 2));
      }
      g.globalAlpha = 1; g.strokeStyle = color("--series"); g.lineWidth = 1.5; g.beginPath();
      let on = false;
      for (let b = 0; b < result.buckets; b++) { if (!result.count[b]) { on = false; continue; } const x = left(b) + slice / 2, v = y(result.sum[b] / result.count[b]); if (on) g.lineTo(x, v); else g.moveTo(x, v); on = true; }
      g.stroke();
      g.setLineDash([5, 4]); g.strokeStyle = color("--warn"); g.lineWidth = 1;
      for (const [name, limit] of [["min", rules.min], ["max", rules.max]]) {
        if (limit == null) continue;
        g.beginPath(); g.moveTo(x0, y(limit)); g.lineTo(x0 + w, y(limit)); g.stroke();
        const text = `rule ${name} ${formatNumber(limit)}`, tw = g.measureText(text).width + 12;
        const ty = name === "max" ? Math.max(8, y(limit) - 9) : Math.min(plotBottom - 8, y(limit) + 9);
        g.fillStyle = color("--rulebg"); pill(x0 + w - tw - 4, ty - 7, tw, 14);
        label(text, x0 + w - tw / 2 - 4, ty, "--rulefg", "center");
      }
      g.setLineDash([]);
    }
    if (strip) {
      const y = plotBottom + 3;
      g.fillStyle = color("--track"); g.fillRect(x0, y, w, strip - 3);
      g.fillStyle = color("--delta");
      for (let b = 0; b < result.buckets; b++) if (changes.counts[b]) g.fillRect(Math.floor(left(b)), y, Math.ceil(slice), strip - 3);
      g.font = `10px ${ui}`; label("changes", gutter - 6, y + (strip - 3) / 2, "--mut", "right");
    }
    // the time axis: the start, the middle and the end of the chart
    g.font = `10px ${mono}`;
    const times = axisTimes(result);
    label(times[0], x0, bottom + 8, "--mut", "left"); label(times[1], x0 + w / 2, bottom + 8, "--mut", "center"); label(times[2], x0 + w, bottom + 8, "--mut", "right");
    drawSel();
  }
  function bucketAt(event) {
    const r = $("cv").getBoundingClientRect(), res = F.result, fr = F.frame;
    return res && fr ? Math.max(0, Math.min(res.buckets - 1, Math.floor((event.clientX - r.left - fr.left) / Math.max(1, fr.width - 1) * res.buckets))) : -1;
  }
  /** Whether the pointer is over the plot (not over the gutter of the names). */
  function overPlot(event) { const fr = F.frame; return Boolean(fr) && event.clientX - $("cv").getBoundingClientRect().left >= fr.left; }
  function chartClick(event) {
    const res = F.result, b = bucketAt(event); if (!res || b < 0 || !overPlot(event)) return;
    setMark(event, null);  // Shift+click keeps the message selected as the mark
    vscode.postMessage({ type: "selectTs", path: F.path, ts: pointTs(res, b) });
  }
  /** A right-click on the chart: Copy #N = value of the message a click there
      selects (the context of the point under the mouse, set before VS Code reads it). */
  function chartMenu(event) {
    const res = F.result, b = bucketAt(event), cv = $("cv");
    cv.setAttribute("data-vscode-context", res && b >= 0 && F.field && overPlot(event) ? menuContext("point", { session: F.path, field: F.field, ts: pointTs(res, b) }) : NO_MENU);
  }
  /** On hover a dashed line at the slice and a box at the pointer with what the line
      under the chart said before. */
  function chartHover(event) {
    const res = F.result, fr = F.frame, cv = $("cv"), tip = $("tip"), hline = $("hline"); if (!res || !fr || !tip) return;
    const r = cv.getBoundingClientRect(), px = event.clientX - r.left, py = event.clientY - r.top;
    const b = bucketAt(event);
    if (b < 0 || px < fr.left || py > fr.height) { tip.hidden = true; hline.hidden = true; return; }
    const at = clock(res.start + b * res.span / res.buckets);
    let text = at;
    if (res.kind === "band" && res.count[b]) text += `: ${formatNumber(res.min[b])} … ${formatNumber(res.max[b])}, mean ${formatNumber(res.sum[b] / res.count[b])} (${plural(res.count[b], "value")})`;
    else if (res.kind === "states") { const here = chartLanes(res).filter(l => l.counts[b]).map(l => `${l.key} ×${l.counts[b]}`); text += here.length ? `: ${here.join(", ")}` : ": no value"; }
    else if (res.kind === "none") { const here = changeLanes(res.changes).filter(l => l.counts[b]).map(l => `${l.key} ×${l.counts[b]}`); text += here.length ? `: changed ${here.join(", ")}` : ": no change"; }
    if (res.changes.counts[b]) text += `; changed in ${plural(res.changes.counts[b], "message")}`;
    hline.hidden = false;
    hline.style.left = `${Math.round(fr.left + (b + 0.5) / res.buckets * (fr.width - 1))}px`; hline.style.height = `${fr.height}px`;
    tip.textContent = text; tip.hidden = false;
    const place = tipPlace(px, py, cv.clientWidth, cv.clientHeight, tip.offsetWidth, tip.offsetHeight);
    tip.style.left = `${place.left}px`; tip.style.top = `${place.top}px`;
  }
  const N = n => Number(n).toLocaleString("en-US");
  function drawSummary() {
    const res = F.result; if (!res) { $("chh").innerHTML = "<b>Changes</b>"; $("trans").innerHTML = ""; return; }
    const c = res.changes, listed = listEntries().length, partial = Boolean(F.list && F.list.from);
    // A panel header "Changes" with a count pill; the transitions as chips (a click
    // shows only those changes); the latest N listed said in the header
    const title = `Changed in ${plural(c.changes, "message")} of ${N(c.compared)} compared. Click: that message. Shift+click: the time from the message selected.`;
    const count = F.chip ? `${N(shownEntries().length)} of ${N(listed)} listed` : `${N(c.changes)} of ${N(c.compared)}`;
    const note = partial ? (F.chip ? `the filter is over the latest ${N(listed)} listed` : `the latest ${N(listed)} are listed`) : "";
    $("chh").innerHTML = `<b>Changes</b><span class="pill" title="${esc(title)}">${count}</span>${note ? `<span class="mut note" title="${esc(note)}">${note}</span>` : ""}`;
    const single = c.fields.every(f => f.relative === "");
    if (single && c.fields.length && c.fields[0].transitions.length) {
      $("trans").innerHTML = c.fields[0].transitions.map(([t, n]) => `<button class="chip mono" data-a="chip" data-v="${esc(t)}" aria-pressed="${F.chip === t}" title="Only these changes (of those listed)">${esc(t)}<i>${N(n)}×</i></button>`).join("")
        + (F.chip ? '<button class="chip clr" data-a="chip" data-v="" title="All the changes">✕ all</button>' : "");
    } else if (!single) {
      const fields = [...c.fields].sort((a, b) => b.changes - a.changes).slice(0, 6);
      $("trans").innerHTML = fields.map(f => `<button class="chip mono" data-a="field" data-v="${esc(f.path)}" title="Chart ${esc(f.path)}">${esc(f.relative)}<i>${N(f.changes)}</i></button>`).join("");
    } else $("trans").innerHTML = "";
  }
  function drawList() {
    const box = $("clist"), space = $("cspace"); if (!box || !space) return;
    const list = shownEntries(), mark = markedChange(list, F.selN);
    const mark2 = F.mark ? markedChange(list, F.mark.n) : -1;  // The mark of Shift+click, paler
    const older = F.list && F.list.from ? 1 : 0;  // a first row: it loads the older changes, or says they are not kept
    space.style.height = `${(list.length + older) * ROW_H}px`;
    const first = Math.max(0, Math.floor(box.scrollTop / ROW_H) - 5), last = Math.min(list.length + older, Math.ceil((box.scrollTop + box.clientHeight) / ROW_H) + 5);
    let h = "";
    for (let i = first; i < last; i++) {
      if (older && i === 0) {
        h += canLoadOlder(F.list) ? `<div class="ci older" style="top:0px" data-a="older" title="The changes before #${(F.list.from + 1).toLocaleString("en-US")}">↑ Load older changes</div>`
          : `<div class="ci older mut" style="top:0px">The latest ${LIST_LIMIT.toLocaleString("en-US")} changes are listed; older ones are not kept here.</div>`;
        continue;
      }
      const [n, ts, text] = list[i - older];
      const cls = i - older === mark ? "sel" : i - older === mark2 ? "sel2" : "";
      h += `<div class="ci ${cls}" style="top:${i * ROW_H}px" data-n="${n}" title="${esc(text)}"><span class="t">${clock(ts)}</span><span>#${(n + 1).toLocaleString("en-US")}</span><span class="x">${esc(shortChange(F.field, text))}</span></div>`;
    }
    const none = F.result && !list.length ? `<div class="empty" style="top:${older * ROW_H}px">${F.chip ? "No change with this transition among those listed." : "This field does not change in this session."}</div>` : "";
    space.innerHTML = h + none;
  }
  /** D-54: the change count beside a full-width bar; a message number with its time (pale). */
  function meter(n, top) { return `<span class="meter"><span class="track"><span class="fill" style="width:${n > 0 ? Math.max(1, Math.round(100 * n / top)) : 0}%"></span></span><b>${N(n)}</b></span>`; }
  function when(n, ts) { return n == null ? "" : `<span class="when"><b>#${(n + 1).toLocaleString("en-US")}</b>${ts == null ? "" : `<small>${clock(ts)}</small>`}</span>`; }
  function drawWhatChanges() {
    const wc = F.wc;
    if (!wc) { $("main").innerHTML = `<div class="empty">Reading the session…</div>`; return; }
    const agrees = wcFilter(F.wcFind);
    const all = wc.fields.filter(f => agrees(f.path)).sort((a, b) => b.changes - a.changes || (a.path < b.path ? -1 : 1));
    const fields = all.filter(f => f.changes > 0);  // D-54: the fields that never changed in one row at the end
    const top = Math.max(1, ...fields.map(f => f.changes));
    const cells = f => `<td>${meter(f.changes, top)}</td><td class="num">${when(f.first, f.first_ts)}</td><td class="num">${when(f.last, f.last_ts)}</td>`;
    const row = r => {
      const f = r.field;
      if (r.kind === "nevers") return `<tr class="never nevers" data-a="wcNever" title="${r.toggle ? "Close" : "Open: the fields that never changed"}" data-vscode-context="${esc(NO_MENU)}"><td colspan="4"><span class="tw" aria-expanded="${r.toggle}">${r.toggle ? "⌄" : "▸"}</span>${esc(plural(r.count, "field"))} never changed</td></tr>`;
      if (r.kind === "never") return `<tr class="never"><td class="mut item" colspan="4">${esc(plural(r.never, "item"))} never changed</td></tr>`;
      const pick = `class="pick${r.kind === "item" || r.never ? " item" : ""}" data-a="field" data-v="${esc(f.path)}" data-vscode-context="${esc(menuContext("change", { session: F.path, field: f.path }))}"`;
      if (r.kind === "item" || r.never) return `<tr ${pick}><td class="mono item">${esc(f.path)}</td>${cells(f)}</tr>`;
      const toggle = r.toggle === null ? "" : `<span class="tw" data-a="wcOpen" data-v="${esc(f.path)}" role="button" aria-expanded="${r.toggle}" title="${r.toggle ? "Close" : "Open: the items that changed"}">${r.toggle ? "⌄" : "▸"}</span>`;
      return `<tr ${pick}><td class="mono">${toggle}${esc(f.path)}${f.members > 1 ? ` <span class="mut">(${f.members})</span>` : ""}</td>${cells(f)}</tr>`;
    };
    const body = wcRows(fields, F.wcOpen).map(row).join("") + wcNeverRows(all, F.wcNever).map(row).join("");
    $("main").innerHTML = `<div class="wc"><div class="wchead"><span class="find"><input id="wcFind" placeholder="Find a field" value="${esc(F.wcFind)}" aria-label="Filter the fields"></span><span class="mut">Group [*]</span>${groupSwitch(F.wcGroup)}<span class="sp"></span><span class="pill">${plural(wc.decoded, "decoded message")}</span><span class="info" title="A field changes when it differs from the message before. Click a row: its chart. The fields that never changed are in one row at the end.">i</span></div>
      <div class="tblp"><table><thead><tr><th>Field</th><th class="meterh">Changes</th><th class="num">First</th><th class="num">Last</th></tr></thead><tbody>
      ${body || `<tr class="never"><td class="mut" colspan="4">No field agrees with “${esc(F.wcFind)}”.</td></tr>`}
      </tbody></table></div></div>`;
    const input = /** @type {HTMLInputElement} */ ($("wcFind"));
    input.addEventListener("input", () => { F.wcFind = input.value; const at = input.selectionStart; drawWhatChanges(); const again = /** @type {HTMLInputElement} */ ($("wcFind")); again.focus(); again.setSelectionRange(at, at); });
  }
  /** What the list of a Watch path keeps (groups closed, [*] fields opened, scroll). */
  function watchUi() {
    const ui = F.watchUi[F.watch] || (F.watchUi[F.watch] = { open: {}, items: {}, scroll: 0 });
    return ui;
  }
  function keepWatchUi() { vscode.setState({ ...(vscode.getState() || {}), watch: F.watchUi }); }
  let watchShown = false;  // the list is drawn (its scroll place may be kept)
  function drawWatch() {
    const data = F.watchData, main = $("main");
    watchShown = false;
    if (!data) { main.innerHTML = `<div class="empty">Reading the session…</div>`; return; }
    if (!data.decoded) { main.innerHTML = `<div class="empty">No message yet: nothing changed so far.</div>`; return; }
    const ui = watchUi(), list = watchList(data, F.watch, ui.open, ui.items);
    const decoded = plural(data.decoded, "decoded message");
    if (!list.fields) { main.innerHTML = `<div class="empty">No field of this session is under ${esc(F.watch)} (${decoded}).</div>`; return; }
    if (!list.rows.length) { main.innerHTML = `<div class="empty">None of the ${esc(plural(list.fields, "field"))} under ${esc(F.watch)} changed in ${decoded}.</div>`; return; }
    const top = Math.max(1, ...list.rows.filter(r => r.kind === "group").map(r => r.changes));
    const cells = n => `<td>${meter(n, top)}</td>`;  // The table of What changes
    const pick = path => `class="pick" data-a="watchField" data-v="${esc(path)}" title="Chart ${esc(path)}" data-vscode-context="${esc(menuContext("change", { session: F.path, field: path }))}"`;
    const row = r => {
      if (r.kind === "group") {
        return `<tr class="grp" data-a="watchGroup" data-v="${esc(r.path)}" title="${r.open ? "Close" : "Open"}" data-vscode-context="${esc(NO_MENU)}"><td class="mono"><span class="tw" aria-expanded="${r.open}">${r.open ? "⌄" : "▸"}</span>${esc(r.path || "(top level)")} <span class="mut">· ${r.changed} of ${esc(plural(r.fields, "field"))} changed</span></td>${cells(r.changes)}</tr>`;
      }
      if (r.kind === "never") return `<tr class="never"><td class="mut wi" colspan="2">${esc(plural(r.never, "item"))} never changed</td></tr>`;
      if (r.kind === "item") return `<tr ${pick(r.field.path)}><td class="mono wi">${esc(r.name)}</td>${cells(r.field.changes)}</tr>`;
      const toggle = r.toggle === null ? "" : `<span class="tw" data-a="watchItems" data-v="${esc(r.field.path)}" role="button" aria-expanded="${r.toggle}" title="${r.toggle ? "Close" : "Open: the items that changed"}">${r.toggle ? "⌄" : "▸"}</span>`;
      return `<tr ${pick(r.field.path)}><td class="mono wf">${toggle}${esc(r.name)}${r.field.members > 1 ? ` <span class="mut">(${r.field.members})</span>` : ""}</td>${cells(r.field.changes)}</tr>`;
    };
    main.innerHTML = `<div class="wc watch"><div class="wchead"><span class="pill">${decoded}</span><span class="sp"></span><span class="info" title="A field changes when it differs from the message before. Click a field: its chart.">i</span></div>
      <div class="tblp"><table><thead><tr><th>Structure / field</th><th class="meterh">Changes</th></tr></thead><tbody>
      ${list.rows.map(row).join("")}
      ${list.never ? `<tr class="never"><td class="mut" colspan="2">${esc(plural(list.never, "field"))} never changed</td></tr>` : ""}
      </tbody></table></div></div>`;
    main.scrollTop = ui.scroll || 0;  // the list as it was left
    watchShown = true;
  }
  let scrollKept = null;
  $("main").addEventListener("scroll", () => {
    if (F.view !== "watch" || !F.watch || !watchShown) return;
    watchUi().scroll = $("main").scrollTop;
    clearTimeout(scrollKept); scrollKept = setTimeout(keepWatchUi, 200);
  });
  document.addEventListener("click", event => {
    const t = /** @type {HTMLElement} */ (event.target);
    const a = t.closest("[data-a]");
    if (a) {
      const act = a.getAttribute("data-a"), v = a.getAttribute("data-v") || "";
      if (act === "pick") vscode.postMessage({ type: "pick", path: F.path });
      else if (act === "view") { F.view = v; vscode.postMessage({ type: "view", view: v }); draw(); load(); wantValue(); }
      else if (act === "delta") {
        F.delta = !F.delta; draw();
        const on = F.delta, field = F.field;
        (on && F.result ? changedNumbers() : Promise.resolve([])).then(changed => {
          if (F.delta === on && F.field === field) {
            F.sent = on && F.changed ? { store: F.changed, last: changed.length ? changed[changed.length - 1] : null } : null;
            vscode.postMessage({ type: "delta", path: F.path, on, field, changed, total: F.changed ? F.changed.total : changed.length, first: F.chartFirst });
            draw();
          }
        }).catch(error => { F.error = String(error && error.message || error); draw(); });
      }
      else if (act === "older") loadOlder();
      // D-54: Group [*] On/Off, the row of the fields never changed, a transition chip, ✕ of the mark
      else if (act === "wcGroup") {
        const on = v === "1";
        if (on !== F.wcGroup) { F.wcGroup = on; vscode.setState({ ...(vscode.getState() || {}), wcGroup: F.wcGroup }); F.wc = null; drawWhatChanges(); load(); }
      }
      else if (act === "wcNever") { F.wcNever = !F.wcNever; vscode.setState({ ...(vscode.getState() || {}), wcNever: F.wcNever }); drawWhatChanges(); }
      else if (act === "chip") {
        F.chip = v && F.chip !== v ? v : null; F.markSeen = null;
        const box = $("clist"); if (box) box.scrollTop = 0;
        userScrollAt = -Infinity; drawSummary(); drawList(); keepMarkSeen();
      }
      else if (act === "unmark") { F.mark = null; drawSel(); }
      else if (act === "wcOpen") {  // D-53 point 5: a grouped row opens on its items (not its chart)
        if (F.wcOpen[v]) delete F.wcOpen[v]; else F.wcOpen[v] = true;
        vscode.setState({ ...(vscode.getState() || {}), wcOpen: F.wcOpen });
        drawWhatChanges();
      }
      else if (act === "field") { vscode.postMessage({ type: "choose", path: F.path, field: v }); }
      // The Watch list; a group opens or closes, a [*] field opens on its items, a field charts
      else if (act === "watchGroup") { const ui = watchUi(); if (ui.open[v] === false) delete ui.open[v]; else ui.open[v] = false; keepWatchUi(); drawWatch(); }
      else if (act === "watchItems") { const ui = watchUi(), row = watchList(F.watchData, F.watch, ui.open, ui.items).rows.find(r => r.kind === "field" && r.field.path === v); ui.items[v] = !(row && row.toggle); keepWatchUi(); drawWatch(); }
      else if (act === "watchField") { watchUi().scroll = $("main").scrollTop; keepWatchUi(); vscode.postMessage({ type: "choose", path: F.path, field: v, from: "watch" }); }
      else if (act === "back") { F.view = "watch"; vscode.postMessage({ type: "view", view: "watch" }); draw(); load(); }
      return;
    }
    const ci = t.closest(".ci[data-n]");
    if (ci) { const n = Number(ci.getAttribute("data-n")); setMark(event, n); vscode.postMessage({ type: "selectN", path: F.path, n }); }
  });
  // No menu on the bar (its buttons and chips): not even Cut, Copy, Paste.
  document.addEventListener("contextmenu", event => { if (/** @type {HTMLElement} */ (event.target).closest("#bar")) event.preventDefault(); });
  window.addEventListener("resize", () => drawChart());
  if (typeof ResizeObserver === "function") new ResizeObserver(() => { drawChart(); drawList(); }).observe(document.body);
  vscode.postMessage({ type: "ready" });
  draw();
})();
