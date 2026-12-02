// @ts-check
/* The looks of a live view: the session tab and Together load this script
   before their own. A look is one request, /api/live (src/sirr/report/looks.py): the new
   part of the index and, in the same answer, what the look needs (the session, the rows of
   the new messages, the latest message, the rule hits).

   The rules of a look (liveLooker):
   - one look at a time for each tab; a look wanted meanwhile starts when it ends;
   - none while the tab is hidden (VS Code tells the page: "visible"); when it is shown
     again, one at once: it gets everything it missed (in parts when it is large);
   - an answer is used only when it belongs to the latest look and to what the tab has now
     (the same path, the same count and the same first data file): liveFresh.
   A look that gets no answer within LOOK_TIMEOUT_MS is given up; its answer is not used.

   The names here are global in the page: they must not be used by session.js or together.js.
   At its end, the keys guide (?), which both pages show.
   Pure; tested in JavaScriptCore (tests/test_vscode_extension.py). */
"use strict";

const LOOK_TIMEOUT_MS = 10000;

/** The looks of /api/live's answer: [{look, index}], `index` its index bytes in an ArrayBuffer
    of their own (aligned for the typed arrays). `parse` reads the JSON line (exact integers),
    `decode` turns its bytes into text (TextDecoder in a page). */
function liveParts(buffer, parse, decode) {
  const bytes = new Uint8Array(buffer);
  const end = bytes.indexOf(10);
  if (end < 0) throw new Error("not an answer of /api/live");
  const head = parse(decode(bytes.subarray(0, end)));
  let offset = end + 1;
  return (head.looks || []).map(look => {
    const size = look.index || 0, index = buffer.slice(offset, offset + size);
    offset += size;
    return { look, index };
  });
}

/** The state of the looks of one tab. */
function liveLooker() { return { no: 0, busy: false, since: 0, visible: true, again: false, missed: false }; }

/** Whether a look may start now (`now`: ms); then it has a new number, `L.no`. When it may
    not, it is remembered: it starts when the look in progress ends, or when the tab is shown. */
function liveMay(L, now) {
  if (!L.visible) { L.missed = true; return false; }
  if (L.busy && now - L.since < LOOK_TIMEOUT_MS) { L.again = true; return false; }
  L.no++; L.busy = true; L.since = now; L.again = false; L.missed = false;
  return true;
}

/** Look `no` ended (with an answer or an error). Whether the next one starts at once (one was
    wanted meanwhile); false for a look given up (a later one has started). */
function liveDone(L, no) {
  if (no !== L.no) return false;
  L.busy = false;
  const again = L.again && L.visible;
  if (L.again && !L.visible) L.missed = true;
  L.again = false;
  return again;
}

/** The tab is shown or hidden. Whether a look starts at once: shown again, and none is in
    progress (one in progress: the next starts when it ends). */
function liveShown(L, visible) {
  const back = visible && !L.visible;
  L.visible = visible;
  if (!back) return false;
  if (L.busy) { L.again = true; return false; }
  L.missed = false;
  return true;
}

/** Whether the answer of look `sent` ({no, path, from, first}) may be used now: it is the
    latest look's, and the tab still has what it had when it asked. */
function liveFresh(L, sent, path, count, first) {
  return sent.no === L.no && sent.path === path && sent.from === count && sent.first === first;
}

/* The times of the looks, for the SIRR output channel (setting sirr.logLookTimes).
   While it is off nothing is measured: the page only tests `T.on`. While it is on, each look
   records the time of its request (through the extension host), the time the page used for it
   (taking the answer and drawing it, with its parts) and, while the tab follows live, how old
   the newest row on the screen is; long frames come from a PerformanceObserver. About every
   LOOK_TIMES_MS the page sends one line (timesLine) and starts again. */
