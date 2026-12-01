/* -------------------------------------------------------------------- input */

/* ------------------------------------------------------------- pane sizes ---
   Layout by window width: wide (WIDE_LAYOUT px and more), the list, the detail
   and the change panel side by side; medium, the change panel below the
   detail; narrow (below MEDIUM_LAYOUT), the message list above both. The
   dividers between the panes resize them (drag, double-click to restore,
   arrow keys when focused); the change panel can be hidden. Sizes are kept in
   this browser (localStorage, where the page may use it) and limited to what
   the window leaves for the message detail. */

const WIDE_LAYOUT = 1400, MEDIUM_LAYOUT = 1000;
const LAYOUT_KEY = "sirr-viewer.layout";
const LAYOUT_DEFAULT = { left: 420, listHeight: 280, changes: 560, changesHeight: 0.4, summary: 0.45, changesHidden: false,
                         hideUnchanging: true };
const MIN_LIST = 180, MIN_LIST_HEIGHT = 110, MIN_DETAIL = 320, MIN_DETAIL_HEIGHT = 160;
const MIN_CHANGES = 240, MIN_CHANGES_HEIGHT = 300, MIN_SUMMARY = 60, MIN_CHANGE_LIST = 80;
const layout = { ...LAYOUT_DEFAULT };
try { Object.assign(layout, JSON.parse(localStorage.getItem(LAYOUT_KEY)) || {}); } catch (error) { /* not allowed or not JSON */ }

function saveLayout() {
  try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout)); } catch (error) { /* not allowed here */ }
}
const clamp = fitSize;  // the upper limit wins: nothing is ever larger than the space it has
const layoutMode = () => window.innerWidth >= WIDE_LAYOUT ? "wide" : window.innerWidth >= MEDIUM_LAYOUT ? "medium" : "narrow";

function setOrientation(splitter, horizontal) {
  splitter.classList.toggle("horizontal", horizontal);
  splitter.classList.toggle("vertical", !horizontal);
  splitter.setAttribute("aria-orientation", horizontal ? "horizontal" : "vertical");
}

/* Arranges the panes for the window width and sets their sizes from ``layout``
   (the stored sizes stay; only what is shown is limited). */
function applyLayout() {
  const mode = layoutMode();
  document.body.dataset.layout = mode;
  setOrientation($("split-left"), mode === "narrow");
  setOrientation($("split-changes"), mode !== "wide");
  const panes = $("panes"), changes = $("changes"), shown = !changes.hidden;
  if (!panes.clientWidth) return;
  if (mode === "narrow") {
    $("left").style.height = `${clamp(layout.listHeight, MIN_LIST_HEIGHT, panes.clientHeight - MIN_DETAIL_HEIGHT)}px`;
  } else {
    const beside = mode === "wide" && shown ? clamp(layout.changes, MIN_CHANGES, panes.clientWidth - MIN_DETAIL - MIN_LIST) : 0;
    $("left").style.width = `${clamp(layout.left, MIN_LIST, panes.clientWidth - MIN_DETAIL - beside)}px`;
  }
  if (!shown) return;
  const work = $("work");
  if (mode === "wide") changes.style.width = `${clamp(layout.changes, MIN_CHANGES, work.clientWidth - MIN_DETAIL)}px`;
  else changes.style.height = `${clamp(Math.round(layout.changesHeight * work.clientHeight), MIN_CHANGES_HEIGHT, work.clientHeight - MIN_DETAIL_HEIGHT)}px`;
  const height = changes.clientHeight;
  if (height && !$("change-summary").hidden) {
    // The summary shares with the change list what the chart and the heads leave.
    const fixed = ["chart", "element-pick", "change-head", "split-summary"].reduce((sum, id) => sum + $(id).offsetHeight, 0)
      + (changes.querySelector(".panel-head") || { offsetHeight: 0 }).offsetHeight;
    $("change-summary").style.height = `${splitHeight(height, fixed, layout.summary, MIN_SUMMARY, MIN_CHANGE_LIST)}px`;
  }
}

