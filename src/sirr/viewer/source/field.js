/* ---------------------------------------------- the chosen field and its chart */

// state.chart: { path, sessionPath, token, worker, result, rules } of the field chosen.
async function loadFieldList(session) {
  state.fields = null;
  updatePicker();
  let found;
  try { found = await api("fields", { path: session.path }); } catch (error) { found = { fields: [], lengths: {} }; }
  if (state.session !== session) return;  // another session opened meanwhile
  state.fields = { fields: found.fields, lengths: new Map(Object.entries(found.lengths)) };
  updatePicker();
  if (state.chart) renderElementPickers(state.chart.path);
  if (!$("palette").hidden) filterPalette();
}

function updatePicker() {
  $("picker-path").textContent = state.chart ? state.chart.path : "choose a field";
}

function genericPath(path) { return path.replace(/\[\d+\]/g, "[*]"); }

/* The field palette (F): every field and structure of the session; typing narrows it,
   arrows move, Enter chooses. Structures in bold with their size, members indented. */
const palette = { items: [], active: 0 };
function openPalette() {
  if ($("session").hidden || !state.session) return;
  $("palette").hidden = false;
  $("palette-input").value = "";
  filterPalette();
  $("palette-input").focus();
}
function closePalette() { $("palette").hidden = true; }
function filterPalette() {
  const words = $("palette-input").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const fields = state.fields ? state.fields.fields : [];
  palette.items = fields.filter(field => words.every(word => field.path.toLowerCase().includes(word)));
  const chosen = state.chart ? genericPath(state.chart.path) : "";
  palette.active = words.length ? 0 : Math.max(0, palette.items.findIndex(field => field.path === chosen));
  renderPalette(words);
}
function renderPalette(words = $("palette-input").value.trim().toLowerCase().split(/\s+/).filter(Boolean)) {
  const list = $("palette-list");
  list.textContent = "";
  if (!state.fields) { list.append(el("div", { class: "opt" }, "Reading the field list…")); return; }
  if (!palette.items.length) { list.append(el("div", { class: "opt" }, words.length ? "No field or structure contains that" : "No decoded message to list fields from")); return; }
  const shownItems = palette.items.slice(0, 600);
  shownItems.forEach((field, i) => {
    const option = el("div", { class: `opt${field.struct ? " struct" : ""}${i === palette.active ? " active" : ""}`,
      style: `padding-left:${16 + (words.length ? 0 : field.depth * 14)}px`, onclick: () => { closePalette(); chooseField(field.path); } });
    let text = field.path, at = 0;
    const lower = text.toLowerCase();
    const marks = [];
    for (const word of words) { const k = lower.indexOf(word); if (k >= 0) marks.push([k, k + word.length]); }
    marks.sort((x, y) => x[0] - y[0]);
    for (const [from, to] of marks) {
      if (from < at) continue;
      option.append(text.slice(at, from), el("mark", {}, text.slice(from, to)));
      at = to;
    }
    option.append(text.slice(at));
    option.append(el("span", { class: "k" }, field.struct ? `structure · ${plural(field.fields, "field")}` : ""));
    list.append(option);
  });
  if (palette.items.length > shownItems.length) list.append(el("div", { class: "opt" }, `… ${palette.items.length - shownItems.length} more: type to narrow`));
  const active = list.querySelector(".active");
  if (active) active.scrollIntoView({ block: "nearest" });
}

/* One element choice per [*] or [n] of the chosen path: all elements, or one of them. */
function renderElementPickers(path) {
  const box = $("element-pick");
  box.textContent = "";
  const tokens = parseFieldPath(path);
  tokens.forEach((token, i) => {
    if (token !== "*" && typeof token !== "number") return;
    const list = formatFieldPath([...tokens.slice(0, i).map(t => typeof t === "number" ? "*" : t), "*"]);
    const longest = Math.max((state.fields && state.fields.lengths.get(list)) || 0, token === "*" ? 0 : token + 1);
    const pick = el("select", { title: `Element of ${list}` }, el("option", { value: "*" }, "[*] all elements"));
    for (let k = 0; k < longest; k++) pick.append(el("option", { value: String(k) }, `[${k}]`));
    pick.value = String(token);
    pick.addEventListener("change", () => {
      const next = tokens.slice();
      next[i] = pick.value === "*" ? "*" : Number(pick.value);
      chooseField(formatFieldPath(next));
    });
    const name = list.slice(0, -3).split(".").pop();
    box.append(el("label", { title: list }, name + " ", pick));
  });
}

/* Chooses a field or structure: its chart, change summary and change list. */
function chooseField(path) {
  let normalized;
  try { normalized = formatFieldPath(parseFieldPath(path)); }
  catch (error) { $("chart-status").textContent = error.message; return; }
  $("changes").hidden = $("split-changes").hidden = false;
  $("open-field").hidden = true;
  WC.tab = "field";  // the Field tab; What changes keeps its list for the way back
  showChanges(!layout.changesHidden);
  $("change-list").scrollTop = 0;
  runChart(normalized);  // sets state.chart before it awaits anything
  setPanelTab("field");
  updatePicker();
  renderElementPickers(normalized);
  renderChangeSummary();
  renderChangeList();
  if (state.dataChange) refilter();  // the previous field's changes are no longer anomalies
  else if (state.rows && state.rows.length) select(state.selected);  // mark the field in the detail
}

function closeChart(refresh = true) {
  stopChart();
  const filtered = refresh && state.dataChange && state.chart && state.chart.result;
  state.chart = null;
  $("changes").hidden = $("split-changes").hidden = true;
  setPanelTab("field");
  $("open-field").hidden = false;
  $("element-pick").textContent = "";
  $("chart-status").textContent = "";
  state.dataChange = false;
  $("data-change").setAttribute("aria-pressed", "false");
  updatePicker();
  showDeltaCount();
  applyLayout();
  if (filtered) refilter();
  else if (refresh && state.rows && state.rows.length) select(state.selected);
}

// This page, to the server: a chart asked for again stops the one before it.
const CLIENT = Math.random().toString(36).slice(2) + Date.now().toString(36);
let chartRequest = 0;  // numbers the chart requests, so that the server stops only older ones

function stopChart() {
  if (!state.chart) return;
  state.chart.token = null;  // an answer still coming is dropped
  if (!state.chart.result) api("chart-stop", { client: CLIENT, seq: ++chartRequest }).catch(() => {});  // nor computed
}