const LOOK_TIMES_MS = 5000, LONG_FRAME_MS = 50;
function lookTimes() { return { on: false, since: 0, looks: [], last: null, cur: null, frames: [], depth: 0 }; }
/** `run()`, its time counted as `part` of the look (see timesAdd); only `run()` while off. */
function timed(T, part, run) {
  if (!T.on) return run();
  const start = performance.now();
  T.depth++;
  try { return run(); } finally { T.depth--; timesAdd(T, part, performance.now() - start, T.depth === 0); }
}
/** A look starts. */
function timesBegin(T) { if (T.on) T.cur = { page: 0 }; }
/** `ms` for `part` of the look in progress; when none is (a frame drawn after its look), of the
    last look. `outer`: the time of the page, not a part inside a time already counted. */
function timesAdd(T, part, ms, outer = false) {
  const look = T.cur || T.last; if (!T.on || !look) return;
  look[part] = (look[part] || 0) + ms;
  if (outer) look.page += ms;
}
/** `value` as `part` of the look (the latest value counts): the age of the newest row. */
function timesSet(T, part, value) { const look = T.cur || T.last; if (T.on && look) look[part] = value; }
/** The look in progress ended (with an answer that was used). */
function timesEnd(T) { if (T.on && T.cur) { T.looks.push(T.cur); T.last = T.cur; T.cur = null; } }
/** A long frame or task of `ms`. */
function timesFrame(T, ms) { if (T.on) T.frames.push(ms); }
const median = list => { if (!list.length) return 0; const s = [...list].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const msText = ms => ms < 10 ? ms.toFixed(1) : String(Math.round(ms));
/** The line of the looks since the last one (null when there was none), then a new start at `now` (ms). */
function timesLine(name, T, now, parts = []) {
  const looks = T.looks, frames = T.frames, seconds = Math.max(0.001, (now - T.since) / 1000);
  T.looks = []; T.frames = []; T.since = now; T.last = null;
  if (!looks.length) return null;
  const of = part => looks.map(l => l[part] || 0), worst = list => Math.max(0, ...list);
  const ages = looks.filter(l => l.age !== undefined).map(l => l.age);
  const out = [`look times ${name}: ${(looks.length / seconds).toFixed(1)} looks/s`,
    `request ${msText(median(of("request")))} ms (worst ${msText(worst(of("request")))})`,
    `page ${msText(median(of("page")))} ms (worst ${msText(worst(of("page")))})`];
  const shown = parts.filter(p => looks.some(l => l[p] !== undefined));
  if (shown.length) out.push(shown.map(p => `${p} ${msText(median(of(p)))}`).join(", "));
  if (ages.length) out.push(`newest row ${Math.round(median(ages))} ms old (worst ${Math.round(worst(ages))})`);
  out.push(frames.length ? `${frames.length} long frame${frames.length === 1 ? "" : "s"} (longest ${Math.round(worst(frames))} ms)` : "no long frame");
  return out.join(" · ");
}
/** Watches the long frames of the page (long animation frames, else long tasks) while `T.on`. */
function timesObserve(T) {
  if (typeof PerformanceObserver !== "function") return null;
  const types = PerformanceObserver.supportedEntryTypes || [];
  const type = types.includes("long-animation-frame") ? "long-animation-frame" : types.includes("longtask") ? "longtask" : null;
  if (!type) return null;
  const observer = new PerformanceObserver(list => { for (const e of list.getEntries()) if (e.duration >= LONG_FRAME_MS) timesFrame(T, e.duration); });
  observer.observe({ type, buffered: false });
  return observer;
}

/* Drawing a live view. The work of a look follows what is new, not the messages
   the tab has: the timeline counts on in time bins (timelineOn), the list can be of any length
   (listGeometry), and the rows that did not change stay on the page (rowsInto). */
const TL_BINS = 2048, TL_FIRST_US = 1024, LIST_MAX_PX = 8000000;

/** The time bins of a timeline: from the first time, of a width that is a power of two times
    TL_FIRST_US; when the messages outgrow TL_BINS bins, two neighbours become one. `kinds[s *
    TL_BINS + b]`: the messages of status s (1 warning, 2 error, 3 unmatched) in bin b, of all
    messages or of a rule's messages; `marks[b]`: the marked messages (As anomalies). */
function timelineBins() {
  return { epoch: null, count: 0, start: 0, width: TL_FIRST_US, kinds: new Uint32Array(4 * TL_BINS), upto: 0, rule: null, first: -1,
           marks: new Uint32Array(TL_BINS), mupto: 0, mark: null, mfirst: -1 };
}
/** Counts the bins `B` on to `count` messages (times `ts`, statuses `status`); only what is new
    since the last call. All again when `epoch` changed (the columns started again from 0: a
    reset) or there are fewer messages. `rule` ({id, list}: message numbers in order) counts only
    those messages; `marks` ({id, list}) the marks. A list counts on while it only grows at its
    end (same id, same first number); else it is counted again. Times are in receive order: a time
    before the first falls in the first bin. Pure but for B; timelineOf is the same from scratch. */
function timelineOn(B, ts, status, count, epoch, rule = null, marks = null) {
  if (B.epoch !== epoch || count < B.count || !count || (B.count && ts[0] !== B.start)) {
    B.epoch = epoch; B.count = 0; B.kinds.fill(0); B.marks.fill(0); B.upto = B.mupto = 0; B.rule = B.mark = null; B.first = B.mfirst = -1;
    B.width = TL_FIRST_US; B.start = count ? ts[0] : 0;
  }
  if (!count) return B;
  const ruleId = rule ? rule.id : null, markId = marks ? marks.id : null;
  if (ruleId !== B.rule || (rule && (rule.list.length < B.upto || (B.upto && rule.list[0] !== B.first)))) {
    B.kinds.fill(0); B.upto = 0; B.rule = ruleId; B.first = -1;
  }
  if (markId !== B.mark || (marks && (marks.list.length < B.mupto || (B.mupto && marks.list[0] !== B.mfirst)))) {
    B.marks.fill(0); B.mupto = 0; B.mark = markId; B.mfirst = -1;
  }
  while (ts[count - 1] - B.start >= B.width * TL_BINS) {  // two neighbours become one
    for (let lane = 0; lane < 4; lane++) halve(B.kinds.subarray(lane * TL_BINS, (lane + 1) * TL_BINS));
    halve(B.marks);
    B.width *= 2;
  }
  const bin = t => { const b = Math.floor((t - B.start) / B.width); return b < 0 ? 0 : b >= TL_BINS ? TL_BINS - 1 : b; };
  const add = n => { const s = status[n]; if (s > 0 && s < 4) B.kinds[s * TL_BINS + bin(ts[n])]++; };
  if (!rule) { for (let n = B.upto; n < count; n++) add(n); B.upto = count; }
  else {
    const list = rule.list; let i = B.upto;
    while (i < list.length && list[i] < count) add(list[i++]);
    B.upto = i; if (list.length) B.first = list[0];
  }
  if (marks) {
    const list = marks.list; let i = B.mupto;
    while (i < list.length && list[i] < count) B.marks[bin(ts[list[i++]])]++;
    B.mupto = i; if (list.length) B.mfirst = list[0];
  }
  B.count = count;
  return B;
}
function halve(lane) {
  const half = lane.length >> 1;
  for (let b = 0; b < half; b++) lane[b] = lane[2 * b] + lane[2 * b + 1];
  lane.fill(0, half);
}
/** The bins of the same messages counted from scratch (what timelineOn must equal). */
function timelineOf(ts, status, count, rule = null, marks = null) { return timelineOn(timelineBins(), ts, status, count, 0, rule, marks); }

/** A list of `rows` rows of `rowH` px in a box `height` px high. A browser cannot make an
    element much higher than 16 million px (Chromium: 2^24, 838,860 rows of 20 px), so a longer
    list is scaled: its spacer is LIST_MAX_PX high and a scroll position stands for the place in
    the same proportion. `at(scrollTop)`: the list's own px at the top of the box; `scroll(y)`:
    the scroll position that shows px `y` at the top. Row i is drawn at scrollTop + i * rowH - at(scrollTop). */
function listGeometry(rows, rowH, height, max = LIST_MAX_PX) {
  const total = rows * rowH, scaled = total > max, spacer = scaled ? max : total;
  const room = Math.max(1, spacer - height), all = Math.max(1, total - height);
  return { total, spacer, scaled,
           at: top => scaled ? Math.min(room, Math.max(0, top)) / room * all : top,
           scroll: y => scaled ? Math.max(0, Math.min(all, y)) / all * room : Math.max(0, y) };
}

/** Puts `rows` ([key, top, html], in order) into `box`: a row whose html did not change stays
    (only its top is set when it moved); the others are made from their html; rows not listed
    go. `drawn`: the rows on the page by key. */
let rowTemplate = null;
function rowsInto(box, drawn, rows) {
  const keep = new Set(rows.map(r => r[0]));
  for (const [key, row] of drawn) if (!keep.has(key)) { row.el.remove(); drawn.delete(key); }
  let before = null;
  for (const [key, top, html] of rows) {
    let row = drawn.get(key);
    if (!row || row.html !== html) {
      rowTemplate = rowTemplate || document.createElement("template");
      rowTemplate.innerHTML = html;
      const el = /** @type {HTMLElement} */ (rowTemplate.content.firstElementChild);
      if (row) row.el.replaceWith(el);
      row = { el, html, top: null }; drawn.set(key, row);
    }
    if (row.top !== top) { row.el.style.top = `${top}px`; row.top = top; }
    const at = before ? before.nextSibling : box.firstChild;
    if (at !== row.el) box.insertBefore(row.el, at);  // in order (only moves a row out of place)
    before = row.el;
  }
}

/* The keys guide (?): the one table of the keys of the session tab and Together, for the guide
   over the page (? opens and closes it, Esc closes it) and the Command Palette's "SIRR: Show the
   keys". tests/test_vscode_extension.py compares it with docs/KEYS.md. One row for each key,
   written as docs/KEYS.md writes it, in a group of what the user wants to do; `session`,
   `together`: true when the tab has the key, or what the key does there when that is not `what`. */
const KEY_GROUPS = ["Move in the list", "Find anomalies", "Look at a field", "The session", "Other views"];
const TAB_KEYS = [
  { group: 0, key: "↓", what: "the next message", session: true, together: "the next row" },
  { group: 0, key: "↑", what: "the previous message", session: true, together: "the previous row" },
  { group: 0, key: "PgDn", what: "a page down", session: true, together: true },
  { group: 0, key: "PgUp", what: "a page up", session: true, together: true },
  { group: 0, key: "Home", what: "the first message", session: true, together: "the first row" },
  { group: 0, key: "End", what: "the last message; while live, follow the new ones again", session: true,
    together: "the last row; while live, follow the new rows again" },
  { group: 0, key: "→", what: "one second later", session: true },
  { group: 0, key: "←", what: "one second earlier", session: true },
  { group: 0, key: "Shift+→", what: "one minute later", session: true },
  { group: 0, key: "Shift+←", what: "one minute earlier", session: true },
  { group: 0, key: "g", what: "go to a message number, a time of day, +5 / -5 messages, +10s / -10s, or an event", session: true,
    together: "go to a time of day, +5 / -5 rows, +10s / -10s" },
  { group: 0, key: "Backspace", what: "back to where the last jump started", session: true },
  { group: 1, key: "n", what: "the next anomaly: a warning, an error or an unmatched message", session: true,
    together: "the next row with an anomaly" },
  { group: 1, key: "N", what: "the previous anomaly", session: true, together: "the previous row with an anomaly" },
  { group: 1, key: "F8", what: "the next anomaly (VS Code's key for the next problem)", session: true },
  { group: 1, key: "Shift+F8", what: "the previous anomaly", session: true },
  { group: 1, key: "a", what: "all messages, or only the anomalies", session: true },
  { group: 1, key: "Esc", what: "end the comparison of two messages; else close the rule filter: all messages again", session: true },
  { group: 2, key: "f", what: "choose a field and chart it in the Field panel", session: true },
  { group: 2, key: "]", what: "the next change of the selected field", session: true },
  { group: 2, key: "[", what: "the previous change of the selected field", session: true },
  { group: 2, key: "d", what: "count the changes of the selected field as anomalies, or stop counting them", session: true },
  { group: 2, key: "w", what: "what changes in this session, in the Field panel", session: true },
  { group: 2, key: "e", what: "open every field of the message", session: true, together: "open every field, in every column" },
  { group: 2, key: "c", what: "close every field of the message", session: true, together: "close every field, in every column" },
  { group: 3, key: "s", what: "New session: keep this one, start the next (live view)", session: true },
  { group: 3, key: "r", what: "Reset: move this session to the trash, start the next (live view; asks first)", session: true },
  { group: 4, key: "t", what: "Together: the sessions recorded at the same time", session: true },
  { group: 4, key: "p", what: "the bytes of the selected message", session: true, together: "the bytes of the selected row's message" },
  { group: 4, key: "?", what: "this guide (? or Esc closes it)", session: true, together: true },
];

/** The keys of a tab ("session" or "together") by group: [{group, keys: [{key, what}]}], the
    groups with no key of the tab left out. Pure. */
function tabKeys(tab) {
  return KEY_GROUPS.map((group, i) => ({
    group,
    keys: TAB_KEYS.filter(row => row.group === i && row[tab]).map(row => ({ key: row.key, what: typeof row[tab] === "string" ? row[tab] : row.what })),
  })).filter(group => group.keys.length);
}

const keysEsc = text => String(text).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/** The keys guide of a tab, as HTML: a title, then a block for each group. Pure. */
function keysGuideHtml(tab) {
  const groups = tabKeys(tab).map(g => `<section><h3>${keysEsc(g.group)}</h3><table>${
    g.keys.map(k => `<tr><td><kbd>${keysEsc(k.key)}</kbd></td><td>${keysEsc(k.what)}</td></tr>`).join("")}</table></section>`);
  return `<div class="khead"><span class="ktitle">Keys of ${tab === "together" ? "Together" : "the session tab"}</span>` +
    `<span class="mut">? or Esc closes this guide</span></div><div class="kgroups">${groups.join("")}</div>`;
}

/** Opens the keys guide on the right of the page (session.css .keys), or closes it when it is
    open. It takes no focus: the page's keys keep working while it is open. */
function keysToggle(tab) {
  const open = document.getElementById("keys");
  if (open) { open.remove(); return; }
  const el = document.createElement("div");
  el.id = "keys"; el.className = "keys"; el.setAttribute("role", "dialog"); el.setAttribute("aria-label", "Keys");
  el.innerHTML = keysGuideHtml(tab);
  document.body.appendChild(el);
}

/** A key while the guide is open: ? and Esc close it (true: the key was taken). */
function keysKey(event) {
  const open = document.getElementById("keys");
  if (!open || (event.key !== "Escape" && event.key !== "?")) return false;
  event.preventDefault(); open.remove();
  return true;
}

if (typeof module !== "undefined") module.exports = { liveParts, liveLooker, liveMay, liveDone, liveShown, liveFresh, LOOK_TIMEOUT_MS,
  timelineBins, timelineOn, timelineOf, listGeometry, TL_BINS, LIST_MAX_PX,
  lookTimes, timed, timesBegin, timesAdd, timesSet, timesEnd, timesFrame, timesLine, LOOK_TIMES_MS,
  KEY_GROUPS, TAB_KEYS, tabKeys, keysGuideHtml };