/* Shows or hides the change summary and list below the chart ("Chart only"); remembered for the next field. */
function showChanges(shown) {
  layout.changesHidden = !shown;
  // Only on the Field tab: the What changes tab keeps them hidden.
  for (const id of ["change-summary", "split-summary", "change-head", "change-list"]) $(id).hidden = !shown || WC.tab === "changes";
  setPressed("toggle-changes", !shown);
  $("changes").classList.toggle("chart-only", !shown && WC.tab !== "changes");
  applyLayout();
  if (state.chart) drawChart();
  renderChangeList();
}
$("toggle-changes").addEventListener("click", () => { showChanges(layout.changesHidden); saveLayout(); });

/* A divider: ``measure()`` gives the size it changes as shown, ``resize(start, delta)``
   stores the new one from the drag distance (along the divider's current axis). */
function makeSplitter(splitter, measure, resize, reset) {
  const changed = () => { applyLayout(); renderList(); renderChangeList(); };
  const axis = event => splitter.classList.contains("horizontal") ? event.clientY : event.clientX;
  splitter.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    event.preventDefault();
    splitter.setPointerCapture(event.pointerId);
    const direction = splitter.classList.contains("horizontal") ? "horizontal" : "vertical";
    splitter.classList.add("dragging");
    document.body.classList.add("resizing", direction);
    const origin = axis(event), start = measure();
    const move = moved => { resize(start, axis(moved) - origin); changed(); };
    const end = () => {
      splitter.removeEventListener("pointermove", move);
      splitter.classList.remove("dragging");
      document.body.classList.remove("resizing", "horizontal", "vertical");
      saveLayout();
    };
    splitter.addEventListener("pointermove", move);
    splitter.addEventListener("pointerup", end, { once: true });
    splitter.addEventListener("pointercancel", end, { once: true });
  });
  splitter.addEventListener("dblclick", () => { reset(); changed(); saveLayout(); });
  splitter.addEventListener("keydown", event => {
    const horizontal = splitter.classList.contains("horizontal");
    const step = (horizontal ? { ArrowUp: -20, ArrowDown: 20 } : { ArrowLeft: -20, ArrowRight: 20 })[event.key];
    if (step === undefined) return;
    event.preventDefault();
    event.stopPropagation();  // not the message list's arrow keys
    resize(measure(), step);
    changed();
    saveLayout();
  });
}

// The message list: its width, or its height when it is above the detail.
makeSplitter($("split-left"),
  () => layoutMode() === "narrow" ? $("left").offsetHeight : $("left").offsetWidth,
  (start, delta) => {
    if (layoutMode() === "narrow") layout.listHeight = Math.max(MIN_LIST_HEIGHT, start + delta);
    else layout.left = Math.max(MIN_LIST, start + delta);
  },
  () => { layout.left = LAYOUT_DEFAULT.left; layout.listHeight = LAYOUT_DEFAULT.listHeight; });
// The change panel: its width beside the detail, or its height below it (as a share of the space).
makeSplitter($("split-changes"),
  () => layoutMode() === "wide" ? $("changes").offsetWidth : $("changes").offsetHeight,
  (start, delta) => {
    if (layoutMode() === "wide") layout.changes = Math.max(MIN_CHANGES, start - delta);
    else layout.changesHeight = Math.max(MIN_CHANGES_HEIGHT, start - delta) / $("work").clientHeight;
  },
  () => { layout.changes = LAYOUT_DEFAULT.changes; layout.changesHeight = LAYOUT_DEFAULT.changesHeight; });
setOrientation($("split-summary"), true);
makeSplitter($("split-summary"), () => $("change-summary").offsetHeight,
  (start, delta) => { layout.summary = Math.max(MIN_SUMMARY, start + delta) / $("changes").clientHeight; },
  () => { layout.summary = LAYOUT_DEFAULT.summary; });

/* Rebuilds the list after its filter changed, keeping the selected message where it is shown. */
function refilter() {
  if (!state.session) return;
  const current = state.rows ? state.rows[state.selected] : undefined;  // no rows yet on the first open
  buildRows();
  drawTimeline();
  updateStatus();
  const row = state.rows.indexOf(current);
  if (row >= 0) select(row);
  else if (current >= 0) selectAt(state.session.ts[current]);
  else select(0);
}

function setPressed(id, pressed) { $(id).setAttribute("aria-pressed", String(Boolean(pressed))); }

