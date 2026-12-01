"use strict";

/* -------------------------------------------------------------------- api ---
   The program's answers. Paths are relative to the served recording directory. */

function token() { return typeof location === "undefined" ? "" : new URLSearchParams(location.search).get("token") || ""; }

// With ``body``, a POST of the control API (D-30): the body is JSON, the token stays in the address.
// ``binary``: true for bytes, "exact" for JSON whose large integers must stay exact (parseExactJson).
async function api(name, query = {}, binary = false, body = undefined) {
  const url = new URL(`api/${name}`, location.href);
  for (const [key, value] of Object.entries({ ...query, token: token() })) url.searchParams.set(key, value);
  const options = body === undefined ? { cache: "no-store" }
    : { method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch(url, options);
  if (!response.ok) throw new Error((await response.text()) || `${response.status} ${response.statusText}`);
  if (binary === "exact") return parseExactJson(await response.text());
  return binary ? response.arrayBuffer() : response.json();
}

function split(path) { return String(path || "").split("/").filter(Boolean); }
function join(...parts) { return parts.filter(p => p !== "" && p != null).join("/"); }

/* Layout arithmetic (pure; tested in tests/test_viewer.py). The page never scrolls: a pane
   that does not fit gets less than its minimum, never more than there is. */
function fitSize(wanted, low, high) {  // wanted within [low, high]; the upper limit wins when they cross
  const top = Math.max(0, high);
  return Math.min(Math.max(wanted, Math.min(low, top)), top);
}
function splitHeight(total, fixed, share, minTop, minBottom) {  // the top part of what is left after the fixed parts
  const free = Math.max(0, total - fixed);
  return fitSize(Math.round(share * free), minTop, free - minBottom);
}

/* --------------------------------------------------------------- sessions ---
   See docs/RECORDING_FORMAT.md; the program reads the files. */

const STATUS = ["decoded", "warning", "error", "unmatched"];
// UNMATCHED: stopped at an ID check of the schema, a message of another type (D-17).
const DECODED = 0, WARNING = 1, ERROR = 2, UNMATCHED = 3;

function parseIsoMicros(text) {
  const millis = Date.parse(text);
  if (Number.isNaN(millis)) return null;
  const fraction = /\.(\d+)/.exec(text);
  const micros = fraction ? Number((fraction[1] + "000000").slice(3, 6)) : 0;
  return millis * 1000 + micros;
}

// The index columns: time (float64), length (uint32), status (uint8). While recording, the
// buffer may hold more rows than the summary counted: the columns start where the buffer's
// own row count puts them, and only the rows both know of are shown.
function indexColumns(buffer, summaryCount) {
  const rows = Math.floor(buffer.byteLength / 13);
  const count = Math.min(summaryCount, rows);
  return {
    count,
    ts: new Float64Array(buffer, 0, count),
    length: new Uint32Array(buffer, 8 * rows, count),
    status: new Uint8Array(buffer, 12 * rows, count),
  };
}

/* The messages of several sessions in time order (Together): which session and which
   message each row is. Each session is { ts, count }. */
function mergeByTime(sessions) {
  const total = sessions.reduce((sum, s) => sum + s.count, 0);
  const which = new Uint16Array(total), number = new Uint32Array(total), ts = new Float64Array(total);
  let k = 0;
  sessions.forEach((s, i) => { for (let n = 0; n < s.count; n++, k++) { which[k] = i; number[k] = n; ts[k] = s.ts[n]; } });
  const order = new Uint32Array(total).map((_, i) => i).sort((a, b) => ts[a] - ts[b] || which[a] - which[b] || number[a] - number[b]);
  return { count: total, session: order.map(i => which[i]), number: order.map(i => number[i]), ts: Float64Array.from(order, i => ts[i]) };
}

/* The position in a sorted list of times nearest to ``value``. */
function nearestIndex(ts, count, value) {
  if (!count) return -1;
  let low = 0, high = count - 1;
  while (low < high) { const mid = (low + high) >> 1; if (ts[mid] < value) low = mid + 1; else high = mid; }
  if (low > 0 && value - ts[low - 1] <= ts[low] - value) low--;
  return low;
}

class Session {
  static async load(path) {
    const [summary, buffer] = await Promise.all([api("session", { path }), api("index", { path }, true)]);
    const session = new Session();
    session.path = path;
    session.info = summary.info;
    session.infoModified = summary.infoModified;
    session.running = Boolean(summary.running);  // being recorded now: the page polls it (D-30)
    session.first = summary.first;  // the first data file: when it changes, the messages were numbered again
    Object.assign(session, indexColumns(buffer, summary.count));
    session.drops = summary.drops.map(d => ({ ts: parseIsoMicros(d.timestamp), kind: d.kind, count: d.count, last: d.last }))
      .filter(d => d.ts !== null).sort((a, b) => a.ts - b.ts);
    return session;
  }
  entry(n) { return { ts: this.ts[n], length: this.length[n], status: this.status[n] }; }
  message(n) { return api("message", { path: this.path, n }, "exact"); }  // decoded values as sent
  range() {  // the time range of the timeline and the charts: messages and drop events
    const first = [this.count ? this.ts[0] : Infinity, ...this.drops.map(d => d.ts)];
    const last = [this.count ? this.ts[this.count - 1] : -Infinity, ...this.drops.map(d => d.ts)];
    const start = Math.min(...first), end = Math.max(...last);
    return { start, end, span: Math.max(1, end - start) };
  }
  nearest(ts) {  // first message at or after ts, or the last one
    let low = 0, high = this.count;
    while (low < high) { const mid = (low + high) >> 1; if (this.ts[mid] < ts) low = mid + 1; else high = mid; }
    return Math.min(low, this.count - 1);
  }
}

function sessionState(info, modified, running = false) {
  if (running) return ["running", "running", "state-recording"];
  if (info && info.end) return ["ended", "ended properly", "state-ended"];
  if (info && info.recovered) return ["broken", "not shut down properly (repaired)", "state-broken"];
  if (modified && Date.now() - modified < 30000) return ["recording", "still recording", "state-recording"];
  return ["broken", "not shut down properly", "state-broken"];
}

/* ------------------------------------------------------------ field charts ---
   The program summarizes a field over the session in CHART_BUCKETS time slices
   of the timeline's range (numbers by minimum, maximum, sum and count; every
   value by its distinct value, up to 32 of them) and follows its changes; the
   page only draws. Many distinct numbers make a band, anything else state lanes;
   a structure gets one lane per field inside it that changed. */

const CHART_LANES = 12, CHART_LANE_LIMIT = 32, CHANGE_LIST = 50000;
// At most this many messages of a rule, and of a chart's changes, are kept (the latest).
const RULE_LIMIT = 1000000, CHANGED_LIMIT = 1000000;

function parseFieldPath(text) {
  const tokens = [], token = /\s*(?:(\.)?\s*([A-Za-z_][A-Za-z0-9_]*)|\[\s*(\d+|\*)\s*\])\s*/y;
  const source = String(text).trim();
  while (token.lastIndex < source.length) {
    const start = token.lastIndex, match = token.exec(source);
    if (!match || (match[2] !== undefined && Boolean(match[1]) !== (tokens.length > 0))) {
      throw new Error(`invalid field path "${source}" at "${source.slice(start)}": use names with dots and [n] or [*], as in a.b[*].c`);
    }
    tokens.push(match[2] !== undefined ? match[2] : (match[3] === "*" ? "*" : Number(match[3])));
  }
  if (!tokens.length || typeof tokens[0] !== "string") throw new Error(`invalid field path "${source}"`);
  return tokens;
}
function formatFieldPath(tokens) {
  return tokens.map((t, i) => typeof t === "number" || t === "*" ? `[${t}]` : (i ? `.${t}` : t)).join("");
}

/* Lanes to draw: by number when all have one, else by name; beyond CHART_LANES the rarest go to "other". */
function chartLanes(result) {
  let lanes = [...result.lanes];
  const other = { key: "other values", counts: Uint32Array.from(result.other), total: result.totals.other, warned: 0, other: true };
  if (lanes.length > CHART_LANES) {
    lanes.sort((a, b) => b.total - a.total);
    for (const lane of lanes.slice(CHART_LANES - 1)) {
      for (let b = 0; b < other.counts.length; b++) other.counts[b] += lane.counts[b];
      other.total += lane.total; other.warned += lane.warned;
    }
    lanes = lanes.slice(0, CHART_LANES - 1);
  }
  const numbered = lanes.every(lane => lane.number !== undefined);
  lanes.sort((a, b) => numbered ? b.number - a.number : (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  if (other.total) lanes.push(other);
  return lanes;
}

/* The lanes of a structure's chart: its fields that changed, most changes first;
   beyond CHART_LANES the rest share one lane. */
function changeLanes(changes) {
  const fields = changes.fields.filter(field => field.changes)
    .sort((a, b) => b.changes - a.changes || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  const lanes = fields.map(field => ({ key: field.relative || field.path, counts: field.counts, total: field.changes }));
  if (lanes.length <= CHART_LANES) return lanes;
  const rest = lanes.slice(CHART_LANES - 1);
  const other = { key: `${rest.length} other fields`, counts: new Uint32Array(changes.counts.length), total: 0, other: true };
  for (const lane of rest) {
    for (let b = 0; b < other.counts.length; b++) other.counts[b] += lane.counts[b];
    other.total += lane.total;
  }
  return [...lanes.slice(0, CHART_LANES - 1), other];
}

/* -------------------------------------------------------------- formatting */

const pad = (value, width = 2) => String(value).padStart(width, "0");
function formatTime(micros) {
  const date = new Date(micros / 1000);
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}
function formatClock(micros) {  // the time of day; the date is in the session line
  const date = new Date(micros / 1000);
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}
function timeZoneLabel(micros) {
  const minutes = -new Date(micros / 1000).getTimezoneOffset();
  const sign = minutes < 0 ? "-" : "+", value = Math.abs(minutes);
  return `UTC${sign}${pad(Math.floor(value / 60))}:${pad(value % 60)}`;
}
function formatDelta(micros) {  // another run's message, against the one shown
  const ms = Math.abs(micros) / 1000;
  if (ms < 0.5) return "same time";
  const text = ms < 1000 ? `${ms < 10 ? ms.toFixed(1) : Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
  return `${text} ${micros > 0 ? "later" : "earlier"}`;
}
function formatDuration(seconds) {
  if (!(seconds >= 0)) return "";
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds % 3600 / 60), s = Math.floor(seconds % 60);
  return h ? `${h} h ${pad(m)} min` : m ? `${m} min ${pad(s)} s` : `${s} s`;
}
function formatBytes(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let unit = 0;
  while (bytes >= 1024 && unit < units.length - 1) { bytes /= 1024; unit++; }
  return `${unit ? bytes.toFixed(1) : bytes} ${units[unit]}`;
}
function el(tag, attributes, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes || {})) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) if (child != null) node.append(child instanceof Node ? child : String(child));
  return node;
}

/* JSON with every integer kept exact: JSON.parse turns a number into a double, so a 64-bit
   field such as 4611686018427387926 would read 4611686018427388000, and two such values
   could look equal. An integer that a double cannot hold becomes its digits as a string
   (shown as sent, compared as text); every other value is parsed as usual. */
function parseExactJson(text) {
  return JSON.parse(String(text).replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,
    token => token[0] === '"' || /[.eE]/.test(token) || Number.isSafeInteger(Number(token)) ? token : `"${token}"`));
}

/* A key of the viewer's shortcuts: letters in lower case whatever Caps Lock does, and
   ``back`` for Shift (Shift+N: the previous anomaly). */
function shortcutKey(event) {
  const key = String(event.key || "");
  return { key: key.length === 1 ? key.toLowerCase() : key, back: Boolean(event.shiftKey) };
}

/* A name cut to ``limit`` characters, with "…" when it was longer (the full name goes in a title). */
function shortName(name, limit) {
  const text = String(name);
  return text.length <= limit ? text : `${text.slice(0, Math.max(1, limit - 1))}…`;
}

/* Round times between start and end (microseconds) every ``unit``, round in local time: each
   tick is rounded with the offset of its own moment, so the ticks stay on round hours after
   a daylight-saving change. ``zoneAt`` gives the offset (µs, as getTimezoneOffset) at a time. */
function timeTicks(start, end, unit, zoneAt = ts => new Date(ts / 1000).getTimezoneOffset() * 60e6) {
  const round = ts => Math.ceil((ts - zoneAt(ts)) / unit) * unit + zoneAt(ts);
  const ticks = [];
  for (let tick = round(start); tick < end && ticks.length < 10000; ) {
    ticks.push(tick);
    const next = round(tick + unit);
    tick = next > tick ? next : tick + unit;
  }
  return ticks;
}

/* Texts of a chart: its summary and one time slice. */

const formatNumber = value => Number.isInteger(value) ? String(value) : Number(value.toPrecision(6)).toString();
const plural = (count, word) => `${count.toLocaleString("en-US")} ${word}${count === 1 ? "" : "s"}`;

// The limits drawn as lines, and used to mark values outside them, for a field's rules.
// A field with conditional rules gets none: whether a value broke one depends on the other
// fields of its message, which only the monitor knew (D-15). Its red marks are the warnings
// the monitor recorded.
function chartLimits(rules) {
  if (!rules || (rules.conditional || []).length) return {};
  return rules;
}

function chartSummary(result, rules) {
  const t = result.totals;
  const parts = [`${result.path}: ${plural(t.withValue, "message")} of ${t.messages.toLocaleString("en-US")} have it`];
  if (t.values !== t.withValue) parts.push(plural(t.values, "value"));
  if (result.kind === "band") parts.push(`range ${formatNumber(result.low)} … ${formatNumber(result.high)}`);
  if (result.kind === "states") parts.push(t.other ? `more than ${CHART_LANE_LIMIT} distinct values` : plural(result.lanes.length, "distinct value"));
  if (rules) {
    const limits = rule => [rule.min != null ? `min ${formatNumber(rule.min)}` : "", rule.max != null ? `max ${formatNumber(rule.max)}` : "",
      (rule.expected || []).length ? `expected ${rule.expected.join(", ")}` : "",
      rule.never_decreases ? "never decreases" : ""].filter(Boolean).join(", ");
    const plain = limits(rules);
    if (plain) parts.push(`rule: ${plain}`);
    // Conditional rules are listed with their condition; only the monitor decides when they apply.
    for (const rule of rules.conditional || []) parts.push(`rule: ${limits(rule)} when ${rule.when}`);
  }
  if (t.warned) parts.push(`${plural(t.warned, "value")} warned about (red)`);
  if (t.special) parts.push(`${plural(t.special, "value")} NaN, infinite or null, not drawn`);
  if (t.structs === t.values && t.values) parts.push("a structure: the chart shows when the fields inside it changed");
  else if (t.structs) parts.push(`${plural(t.structs, "value")} are structures or arrays, not drawn`);
  if (!t.withValue) parts.push("no message has this field: check the path (array elements are [n] or [*])");
  return parts.join("; ");
}

function describeBucket(result, b) {
  const from = result.start + b * result.span / result.buckets;
  const time = formatTime(from);
  if (result.kind === "band") {
    if (!result.count[b]) return `${time}: no value`;
    return `${time}: min ${formatNumber(result.min[b])}, max ${formatNumber(result.max[b])}, mean ${formatNumber(result.sum[b] / result.count[b])}, ${plural(result.count[b], "value")}`
      + (result.warned[b] ? `, ${result.warned[b]} warned about` : "");
  }
  const present = chartLanes(result).filter(lane => lane.counts[b]).map(lane => `${lane.key} ×${lane.counts[b]}`);
  return `${time}: ${present.length ? present.join(", ") : "no value"}`;
}