/* ``keep``: a running session grew; the chart shown stays until the new one arrives. */
async function runChart(path, keep = false) {
  const session = state.session;
  const token = {};
  const old = keep && state.chart && state.chart.path === path && state.chart.sessionPath === session.path ? state.chart : null;
  state.chart = { path, sessionPath: session.path, token, result: old ? old.result : null, rules: old ? old.rules : null,
                  numbers: old ? old.numbers : null, listed: old ? old.listed : null };
  if (!old) $("chart-hover").textContent = "";
  try {
    parseFieldPath(path);
  } catch (error) {
    $("chart-status").textContent = error.message;
    drawChart();
    return;
  }
  if (!session.count) { $("chart-status").textContent = "No messages in this session."; drawChart(); return; }
  const began = Date.now();
  const tick = () => {
    if (state.chart && state.chart.token === token && !state.chart.result) {
      $("chart-status").textContent = `Reading the session… ${Math.floor((Date.now() - began) / 1000)} s`;
    }
  };
  tick();
  const timer = setInterval(tick, 1000);
  drawChart();
  let result;
  try {
    result = await api("chart", { path: session.path, field: path, client: CLIENT, seq: ++chartRequest });
  } catch (error) {
    if (state.chart && state.chart.token === token) $("chart-status").textContent = error.message || String(error);
    return;
  } finally {
    clearInterval(timer);
  }
  if (!state.chart || state.chart.token !== token) return;  // closed, or another chart started meanwhile
  // The answer lists the latest changes; the message numbers of all changes and
  // the latest CHANGE_LIST changes come in pages of /api/chart-changes.
  let numbers, listed;
  try {
    [numbers, listed] = await Promise.all([chartNumbers(session, path, state.chart.numbers),
                                           chartListed(session, path, result, state.chart.listed)]);
  } catch (error) {
    if (state.chart && state.chart.token === token) $("chart-status").textContent = error.message || String(error);
    return;
  }
  if (!state.chart || state.chart.token !== token) return;
  state.chart.numbers = numbers; state.chart.listed = listed;
  result.changes.list = listed.entries; result.changes.listFrom = listed.from;
  const flags = new Uint8Array(session.count);
  for (const n of numbers.numbers) if (n < flags.length) flags[n] = 1;
  result.changes.changed = flags;
  for (const name of ["min", "max"]) result[name] = result[name].map(v => v === null ? NaN : v);
  state.chart.rules = result.rules;
  state.chart.result = result;
  $("chart-status").textContent = chartSummary(result, state.chart.rules);
  drawChart();
  renderChangeSummary();
  renderChangeList();
  showDeltaCount();
  if (state.dataChange) refilter();
  document.body.dataset.chart = result.kind;  // for automated checks
}

/* The message numbers of a chart's changes: at most CHANGED_LIMIT, the latest. Pages
   from the end (last=1, to=) until the limit or the first change, then from where they stopped (from=); over the limit the oldest go. */
async function chartNumbers(session, path, known) {
  const store = known && known.to <= session.count ? known : { numbers: [], from: null, to: 0, total: 0, done: false };
  for (;;) {
    const back = store.from === null || (store.from > 0 && store.numbers.length < CHANGED_LIMIT);
    const page = await api("chart-changes", { path: session.path, field: path, numbers: "1",
      ...(back ? { last: "1", ...(store.from === null ? {} : { to: store.from }) } : { from: store.to }) });
    const before = [store.from, store.to];
    addChangedNumbers(store, page, back, CHANGED_LIMIT);
    const finished = store.done && !(store.from > 0 && store.numbers.length < CHANGED_LIMIT);
    if (finished || (before[0] === store.from && before[1] === store.to)) return store;
  }
}
function addChangedNumbers(store, page, back, limit) {
  if (back) {
    const first = store.from === null ? Infinity : (store.numbers.length ? store.numbers[0] : Infinity);
    const older = page.changed.filter(n => n < first), room = Math.max(0, limit - store.numbers.length);
    const taken = older.slice(Math.max(0, older.length - room));
    store.numbers = taken.concat(store.numbers);
    if (store.from === null) { store.to = page.to; store.done = page.to >= page.count; }
    store.from = taken.length < older.length ? (store.numbers.length ? store.numbers[0] : page.to) : page.from;
  } else {
    for (const n of page.changed) if (!store.numbers.length || n > store.numbers[store.numbers.length - 1]) store.numbers.push(n);
    if (store.numbers.length > limit) { store.numbers.splice(0, store.numbers.length - limit); store.from = store.numbers[0]; }
    store.to = Math.max(store.to, page.to); store.done = page.to >= page.count;
  }
  store.total = page.changes;
  return store;
}
/* "the latest 1,000,000 of 86,400,000" when a field changed in more messages than are marked. */
function changedNumbersNote(store) {
  return store && store.numbers.length < store.total
    ? `the latest ${store.numbers.length.toLocaleString("en-US")} of ${store.total.toLocaleString("en-US")} messages in which it changed are marked` : "";
}
/* The latest CHANGE_LIST changes of a chart (older viewers listed the first
   ones): the answer's, the older ones loaded before, and pages before them. */
async function chartListed(session, path, result, known) {
  const c = result.changes, count = result.totals.messages;
  let listed = { entries: c.list, from: c.listFrom || 0, to: count };
  if (known && known.to <= count && known.from < listed.from && known.to >= listed.from) {
    listed = { entries: known.entries.filter(([n]) => n < listed.from).concat(c.list), from: known.from, to: count };
  }
  while (listed.from > 0 && listed.entries.length < CHANGE_LIST) {
    const page = await api("chart-changes", { path: session.path, field: path, last: "1", to: listed.from });
    if (page.from >= listed.from) break;
    listed = { entries: page.list.filter(([n]) => n < listed.from).concat(listed.entries), from: page.from, to: count };
  }
  if (listed.entries.length > CHANGE_LIST) {
    listed.entries = listed.entries.slice(-CHANGE_LIST);
    listed.from = listed.entries[0][0];
  }
  return listed;
}

const percent = (part, whole) => whole ? `${(part / whole * 100).toFixed(part && part / whole < 0.001 ? 3 : 1)}%` : "0%";

/* The change summary of the chosen field: how often it changed; for a structure,
   how often each field inside it changed (click one to choose it). */