function showAnomaliesOnly(only) {
  state.onlyAnomalies = only;
  setPressed("show-all", !only);
  setPressed("show-anomalies", only);
  refilter();
}
$("show-all").addEventListener("click", () => showAnomaliesOnly(false));
$("show-anomalies").addEventListener("click", () => showAnomaliesOnly(true));

const KIND_NAMES = { warning: "Warnings", error: "Errors", drop: "Dropped datagrams", unmatched: "Unmatched messages" };
function setKind(kind, on, quiet = false) {
  state.kinds[kind] = on;
  setPressed(`kind-${kind}`, on);
  if (!quiet) toast(on ? `${KIND_NAMES[kind]} shown again` : `${KIND_NAMES[kind]} hidden: in the list, on the timeline and for N`);
}
for (const kind of ["warning", "error", "drop", "unmatched"]) {
  $(`kind-${kind}`).addEventListener("click", () => { setKind(kind, !state.kinds[kind]); refilter(); });
$("kind-rule").addEventListener("click", () => applyRuleFilter(null));
}

/* "Changes as anomalies" of the chosen field (D). */
function setDataChange(on) {
  if (on && !state.chart) { toast("Choose a field first (F)"); return; }
  state.dataChange = on;
  setPressed("data-change", on);
  showDeltaCount();
  refilter();
  toast(on ? `Changes of ${state.chart.path} count as anomalies` : "Changes no longer count as anomalies");
}
$("data-change").addEventListener("click", () => setDataChange(!state.dataChange));
$("kind-delta").addEventListener("click", () => setDataChange(false));

/* The count of data changes beside the anomaly kinds, while "Changes as anomalies" is on. */
function showDeltaCount() {
  const changes = state.chart && state.chart.result && state.chart.result.changes;
  $("kind-delta").hidden = !(state.dataChange && changes);
  if (changes) {  // the messages marked: at most CHANGED_LIMIT, the latest
    const marked = state.chart.numbers ? state.chart.numbers.numbers.length : changes.changes;
    $("count-delta").textContent = marked < changes.changes ? `${marked.toLocaleString("en-US")} of ${changes.changes.toLocaleString("en-US")}`
      : changes.changes.toLocaleString("en-US");
  }
}

$("picker").addEventListener("click", () => openPalette());
$("open-field").addEventListener("click", () => openPalette());
$("palette-input").addEventListener("input", () => filterPalette());
$("palette-input").addEventListener("keydown", event => {
  const count = Math.min(palette.items.length, 600);
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    if (!count) return;
    palette.active = (palette.active + (event.key === "ArrowDown" ? 1 : count - 1)) % count;
    renderPalette();
  } else if (event.key === "Enter") {
    event.preventDefault();
    const item = palette.items[palette.active];
    if (item) { closePalette(); chooseField(item.path); }
  } else if (event.key === "Escape") {
    event.preventDefault();
    closePalette();
  }
  event.stopPropagation();
});
$("palette").addEventListener("click", event => { if (event.target === $("palette")) closePalette(); });

/* The theme: the system's until chosen here; the choice is kept in this browser. */
const THEME_KEY = "sirr-viewer.theme";
function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  if (state.session && !$("session").hidden) { drawTimeline(); if (state.chart) drawChart(); }
}
try { applyTheme(localStorage.getItem(THEME_KEY)); } catch (error) { /* not allowed here */ }
$("theme").addEventListener("click", () => {
  const current = document.documentElement.dataset.theme
    || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  const next = current === "dark" ? "light" : "dark";
  applyTheme(next);
  try { localStorage.setItem(THEME_KEY, next); } catch (error) { /* not allowed here */ }
});

/* A short note at the bottom of the window, gone after a moment. */
let toastTimer = null;
function toast(text) {
  const box = $("toast");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 2600);
}

/* The status bar: the selected message, the kinds hidden, and the keys of this screen. */
const STATUS_KEYS = {
  session: [["↑↓", "message"], ["N", "next anomaly"], ["A", "anomalies"], ["G", "go to"], ["F", "field"], ["W", "what changes"], ["T", "together"], ["/", "find"], ["?", "all keys"]],
  listing: [["M", "monitor"], ["?", "keys"]],
  monitor: [["Esc", "recordings"], ["?", "keys"]],
  start: [],
};
function renderStatusKeys(name) {
  const box = $("status-keys");
  box.textContent = "";
  for (const [key, what] of STATUS_KEYS[name] || []) box.append(el("span", {}, el("kbd", {}, key), what));
}
function updateStatus() {
  const session = state.session;
  if (!session || $("session").hidden) { $("status-pos").textContent = ""; return; }
  const value = state.rows[state.selected];
  const kinds = ["warning", "error", "drop", ...(session.counts && session.counts.unmatched ? ["unmatched"] : [])];  // unmatched: when there are some
  const hidden = kinds.filter(kind => !state.kinds[kind]).map(kind => KIND_NAMES[kind].toLowerCase());
  const where = value == null ? "no message shown" : value < 0 ? "dropped datagrams"
    : `#${(value + 1).toLocaleString("en-US")} of ${session.count.toLocaleString("en-US")}`;
  $("status-pos").textContent = [where, `${state.rows.length.toLocaleString("en-US")} in the list`,
    state.onlyAnomalies ? "anomalies only" : "", hidden.length ? `hidden: ${hidden.join(", ")}` : ""].filter(Boolean).join(" · ");
}

/* Go to: "#1200" or "1200" is a message number, "12:31:05" (or 12:31, 12:31:05.250) a time
   on the session's first day; the nearest message shown is selected. */
function goTo(text) {
  const session = state.session;
  $("goto-error").textContent = "";
  if (!session || !session.count || !text.trim()) return;
  const value = text.trim();
  const number = /^#?(\d+)$/.exec(value);
  if (number) {
    const n = Math.max(1, Math.min(session.count, Number(number[1]))) - 1;
    if (Number(number[1]) > session.count) toast(`Only ${plural(session.count, "message")}: #${session.count.toLocaleString("en-US")} shown`);
    const kind = { [WARNING]: "warning", [ERROR]: "error", [UNMATCHED]: "unmatched" }[session.status[n]];
    if ((kind && !state.kinds[kind]) || (state.onlyAnomalies && !isAnomaly(n))) {
      if (kind && !state.kinds[kind]) { setKind(kind, true, true); toast(`${KIND_NAMES[kind]} shown again to show #${n + 1}`); }
      if (state.onlyAnomalies && !isAnomaly(n)) { state.onlyAnomalies = false; setPressed("show-all", true); setPressed("show-anomalies", false); }
      buildRows(); drawTimeline();
    }
    const row = state.rows.indexOf(n);
    if (row >= 0) select(row, true); else selectAt(session.ts[n]);
    return;
  }
  const clock = /^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,3}))?)?$/.exec(value);
  if (!clock) { $("goto-error").textContent = "use #number or HH:MM[:SS]"; return; }
  const day = new Date(session.ts[0] / 1000);
  day.setHours(Number(clock[1]), Number(clock[2]), Number(clock[3] || 0), Number((clock[4] || "0").padEnd(3, "0")));
  selectAt(day.getTime() * 1000);
}
$("goto").addEventListener("keydown", event => {
  if (event.key === "Enter") { event.preventDefault(); goTo(event.target.value); }
  if (event.key === "Escape") event.target.blur();
});

function toggleHelp(shown) { $("help-overlay").hidden = !shown; }
$("help").addEventListener("click", () => toggleHelp(true));
$("help-overlay").addEventListener("click", () => toggleHelp(false));
// The message list draws only the rows in view: scrolling it draws the others.
$("list").addEventListener("scroll", () => renderList());
$("change-list").addEventListener("scroll", () => renderChangeList());
window.addEventListener("resize", () => {
  if (state.session && !$("session").hidden) { applyLayout(); drawTimeline(); renderList(); if (state.chart) { drawChart(); renderChangeList(); } }
});
function closeOverlays() {
  let closed = false;
  if (!$("help-overlay").hidden) { toggleHelp(false); closed = true; }
  if (!$("palette").hidden) { closePalette(); closed = true; }
  return closed;
}