function renderChangeSummary() {
  const box = $("change-summary"), chart = state.chart;
  box.textContent = "";
  $("change-count").textContent = "";
  if (!chart) return;
  const changes = chart.result && chart.result.changes;
  if (!changes) { box.append(el("h2", {}, chart.path), el("p", { class: "muted" }, "Reading the session…")); return; }
  const single = changes.fields.every(field => field.relative === "");
  box.append(el("h2", {}, `${single ? "Field" : "Structure"} ${changes.path}`));
  const facts = [["Changed in", `${plural(changes.changes, "message")} of ${changes.compared.toLocaleString("en-US")} compared (${percent(changes.changes, changes.compared)})`]];
  if (changes.first >= 0) {
    facts.push(["First change", `#${changes.first + 1}  ${formatTime(state.session.ts[changes.first])}`],
               ["Last change", `#${changes.last + 1}  ${formatTime(state.session.ts[changes.last])}`]);
  }
  if (single && changes.fields.length) facts.push(["First / last value", `${changes.fields[0].first} / ${changes.fields[0].last}`]);
  if (!single) facts.push(["Fields inside", String(changes.fields.length)]);
  box.append(kvList(facts));
  if (!changes.fields.length) box.append(el("p", { class: "muted" }, "No decoded message has this field."));
  else if (changes.compared && changes.changes > 0.9 * changes.compared) {
    box.append(el("div", { class: "box warning" }, "Changes in almost every message (a counter or a measurement?): "
      + "with As anomalies (D) on, nearly every message is an anomaly."));
  } else if (!changes.changes) box.append(el("p", { class: "muted" }, "Never changes in this session."));
  if (!single) {
    const fields = [...changes.fields].sort((a, b) => b.changes - a.changes || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
    const top = Math.max(1, fields[0].changes);
    box.append(el("table", {}, el("tr", {}, el("th", {}, "Field (click to choose)"), el("th", { class: "num" }, "Changes"), el("th", {}, "")),
      fields.map(field => el("tr", { class: "row", title: `Choose ${field.path}`, onclick: () => chooseField(field.path) },
        el("td", { class: "path" }, field.relative), el("td", { class: "num" }, field.changes.toLocaleString("en-US")),
        el("td", {}, el("span", { class: "bar", style: `width:${Math.round(80 * field.changes / top)}px` }))))));
  } else if (changes.fields.length && changes.fields[0].transitions.length) {
    const field = changes.fields[0];
    box.append(el("table", {}, el("tr", {}, el("th", {}, "Most frequent changes"), el("th", { class: "num" }, "Times")),
      field.transitions.map(([text, count]) => el("tr", {}, el("td", { class: "path", title: text }, text), el("td", { class: "num" }, count.toLocaleString("en-US")))),
      field.otherTransitions ? el("tr", {}, el("td", { class: "muted" }, "other changes"), el("td", { class: "num" }, field.otherTransitions.toLocaleString("en-US"))) : null));
  }
  $("change-count").textContent = plural(changes.changes, "message")
    + (changes.listFrom ? `, the latest ${changes.list.length.toLocaleString("en-US")} listed` : "")
    + (changedNumbersNote(chart.numbers) ? `; ${changedNumbersNote(chart.numbers)}` : "");
}

/* The changes of the chosen field, one row per message (virtual, as the message list). */
function renderChangeList() {
  const box = $("change-list"), inner = $("change-inner");
  const list = state.chart && state.chart.result ? state.chart.result.changes.list : [];
  inner.style.height = `${list.length * ROW}px`;
  inner.textContent = "";
  const first = Math.max(0, Math.floor(box.scrollTop / ROW) - 5);
  const last = Math.min(list.length, Math.ceil((box.scrollTop + box.clientHeight) / ROW) + 5);
  const selected = state.rows && state.rows[state.selected];
  for (let i = first; i < last; i++) {
    const [n, ts, text] = list[i];
    inner.append(el("div", { class: `row${n === selected ? " selected" : ""}`, style: `top:${i * ROW}px`, title: text,
      onclick: () => selectMessage(n) }, el("span", { class: "t" }, formatClock(ts)), "  ",
      el("span", { class: "m" }, `#${String(n + 1).padEnd(7)}`), " ", shortChange(text)));
  }
}

/* A change as listed, without the chosen field's path in front of every row: only the
   element indexes of an array field ("[2] 5 → 6") or the field inside a structure. */
function shortChange(text) {
  const chart = state.chart;
  if (!chart) return text;
  // "inner.flags 0 → 1, inner.mode 3 → 4" for the field "inner" reads "flags 0 → 1, mode 3 → 4".
  const prefix = new RegExp("(^|, )" + chart.path.replace(/[.*[\]]/g, "\\$&") + "(?:\\.| )", "g");
  return text.replace(prefix, "$1");
}

/* Selects message n, or the nearest message shown when the list filter hides it. */
function selectMessage(n) {
  const row = state.rows.indexOf(n);
  if (row >= 0) select(row);
  else selectAt(state.session.ts[n]);
}

const CHART_ROW = 16;
function drawChart() {
  const canvas = $("chart-canvas"), chart = state.chart, result = chart && chart.result;
  // A structure: one lane per field inside, marking when it changed. A field: its
  // band or lanes, with a strip below marking when it changed.
  const changes = result && result.changes;
  const structure = Boolean(result && result.kind === "none" && changes.fields.some(field => field.relative !== ""));
  const lanes = structure ? changeLanes(changes) : result && result.kind === "states" ? chartLanes(result) : null;
  const strip = result && result.kind !== "none" && changes.compared ? 12 : 0;
  // "Chart only": a number chart takes the panel's height, lanes as many rows as they need.
  const only = $("changes").classList.contains("chart-only");
  const laneHeight = lanes ? Math.max(48, only ? lanes.length * CHART_ROW + 8 : Math.min(260, lanes.length * CHART_ROW + 8)) : 0;
  canvas.style.flex = lanes ? "none" : "";
  canvas.style.height = lanes ? `${laneHeight + strip}px` : only ? "" : `${150 + strip}px`;
  const width = canvas.clientWidth, height = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio; canvas.height = height * ratio;
  const g = canvas.getContext("2d");
  g.scale(ratio, ratio);
  g.clearRect(0, 0, width, height);
  if (!result || (result.kind === "none" && !structure)) return;
  const plotHeight = height - strip;
  const styles = getComputedStyle(document.documentElement);
  const color = name => styles.getPropertyValue(name).trim();
  g.font = "11px " + styles.getPropertyValue("--mono");
  const left = b => b / result.buckets * (width - 1);
  const slice = Math.max(1, (width - 1) / result.buckets);
  const label = (text, x, y, css) => {
    const w = g.measureText(text).width + 6;
    g.fillStyle = color("--bg"); g.globalAlpha = 0.85; g.fillRect(x, y - 10, w, 13); g.globalAlpha = 1;
    g.fillStyle = color(css); g.fillText(text, x + 3, y);
  };
  if (lanes) {
    if (!lanes.length) label("no field inside changed", 2, 18, "--muted");
    lanes.forEach((lane, i) => {
      const y = 4 + i * CHART_ROW;
      g.fillStyle = color("--panel"); g.fillRect(0, y, width, CHART_ROW - 2);
      g.fillStyle = color(lane.other ? "--muted" : structure ? "--delta" : lane.warned ? "--error" : "--chart");
      for (let b = 0; b < result.buckets; b++) if (lane.counts[b]) g.fillRect(Math.floor(left(b)), y, Math.ceil(slice), CHART_ROW - 2);
      if (structure) label(`${lane.key} ×${lane.total.toLocaleString("en-US")}`, 2, y + CHART_ROW - 5, "--fg");
      else label(`${lane.key}${lane.warned ? " !" : ""}`, 2, y + CHART_ROW - 5, lane.warned ? "--error" : "--fg");
    });
  } else {
    const rules = chartLimits(chart.rules);
    let low = result.low, high = result.high;
    for (const limit of [rules.min, rules.max]) if (limit != null) { low = Math.min(low, limit); high = Math.max(high, limit); }
    if (low === high) { low -= 1; high += 1; }
    const top = 8, bottom = plotHeight - 8;
    const y = value => bottom - (value - low) / (high - low) * (bottom - top);
    const outside = b => (rules.min != null && result.min[b] < rules.min) || (rules.max != null && result.max[b] > rules.max);
    for (let b = 0; b < result.buckets; b++) {
      if (!result.count[b]) continue;
      g.fillStyle = color(result.warned[b] || outside(b) ? "--error" : "--chart");
      g.globalAlpha = 0.35;
      const y1 = y(result.max[b]), y2 = y(result.min[b]);
      g.fillRect(Math.floor(left(b)), y1 - 1, Math.ceil(slice), Math.max(2, y2 - y1 + 2));
    }
    g.globalAlpha = 1;
    g.strokeStyle = color("--chart"); g.lineWidth = 1.5;
    g.beginPath();
    let drawing = false;
    for (let b = 0; b < result.buckets; b++) {
      if (!result.count[b]) { drawing = false; continue; }
      const x = left(b) + slice / 2, v = y(result.sum[b] / result.count[b]);
      if (drawing) g.lineTo(x, v); else g.moveTo(x, v);
      drawing = true;
    }
    g.stroke();
    g.setLineDash([5, 4]); g.strokeStyle = color("--warn"); g.lineWidth = 1;
    for (const [name, limit] of [["min", rules.min], ["max", rules.max]]) {
      if (limit == null) continue;
      g.beginPath(); g.moveTo(0, y(limit)); g.lineTo(width, y(limit)); g.stroke();
      const text = `rule ${name} ${formatNumber(limit)}`, below = y(limit) + 12, above = y(limit) - 3;
      label(text, width - g.measureText(text).width - 10, name === "max" ? (above > 12 ? above : below) : (below < plotHeight - 2 ? below : above), "--warn");
    }
    g.setLineDash([]);
    label(formatNumber(high), 2, top + 9, "--muted");
    label(formatNumber(low), 2, bottom, "--muted");
  }
  if (strip) {
    const y = height - strip + 2;
    g.fillStyle = color("--panel"); g.fillRect(0, y, width, strip - 3);
    g.fillStyle = color("--delta");
    for (let b = 0; b < result.buckets; b++) if (changes.counts[b]) g.fillRect(Math.floor(left(b)), y, Math.ceil(slice), strip - 3);
    label("changes", 2, height - 2, "--muted");
  }
  const value = state.rows && state.rows[state.selected];
  if (value != null) {  // the selected message, as on the timeline
    const ts = value < 0 ? state.session.drops[-value - 1].ts : state.session.ts[value];
    g.fillStyle = color("--fg"); g.globalAlpha = 0.6;
    g.fillRect(Math.floor((ts - result.start) / result.span * (width - 1)), 0, 1, height);
    g.globalAlpha = 1;
  }
}

/* The hover text of a time slice: the field's values and how many messages changed it,
   or for a structure, which fields inside it changed. */
function describeChartBucket(result, b) {
  const changes = result.changes;
  if (result.kind === "none") {
    const changed = changeLanes(changes).filter(lane => lane.counts[b]).map(lane => `${lane.key} ×${lane.counts[b]}`);
    return `${formatTime(result.start + b * result.span / result.buckets)}: ${changed.length ? "changed " + changed.join(", ") : "no change"}`;
  }
  return describeBucket(result, b) + (changes.counts[b] ? `; changed in ${plural(changes.counts[b], "message")}` : "");
}

function chartBucketAt(offsetX) {
  const result = state.chart && state.chart.result;
  if (!result) return null;
  const width = $("chart-canvas").clientWidth;
  return { result, b: Math.max(0, Math.min(result.buckets - 1, Math.floor(offsetX / (width - 1) * result.buckets))) };
}

$("chart-canvas").addEventListener("mousemove", event => {
  const at = chartBucketAt(event.offsetX);
  $("chart-hover").textContent = at ? describeChartBucket(at.result, at.b) : "";
});
// The canvas's height follows the panel (it shrinks when the panel is short): draw again then.
if (typeof ResizeObserver === "function") new ResizeObserver(() => { if (state.chart && state.chart.result) drawChart(); }).observe($("chart-canvas"));
$("chart-canvas").addEventListener("mouseleave", () => { $("chart-hover").textContent = ""; });
$("chart-canvas").addEventListener("click", event => {
  const at = chartBucketAt(event.offsetX);
  if (at) selectAt(at.result.start + event.offsetX / ($("chart-canvas").clientWidth - 1) * at.result.span);
});
$("chart-close").addEventListener("click", () => closeChart());

async function select(row, center = false) {
  if (!state.rows.length) { $("detail-title").textContent = "Message"; $("detail").textContent = "No messages."; return; }
  row = Math.max(0, Math.min(state.rows.length - 1, row));
  // Choosing another message than the newest of a running session pauses following it.
  if (live.timer && live.follow && !live.selecting && row !== state.rows.length - 1) setFollow(false);
  state.selected = row;
  const list = $("list");
  const outside = row * ROW < list.scrollTop || (row + 1) * ROW > list.scrollTop + list.clientHeight;
  if (center && outside) list.scrollTop = Math.max(0, row * ROW - (list.clientHeight - ROW) / 2);
  else if (row * ROW < list.scrollTop) list.scrollTop = row * ROW;
  else if ((row + 1) * ROW > list.scrollTop + list.clientHeight) list.scrollTop = (row + 1) * ROW - list.clientHeight;
  renderList();
  drawTimeline();
  updateStatus();
  if (state.chart) { drawChart(); renderChangeList(); }
  const value = state.rows[row];
  const selection = ++state.selection;
  try {
    await (value < 0 ? showDrop(state.session.drops[-value - 1]) : showMessage(value, selection));
  } catch (error) {
    if (selection === state.selection) $("detail").textContent = `Cannot read this message: ${error.message || error}`;
  }
}

function showDrop(drop) {
  const detail = $("detail");
  detail.textContent = "";
  const what = drop.kind === "datagrams_dropped" ? "datagram" : "record";
  const reason = drop.kind === "datagrams_dropped" ? "the processing queue was full" : "the recording queue was full";
  $("detail-title").textContent = `${drop.count} ${what}${drop.count === 1 ? "" : "s"} dropped`;
  detail.append(kvList([["From", formatTime(drop.ts)], ["Until", drop.last ? formatTime(parseIsoMicros(drop.last)) : ""]]),
    el("div", { class: "box error" }, `Not recorded: ${reason}.`));
}

async function showMessage(n, selection) {
  const session = state.session;
  const { entry, record, previous } = await session.message(n);
  const fields = record.fields || record.partial_fields || null;
  const changed = new Set();
  if (previous && fields) diff(previous, fields, "", changed);
  const warnings = new Map((record.warnings || []).map(w => [w.field, w.message]));
  if (selection !== state.selection) return;  // another message was selected meanwhile
  const detail = $("detail");
  detail.textContent = "";
  $("detail-title").textContent = `Message #${(n + 1).toLocaleString("en-US")} of ${session.count.toLocaleString("en-US")}`;
  detail.append(kvList([
    ["Time", formatTime(session.ts[n])],
    ["Source", `${record.source_ip}:${record.source_port}`],
    ["Size", `${record.payload_size} bytes`],
    ["Status", record.decode_status + (record.root_type ? ` (${record.root_type})` : "")],
    ["Stored in", `${pad(entry.file, 4)}.raw, frame at byte ${entry.offset}`]]));
  const moment = el("div", { id: "same-moment" });
  detail.append(moment);
  showSameMoment(moment, session, n, selection);
  for (const warning of record.warnings || []) detail.append(el("div", { class: "box warning" }, `${warning.field}: ${warning.message}`));
  if (record.error && record.decode_status === "unmatched") {
    const error = record.error;
    detail.append(el("div", { class: "box unmatched" }, "Unmatched: a message of another type. It failed an ID check of the schema" +
      (error.message ? ` (${error.message})` : "") + ", so it is not counted as an error."));
  } else if (record.error) {
    const error = record.error;
    detail.append(el("div", { class: "box error" }, `Decoding error ${error.kind}` +
      (error.offset != null ? ` at offset ${error.offset}` : "") + (error.field_path ? ` in ${error.field_path}` : "") + `: ${error.message}`));
  }
  if (fields) {
    // Open: the branches with a change, a warning or the decoding error; all when there is nothing to compare with.
    const open = previous ? branchesOf([...changed, ...warnings.keys(), record.error && record.error.field_path]) : null;
    const tree = el("div", { class: "tree" }, renderFields(fields, "", changed, warnings, open, pickedField(), previous));
    const openAll = isOpen => { for (const node of tree.querySelectorAll("details")) node.open = isOpen; };
    const find = el("input", { id: "find-field", placeholder: "find a field", spellcheck: "false", autocomplete: "off",
                               title: "Marks the fields whose path contains this text and opens their branches; Enter goes to the next" });
    const found = el("span", { class: "muted" });
    let hits = [], current = -1;
    find.addEventListener("input", () => {
      hits = findInTree(tree, find.value.trim().toLowerCase());
      current = -1;
      found.textContent = find.value.trim() ? `${hits.length} found` : "";
    });
    find.addEventListener("keydown", event => {
      if (event.key === "Escape") { find.blur(); return; }
      if (event.key !== "Enter" || !hits.length) return;
      event.preventDefault();
      if (hits[current]) hits[current].classList.remove("current");
      current = (current + (event.shiftKey ? hits.length - 1 : 1)) % hits.length;
      hits[current].classList.add("current");
      hits[current].scrollIntoView({ block: "center" });
      found.textContent = `${current + 1} of ${hits.length}`;
    });
    if (state.findText) { find.value = state.findText; queueMicrotask(() => find.dispatchEvent(new Event("input"))); }
    find.addEventListener("change", () => { state.findText = find.value; });
    detail.append(el("h2", {}, record.fields ? "Fields" : "Fields read before decoding stopped"),
      el("div", { class: "tree-bar" },
        el("span", { class: "legend" }, previous ? el("span", { class: "lc", title: "only the branches with a change, a warning or the error start open" }, "changed since the previous decoded message")
          : el("span", {}, "first decoded message"), el("span", { class: "lw" }, "warned"), state.chart ? el("span", { class: "lf" }, "chosen field") : null),
        find, found,
        el("button", { id: "expand-all", title: "Open every branch (E)", onclick: () => openAll(true) }, "Expand all"),
        el("button", { id: "collapse-all", title: "Close every branch (C)", onclick: () => openAll(false) }, "Collapse all"),
        el("button", { id: "hide-unchanging", "aria-pressed": String(layout.hideUnchanging),
          title: "Hide the fields that never change in this session (a field with a warning stays)",
          onclick: () => { layout.hideUnchanging = !layout.hideUnchanging; saveLayout(); select(state.selected); } }, "Hide unchanging")),
      tree, el("div", { class: "tree-note", id: "tree-note" }));
    showTreeCounts(tree, session, selection);
  }
  detail.append(payloadSection(record));
  tellParent("selection", { number: n, fields: fields ? flattenFields(fields, "", changed, warnings) : [],
                            warnings: (record.warnings || []).map(w => ({ field: w.field, message: w.message })),
                            error: record.error ? `${record.error.kind}: ${record.error.message}` : null });
}

/* --------------------------------------------------------------- what changes */

/* How often each field changed in the session, for the tree: a structure counts as often
   as the field in it that changed most. Asked once per session. */
function countChanges(session) {
  if (!session.changeCounts) {
    session.changeCounts = api("changes", { path: session.path, group: "0" }).then(summary => {
      const counts = new Map();
      for (const field of summary.fields) {
        counts.set(field.path, Math.max(counts.get(field.path) || 0, field.changes));
        let prefix = "";
        for (const part of field.path.match(/[^.[\]]+|\[\d+\]/g) || []) {
          prefix = part.startsWith("[") ? prefix + part : (prefix ? `${prefix}.${part}` : part);
          if (prefix !== field.path) counts.set(prefix, Math.max(counts.get(prefix) || 0, field.changes));
        }
      }
      return counts;
    }).catch(() => null);
  }
  return session.changeCounts;
}

async function showTreeCounts(tree, session, selection) {
  const counts = await countChanges(session);
  if (!counts || selection !== state.selection || !tree.isConnected) return;
  let hidden = 0;
  for (const line of tree.querySelectorAll("[data-path]")) {
    const count = counts.get(line.dataset.path);
    if (count === undefined) continue;
    const badge = el("span", { class: `count${count ? "" : " none"}`, title: count ? `changed in ${count.toLocaleString("en-US")} messages of this session` : "never changes in this session",
      style: count ? `background: rgba(29, 155, 240, ${(0.16 + 0.5 * Math.min(1, Math.log10(count + 1) / 4)).toFixed(2)})` : "" },
      count ? `×${count.toLocaleString("en-US")}` : "—");
    line.append(badge);
    const inSummary = line.parentElement.tagName === "SUMMARY";
    const holder = inSummary ? line.closest("details") : line;
    const keep = holder.classList.contains("warned") || holder.querySelector(".warned, .picked") || line.classList.contains("picked");
    if (layout.hideUnchanging && count === 0 && !keep && !holder.hidden) {
      holder.hidden = true;
      hidden += inSummary ? holder.querySelectorAll("div[data-path]").length : 1;
    }
  }
  const note = $("tree-note");
  if (note) note.textContent = hidden ? `${hidden.toLocaleString("en-US")} ${hidden === 1 ? "field that never changes in this session is" : "fields that never change in this session are"} hidden.` : "";
}

/* The fields by how often they changed (W), over the session or a range chosen with a
   Shift-drag on the timeline; a click charts one. */
// tab: the field panel's tab, "changes" (What changes) or "field"; key: what the list counted;
// press / dragged: a pointer down on the timeline, and whether it became a range drag.
const WC = { sort: "most", range: null, asked: 0, summary: null, key: "", tab: "field", press: null, dragged: false };
const wcKey = () => `${state.session ? state.session.path : ""}|${$("wc-group").checked}|${WC.range}`;
const whatChangesShown = () => !$("changes").hidden && WC.tab === "changes";

/* Shows one tab of the field panel: What changes, or the chosen field (its chart and changes). */
function setPanelTab(tab) {
  WC.tab = tab;
  const changes = tab === "changes";
  $("wc").hidden = !changes;
  $("changes").classList.toggle("wc-mode", changes);
  for (const id of ["element-pick", "chart"]) $(id).hidden = changes;
  for (const id of ["change-summary", "split-summary", "change-head", "change-list"]) $(id).hidden = changes || layout.changesHidden;
  $("changes").classList.toggle("chart-only", !changes && layout.changesHidden);
  $("tab-wc").setAttribute("aria-selected", String(changes));
  $("tab-field").setAttribute("aria-selected", String(!changes));
  $("tab-field").disabled = !state.chart;
  drawRange();
}

/* W, the tabs and the What changes button: show the What changes tab (counting only when the
   session, the grouping or the range changed, so that the list keeps its place), or leave it:
   back to the chosen field, or close the panel when there is none. */
function showWhatChanges(shown) {
  if (!shown) {
    if (!state.chart) { closeChart(); return; }
    setPanelTab("field");
    applyLayout();
    drawChart();
    renderChangeList();
    return;
  }
  $("changes").hidden = $("split-changes").hidden = false;
  $("open-field").hidden = true;
  setPanelTab("changes");
  applyLayout();
  if (!WC.summary || WC.key !== wcKey()) loadWhatChanges();
}

async function loadWhatChanges() {
  const session = state.session;
  if (!whatChangesShown() || !session) return;
  WC.key = wcKey();
  const asked = ++WC.asked, query = { path: session.path, group: $("wc-group").checked ? "1" : "0" };
  if (WC.range) { query.from = WC.range[0]; query.to = WC.range[1]; }
  $("wc-note").textContent = "Counting…";
  try {
    const summary = await api("changes", query);
    if (asked !== WC.asked || session !== state.session) return;
    WC.summary = summary;
  } catch (error) {
    if (asked === WC.asked) $("wc-note").textContent = `Cannot count the changes: ${error.message || error}`;
    return;
  }
  drawWhatChanges();
}

function drawWhatChanges() {
  const session = state.session, summary = WC.summary;
  if (!session || !summary) return;
  $("wc-most").setAttribute("aria-pressed", String(WC.sort === "most"));
  $("wc-least").setAttribute("aria-pressed", String(WC.sort === "least"));
  const words = $("wc-find").value.trim().toLowerCase(), showUnchanging = $("wc-unchanging").checked;
  const order = new Map(summary.fields.map((field, k) => [field.path, k]));
  let fields = summary.fields.filter(field => !words || field.path.toLowerCase().includes(words));
  const unchanging = fields.filter(field => !field.changes).length;
  if (!showUnchanging) fields = fields.filter(field => field.changes);
  fields.sort((a, b) => WC.sort === "most" ? b.changes - a.changes || order.get(a.path) - order.get(b.path)
    : (!a.changes) - (!b.changes) || a.changes - b.changes || order.get(a.path) - order.get(b.path));
  const color = getComputedStyle(document.body).getPropertyValue("--chart").trim();
  const share = n => summary.decoded ? `${(n / summary.decoded * 100).toFixed(n && n / summary.decoded < 0.01 ? 2 : 1)} %` : "";
  const table = el("table", {}, el("tr", {}, ["Field", "Changes", "% of messages", "First", "Last", "Over time"]
      .map(t => el("th", t === "First" || t === "Last" ? { class: "when" } : {}, t))),
    fields.map(field => {
      const spark = el("canvas", { width: 96, height: 16 }), g = spark.getContext("2d"), max = Math.max(1, ...field.bins);
      g.fillStyle = color;
      field.bins.forEach((b, i) => { if (b) { const h = Math.max(1.5, b / max * 16); g.fillRect(i * 4, 16 - h, 3, h); } });
      const first = field.first !== null ? formatClock(session.ts[field.first]) : "—", last = field.last !== null ? formatClock(session.ts[field.last]) : "—";
      return el("tr", { class: `row${field.changes ? "" : " zero"}`, title: `Chart ${field.path}${field.changes ? ` (changes ${first} – ${last})` : ""}`, onclick: () => { showWhatChanges(false); chooseField(field.path); } },
        el("td", { class: "path", title: field.path }, field.path + (field.members > 1 ? `  (${field.members})` : "")),
        el("td", { class: "num" }, field.changes.toLocaleString("en-US")),
        el("td", { class: "num" }, share(field.changes)),
        el("td", { class: "when" }, first),
        el("td", { class: "when" }, last),
        el("td", {}, spark));
    }));
  $("wc-table").textContent = "";
  $("wc-table").append(table);
  $("wc-note").textContent = !showUnchanging && unchanging
    ? `${unchanging.toLocaleString("en-US")} ${unchanging === 1 ? "field never changes" : "fields never change"}${WC.range ? " in this range" : ""} (hidden; tick "Unchanging" to list ${unchanging === 1 ? "it" : "them"}).` : "";
  $("wc-range").textContent = WC.range
    ? `Range ${formatClock(session.ts[WC.range[0]])} – ${formatClock(session.ts[WC.range[1] - 1])}, ${(WC.range[1] - WC.range[0]).toLocaleString("en-US")} messages`
    : "Whole session";
  $("wc-whole").hidden = !WC.range;
}

/* The range of What changes on the timeline. */
let rangeDrag = null;
function drawRange() {
  const box = $("range"), t = state.timeline, session = state.session;
  const range = rangeDrag ? [Math.min(...rangeDrag), Math.max(...rangeDrag)]
    : WC.range && whatChangesShown() && session ? [session.ts[WC.range[0]], session.ts[WC.range[1] - 1]] : null;
  if (!range || !t) { box.hidden = true; return; }
  const canvas = $("timeline"), x = ts => (ts - t.start) / t.span * (t.width - 1);
  Object.assign(box.style, { left: `${canvas.offsetLeft + x(range[0])}px`, width: `${Math.max(2, x(range[1]) - x(range[0]))}px`,
    top: `${canvas.offsetTop}px`, height: `${canvas.offsetHeight}px` });
  box.hidden = false;
}

/* The other runs recording at this message's time (`sirr run a b c`): their nearest message. */
async function showSameMoment(box, session, n, selection) {
  let found;
  try { found = await api("moment", { path: session.path, ts: session.ts[n] }); } catch { return; }
  if (selection !== state.selection || !found.length) return;
  box.append(el("div", { class: "moment" }, el("span", { class: "moment-title" }, "Same moment in"),
    found.map(m => el("button", {
      class: "moment-link", title: `Open the session ${split(m.path).pop()} of ${m.config} at message #${m.n + 1}`,
      onclick: () => openAt(m.path, m.n),
    }, el("b", {}, m.config), ` #${(m.n + 1).toLocaleString("en-US")} ${formatClock(m.timestamp_us)} `,
      el("span", { class: "muted" }, formatDelta(m.delta_us))))));
}

async function openAt(path, n) {
  state.pendingSelect = n;
  try { await navigate(path); } catch (error) { fail(error); }
}

/* Marks the lines whose path contains ``text`` and opens the branches above them; returns them. */
function findInTree(tree, text) {
  const hits = [];
  for (const line of tree.querySelectorAll("[data-path]")) {
    const hit = Boolean(text) && line.dataset.path.toLowerCase().includes(text);
    line.classList.toggle("found", hit);
    if (!hit) continue;
    hits.push(line);
    for (let node = line.parentElement; node && node !== tree; node = node.parentElement) {
      if (node.tagName === "DETAILS") node.open = true;
    }
  }
  return hits;
}

/* Copies text; where the browser refuses, shows it selected in a small box to copy by hand. */
async function copyText(text, button, label) {
  const done = message => { if (button) { button.textContent = message; setTimeout(() => { button.textContent = label; }, 1500); } };
  try {
    await navigator.clipboard.writeText(text);
    done("Copied");
  } catch (error) {
    const box = el("textarea", { readonly: "", style: "position:fixed;left:0;top:0;opacity:0" }, text);
    document.body.append(box);
    box.select();
    const copied = document.execCommand && document.execCommand("copy");
    box.remove();
    done(copied ? "Copied" : "Copy refused: select it by hand");
  }
}

/* Every branch on the way to the given paths: "a[1].b" gives "a", "a[1]" and "a[1].b". */
function branchesOf(paths) {
  const branches = new Set();
  for (const path of paths) {
    if (!path) continue;
    for (let i = 1; i <= path.length; i++) if (i === path.length || path[i] === "." || path[i] === "[") branches.add(path.slice(0, i));
  }
  return branches;
}

/* Whether a path of the tree lies in the chosen field ("samples[*]" takes in "samples[2].value"). */
function pickedField() {
  if (!state.chart) return () => false;
  const pattern = state.chart.path.replace(/[.[\]]/g, "\\$&").replace(/\\\[\*\\\]/g, "\\[\\d+\\]");
  const expression = new RegExp(`^${pattern}($|[.[])`);
  return path => expression.test(path);
}

/* The payload, closed until needed. The copy buttons copy the bytes selected in the dump,
   or all of them, as Wireshark's "Copy as" does. */
function payloadSection(record) {
  const payloadHex = record.payload_hex || "";
  const bytes = payloadHex.split(" ").filter(Boolean).map(b => parseInt(b, 16));
  const dump = hexDump(payloadHex, record.error ? record.error.offset : null);
  const selected = () => {
    const selection = getSelection();
    if (!selection.rangeCount || selection.isCollapsed || !dump.contains(selection.anchorNode)) return null;
    const indexes = [...dump.querySelectorAll("[data-i]")].filter(span => selection.containsNode(span, true))
      .map(span => Number(span.dataset.i));
    return indexes.length ? [Math.min(...indexes), Math.max(...indexes) + 1] : null;
  };
  const buttons = COPY_FORMATS.map(([format, label]) => {
    const button = el("button", { title: `Copy the selected bytes, or all of them, as ${label.toLowerCase()}` }, label);
    button.addEventListener("mousedown", event => event.preventDefault());  // keep the selection
    button.addEventListener("click", () => {
      const [start, end] = selected() || [0, bytes.length];
      copyText(copyBytesAs(bytes.slice(start, end), start, format), button, label);
    });
    return button;
  });
  const stopped = record.error && record.error.offset != null ? `, decoding stopped at offset ${record.error.offset} (marked)` : "";
  return el("details", { class: "payload" },
    el("summary", {}, "Payload ", el("span", { class: "muted" }, `${plural(bytes.length, "byte")}${stopped}`)),
    el("div", { class: "payload-bar" }, el("span", { class: "muted" }, "Copy as"), buttons,
      el("span", { class: "muted" }, "(select bytes in the dump to copy only those)")), dump);
}

function isEnum(value) {
  return value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 2
    && typeof value.name === "string" && Number.isInteger(value.value);
}
function childPath(path, key) { return typeof key === "number" ? `${path}[${key}]` : (path ? `${path}.${key}` : key); }

/* The leaves of a decoded message as rows for another UI (the VS Code side bar): path,
   value as text, changed since the previous decoded message, warned. */
function flattenFields(object, path, changed, warnings, out = []) {
  const entries = Array.isArray(object) ? object.map((v, i) => [i, v]) : Object.entries(object || {}).filter(([k]) => k !== "_raw");
  for (const [key, value] of entries) {
    const here = childPath(path, key);
    if (value && typeof value === "object" && !isEnum(value)) flattenFields(value, here, changed, warnings, out);
    else out.push({ path: here, value: isEnum(value) ? `${value.name} (${value.value})` : typeof value === "string" ? value : JSON.stringify(value),
                    changed: changed.has(here), warned: warnings.get(here) || null });
  }
  return out;
}

function diff(previous, current, path, out) {
  if (isEnum(current) || isEnum(previous) || current === null || typeof current !== "object") {
    if (JSON.stringify(previous) !== JSON.stringify(current)) out.add(path);
    return;
  }
  if (Array.isArray(current)) {
    if (!Array.isArray(previous) || previous.length !== current.length) out.add(path);
    current.forEach((value, i) => diff(Array.isArray(previous) ? previous[i] : undefined, value, childPath(path, i), out));
    return;
  }
  const old = previous && typeof previous === "object" && !Array.isArray(previous) ? previous : {};
  if (old._raw !== current._raw) out.add(path);
  for (const [key, value] of Object.entries(current)) if (key !== "_raw") diff(old[key], value, childPath(path, key), out);
}

/* The value at a path such as "a.b[2].c" in decoded fields; undefined where there is none. */
function valueAt(fields, path) {
  let value = fields;
  for (const part of String(path).match(/[^.[\]]+/g) || []) {
    if (value === null || typeof value !== "object") return undefined;
    value = Array.isArray(value) ? value[Number(part)] : value[part];
  }
  return value;
}

/* The chart path for a field of the tree: array elements as [*], a summary over all of them. */
function chartPathFor(path) { return path.replace(/\[\d+\]/g, "[*]"); }

function renderFields(object, path, changed, warnings, open, picked, previous) {
  const nodes = [];
  const entries = Array.isArray(object) ? object.map((v, i) => [i, v]) : Object.entries(object).filter(([k]) => k !== "_raw");
  for (const [key, value] of entries) {
    const here = childPath(path, key);
    const label = typeof key === "number" ? `[${key}]` : key;
    const warning = warnings.get(here);
    const css = `line${changed.has(here) ? " changed" : ""}${warning ? " warned" : ""}${picked(here) ? " picked" : ""}`;
    if (value && typeof value === "object" && !isEnum(value)) {
      const summary = Array.isArray(value) ? `${value.length} item${value.length === 1 ? "" : "s"}` : (value._raw ? `raw 0x${value._raw}` : "");
      const isOpen = open ? open.has(here) : !(Array.isArray(value) && value.length > 16);
      nodes.push(el("details", isOpen ? { open: "" } : {},
        el("summary", {}, el("span", { class: css, "data-path": here }, el("span", { class: "name" }, label), el("span", { class: "muted" }, summary),
          warning ? el("span", { class: "warn" }, `! ${warning}`) : null)),
        el("div", { class: "node" }, renderFields(value, here, changed, warnings, open, picked, previous))));
    } else {
      const text = isEnum(value) ? `${value.name} (${value.value})` : typeof value === "string" ? value : JSON.stringify(value);
      const copyValue = el("a", { class: "copy-link", title: "Copy the value" }, "copy value");
      copyValue.addEventListener("click", () => copyText(text, copyValue, "copy value"));
      const copyPath = el("a", { class: "copy-link", title: "Copy the field's path" }, "copy path");
      copyPath.addEventListener("click", () => copyText(here, copyPath, "copy path"));
      const before = changed.has(here) && previous ? valueAt(previous, here) : undefined;
      nodes.push(el("div", { class: css, "data-path": here }, el("span", { class: "name" }, label), el("span", {}, text),
        before !== undefined ? el("span", { class: "was" }, `was ${isEnum(before) ? `${before.name} (${before.value})` : typeof before === "string" ? before : JSON.stringify(before)}`) : null,
        warning ? el("span", { class: "warn" }, warning) : null,
        el("a", { class: "chart-link", title: "Chart this field over the session", onclick: () => chooseField(chartPathFor(here)) }, "chart"),
        copyValue, copyPath));
    }
  }
  return nodes;
}

function hexDump(payloadHex, errorOffset) {
  const bytes = payloadHex.split(" ").filter(Boolean).map(b => parseInt(b, 16));
  const pre = el("pre", { class: "hex" });
  if (!bytes.length) { pre.append("(empty)"); return pre; }
  for (let row = 0; row < bytes.length; row += 16) {
    pre.append(row.toString(16).padStart(6, "0") + "  ");
    const chunk = bytes.slice(row, row + 16);
    chunk.forEach((byte, i) => {
      const text = byte.toString(16).padStart(2, "0");
      pre.append(row + i === errorOffset ? el("mark", { title: "decoding stopped here", "data-i": row + i }, text)
        : el("span", { class: "b", "data-i": row + i }, text), i === 7 ? "  " : " ");
    });
    pre.append("   ".repeat(16 - chunk.length) + (chunk.length <= 8 ? " " : "") + " ");
    pre.append(chunk.map(b => (b >= 32 && b < 127 ? String.fromCharCode(b) : ".")).join("") + "\n");
  }
  if (errorOffset != null && errorOffset >= bytes.length) pre.append(`decoding stopped at offset ${errorOffset}, after the last byte\n`);
  return pre;
}

const COPY_FORMATS = [["stream", "Hex stream"], ["hexascii", "Hex + ASCII"], ["hex", "Hex dump"],
                      ["c", "C array"], ["escaped", "Escaped string"]];

/* Bytes as text to paste elsewhere; ``start`` is their offset in the payload (for the dumps). */
function copyBytesAs(bytes, start, format) {
  const hex = b => b.toString(16).padStart(2, "0");
  if (format === "stream") return bytes.map(hex).join("");
  if (format === "escaped") return bytes.map(b => `\\x${hex(b)}`).join("");
  if (format === "c") {
    const lines = [];
    for (let i = 0; i < bytes.length; i += 12) lines.push("  " + bytes.slice(i, i + 12).map(b => `0x${hex(b)}`).join(", "));
    return `unsigned char bytes[${bytes.length}] = {\n${lines.join(",\n")}\n};`;
  }
  const lines = [];
  for (let i = 0; i < bytes.length; i += 16) {
    const chunk = bytes.slice(i, i + 16);
    let line = (start + i).toString(16).padStart(6, "0") + "  " + chunk.map(hex).join(" ");
    if (format === "hexascii") {
      line = line.padEnd(8 + 16 * 3) + " " + chunk.map(b => (b >= 32 && b < 127 ? String.fromCharCode(b) : ".")).join("");
    }
    lines.push(line);
  }
  return lines.join("\n");
}

/* Whether a key goes to a text box: only there are the viewer's keys off. */
function isTyping(target) {
  if (!target) return false;
  if (target.isContentEditable || target.tagName === "TEXTAREA") return true;
  if (target.tagName !== "INPUT") return false;
  return !["button", "checkbox", "radio", "range", "color", "file", "submit", "reset"].includes((target.type || "text").toLowerCase());
}