document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    if (closeOverlays()) { event.preventDefault(); return; }
    if (isTyping(event.target) || event.target.tagName === "SELECT") { event.target.blur(); return; }
    if (!$("together-view").hidden) { event.preventDefault(); showTogether(false); }
    if (!$("monitor").hidden) { event.preventDefault(); navigate("").catch(fail); return; }
    return;
  }
  if (isTyping(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.key === "?") { event.preventDefault(); toggleHelp($("help-overlay").hidden); return; }
  if (!$("help-overlay").hidden || !$("palette").hidden) return;
  if (!$("together-view").hidden) { togetherKey(event); return; }
  const { key, back } = shortcutKey(event);  // letters whatever Caps Lock does
  // docs/KEYS.md: r is free (the Reload button stays); one key, one meaning.
  if (key === "m") { event.preventDefault(); if ($("monitor").hidden) openMonitor().catch(fail); return; }  // from any screen
  if ($("session").hidden || !state.rows) return;
  const navigation = ["ArrowDown", "ArrowUp", "PageDown", "PageUp", "Home", "End"].includes(event.key);
  if (event.target.tagName === "SELECT") {
    if (navigation) event.target.blur(); else if (key.length !== 1) return;
  }
  if (event.target.classList && event.target.classList.contains("splitter") && event.key.startsWith("Arrow")) return;
  const press = id => { const target = $(id); if (target) { event.preventDefault(); target.click(); } };
  switch (key) {
    case "g": { event.preventDefault(); $("goto").focus(); $("goto").select(); return; }
    case "f": event.preventDefault(); openPalette(); return;
    case "w": event.preventDefault(); showWhatChanges(!whatChangesShown()); return;
    case "t": event.preventDefault(); openTogether(); return;
    case "/": {
      const find = $("find-field");
      if (find) { event.preventDefault(); find.focus(); find.select(); }
      return;
    }
    case "a": showAnomaliesOnly(!state.onlyAnomalies); toast(state.onlyAnomalies ? "Anomalies only" : "All messages"); return;
    case "d": setDataChange(!state.dataChange); return;
    case "e": return press("expand-all");
    case "c": return press("collapse-all");
    case "p": {
      const payload = $("detail").querySelector("details.payload");
      if (payload) { event.preventDefault(); payload.open = !payload.open; if (payload.open) payload.scrollIntoView({ block: "nearest" }); }
      return;
    }
  }
  const page = Math.max(1, Math.floor($("list").clientHeight / ROW) - 1);
  let row = null;
  if (event.key === "ArrowDown") row = state.selected + 1;
  else if (event.key === "ArrowUp") row = state.selected - 1;
  else if (event.key === "PageDown") row = state.selected + page;
  else if (event.key === "PageUp") row = state.selected - page;
  else if (event.key === "Home") row = 0;
  else if (event.key === "End") row = state.rows.length - 1;
  else if (key === "n") {
    const step = back ? -1 : 1;
    for (let r = state.selected + step; r >= 0 && r < state.rows.length; r += step) {
      if (isAnomalyRow(state.rows[r])) { row = r; break; }
    }
    if (row === null) { toast(step > 0 ? "No anomaly after this message" : "No anomaly before this message"); return; }
  }
  if (row !== null) { event.preventDefault(); select(row); }
});

$("open-wc").addEventListener("click", () => showWhatChanges(!whatChangesShown()));
$("tab-wc").addEventListener("click", () => showWhatChanges(true));
$("tab-field").addEventListener("click", () => { if (state.chart) showWhatChanges(false); else openPalette(); });
$("wc-whole").addEventListener("click", () => { WC.range = null; loadWhatChanges(); drawRange(); });
$("wc-group").addEventListener("change", loadWhatChanges);
$("wc-find").addEventListener("input", drawWhatChanges);
$("wc-unchanging").addEventListener("change", drawWhatChanges);
$("wc-most").addEventListener("click", () => { WC.sort = "most"; drawWhatChanges(); });
$("wc-least").addEventListener("click", () => { WC.sort = "least"; drawWhatChanges(); });
window.addEventListener("resize", () => drawRange());

$("reload").addEventListener("click", async () => {
  try { await navigate(state.path); } catch (error) { fail(error); }
});
$("follow").addEventListener("click", () => setFollow(!live.follow));

(async function main() {
  const params = new URLSearchParams(location.search);
  if (!token()) {
    $("loading").hidden = true;
    $("no-token").hidden = false;
  } else {
    try { await navigate(params.get("open") || ""); } catch (error) { $("loading").hidden = true; fail(error); }
    pollListening();
    setInterval(pollListening, LISTENING_MS);
  }
  document.body.dataset.ready = "1";
})();
