
/* --------------------------------------------------------------------- together */

/* Together: the session with the sessions of the other runs that recorded at the same
   time, on one timeline (a lane per session; a click on its name hides or shows it) and in
   one list. A message opens with the messages the others received at that moment (within
   NEAR_US) beside it, each with its fields; "Open in its session" leaves Together. */
const NEAR_US = 2e6;
const LANE_COLORS = ["#1d9bf0", "#3cc1b4", "#a68bf5", "#e58fd0", "#7fd17f", "#f0a35e"];
const LANE_LEFT = 110;  // pixels for the names
const together = { lanes: [], merged: null, chosen: -1, asked: 0, view: null, path: null };
STATUS_KEYS.together = [["↑↓", "message"], ["T", "back"], ["Esc", "back"], ["?", "keys"]];

/* Together for the session shown. Asked again while it is open (a running session grew),
   it keeps the chosen message, the hidden lanes and the scroll position; opened anew, it
   starts at the message selected in the session. */
async function openTogether() {
  const session = state.session;
  if (!session) return;
  const again = !$("together-view").hidden && together.path === session.path;
  const keep = again ? chosenMoment() : sessionMoment(session);
  const hidden = new Set(again ? together.lanes.filter(lane => !lane.on).map(lane => lane.s.path) : []);
  if (!again) setBusy("Loading the other runs…");
  try {
    const list = await api("together", { path: session.path });
    const loaded = await Promise.all(list.map(item => item.path === session.path ? session : Session.load(item.path)));
    if (state.session !== session) return;  // another session opened meanwhile
    const configs = list.map(item => item.config);
    together.lanes = loaded.map((s, k) => ({
      s, color: LANE_COLORS[k % LANE_COLORS.length], on: !hidden.has(s.path),
      name: configs.filter(c => c === configs[k]).length > 1 ? `${configs[k]} ${split(list[k].path).pop()}` : configs[k],
    }));
  } catch (error) {
    if (!again) fail(error);  // a poll that failed keeps what is shown
    return;
  } finally {
    if (!again) setBusy("");
  }
  together.path = session.path;
  together.merged = null;
  together.chosen = -1;
  showTogether(true, keep, again ? { list: $("t-list").scrollTop } : null);
}

/* The chosen message of Together, by its session's path (lanes are made anew at each load). */
function chosenMoment() {
  const merged = together.merged;
  if (!merged || together.chosen < 0) return null;
  return { path: together.view[merged.session[together.chosen]].s.path, n: merged.number[together.chosen], ts: merged.ts[together.chosen] };
}
/* The message selected in the session (or the time of a drop event selected there). */
function sessionMoment(session) {
  const value = state.rows ? state.rows[state.selected] : undefined;
  if (value == null) return null;
  return value < 0 ? { path: null, n: -1, ts: session.drops[-value - 1].ts } : { path: session.path, n: value, ts: session.ts[value] };
}

function showTogether(shown, keep = null, scroll = null) {
  $("together-view").hidden = !shown;
  $("session").hidden = shown;
  $("together-button").setAttribute("aria-pressed", String(shown));
  if (shown) {
    if (together.lanes.length < 2) $("t-note").textContent = "No other run recorded while this session did.";
    else $("t-note").textContent = "";
    document.body.dataset.layout = layoutMode();
    renderStatusKeys("together");
    mergeTogether(keep, scroll);
    if (!scroll) $("t-list").focus();
  } else {
    renderStatusKeys("session");
    if (state.session) { applyLayout(); drawTimeline(); renderList(); updateStatus(); }
  }
}

/* Merges the lanes shown; ``chosen`` (a moment, see chosenMoment) stays chosen, or the
   nearest message when its lane is hidden. ``scroll``: the list's position to keep. */
function mergeTogether(chosen = chosenMoment(), scroll = null) {
  together.view = together.lanes.filter(lane => lane.on);
  together.merged = mergeByTime(together.view.map(lane => lane.s));
  together.chosen = -1;
  if (chosen) {
    const at = together.view.findIndex(lane => lane.s.path === chosen.path);
    if (at >= 0) for (let k = 0; k < together.merged.count; k++) {
      if (together.merged.session[k] === at && together.merged.number[k] === chosen.n) { together.chosen = k; break; }
    }
    // Its session was hidden: stay at that moment, with the nearest message of the others.
    if (together.chosen < 0) together.chosen = nearestIndex(together.merged.ts, together.merged.count, chosen.ts);
  }
  $("t-inner").style.height = `${together.merged.count * ROW}px`;
  if (scroll) $("t-list").scrollTop = scroll.list;
  else if (together.chosen >= 0) revealTogether(together.chosen, true);
  renderTogetherList();
  drawTogether();
  showColumns();
  updateTogetherStatus();
}

/* Scrolls Together's list to row k: just enough, or with it in the middle. */
function revealTogether(k, center = false) {
  const list = $("t-list"), top = k * ROW;
  if (top >= list.scrollTop && top + ROW <= list.scrollTop + list.clientHeight) return;
  if (center) list.scrollTop = Math.max(0, top - (list.clientHeight - ROW) / 2);
  else if (top < list.scrollTop) list.scrollTop = top;
  else list.scrollTop = top + ROW - list.clientHeight;
}

/* The status bar while Together is shown: the chosen row and how many sessions are shown. */
function updateTogetherStatus() {
  const merged = together.merged;
  if (!merged) return;
  const shownLanes = together.view.length, lanes = together.lanes.length;
  const sessions = `${shownLanes} of ${lanes} session${lanes === 1 ? "" : "s"} shown`;
  $("status-pos").textContent = together.chosen >= 0
    ? `${(together.chosen + 1).toLocaleString("en-US")} of ${merged.count.toLocaleString("en-US")} in time order · ${sessions}`
    : `${merged.count.toLocaleString("en-US")} messages · ${sessions}`;
}

function renderTogetherList() {
  const list = $("t-list"), inner = $("t-inner"), merged = together.merged;
  if (!merged) return;
  const first = Math.max(0, Math.floor(list.scrollTop / ROW) - 5);
  const last = Math.min(merged.count, Math.ceil((list.scrollTop + list.clientHeight) / ROW) + 5);
  inner.textContent = "";
  for (let k = first; k < last; k++) {
    const lane = together.view[merged.session[k]], n = merged.number[k], status = lane.s.status[n];
    const kind = STATUS[status];
    inner.append(el("div", { class: `row ${kind}${k === together.chosen ? " selected" : ""}`, style: `top:${k * ROW}px`, onclick: () => chooseTogether(k) },
      el("span", { class: "lane", title: lane.name, style: `background:${lane.color}26;color:${lane.color}` }, lane.name),
      el("span", {}, formatClock(merged.ts[k])), el("span", { class: "n" }, `#${(n + 1).toLocaleString("en-US")}`), el("span", {}, kind)));
  }
}

function chooseTogether(k, scroll = false) {
  const merged = together.merged;
  if (!merged || !merged.count) return;
  together.chosen = Math.max(0, Math.min(merged.count - 1, k));
  if (scroll) revealTogether(together.chosen);
  renderTogetherList();
  drawTogether();
  showColumns();
  updateTogetherStatus();
}

function drawTogether() {
  const canvas = $("t-timeline"), width = canvas.clientWidth, height = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio; canvas.height = height * ratio;
  const g = canvas.getContext("2d"), styles = getComputedStyle(document.body), color = name => styles.getPropertyValue(name).trim();
  g.setTransform(ratio, 0, 0, ratio, 0, 0);
  g.clearRect(0, 0, width, height);
  const lanes = together.lanes.filter(lane => lane.s.count);
  if (!lanes.length) return;
  const start = Math.min(...lanes.map(lane => lane.s.ts[0])), end = Math.max(...lanes.map(lane => lane.s.ts[lane.s.count - 1]));
  const span = Math.max(1, end - start), plot = Math.max(1, width - LANE_LEFT - 8), lane = (height - 16) / together.lanes.length;
  const x = ts => LANE_LEFT + (ts - start) / span * plot;
  together.timeline = { start, span, plot, lane };
  g.font = `12px ${color("--mono")}`;
  together.lanes.forEach((item, k) => {
    const y = k * lane;
    g.globalAlpha = item.on ? 1 : 0.4;
    g.fillStyle = item.color;
    g.fillText(`${item.on ? "●" : "○"} ${shortName(item.name, 13)}`, 6, y + lane / 2 + 4);  // the full name: hover
    if (!item.on) {
      g.fillStyle = color("--faint");
      g.fillText("hidden · click its name to show it", LANE_LEFT + 6, y + lane / 2 + 4);
      g.globalAlpha = 1;
      return;
    }
    g.globalAlpha = 1;
    // One mark per pixel column, the worst status winning, so that long sessions draw quickly.
    const marks = new Uint8Array(Math.ceil(plot) + 1);
    for (let n = 0; n < item.s.count; n++) {
      const column = Math.round(x(item.s.ts[n]) - LANE_LEFT);
      marks[column] = Math.max(marks[column], item.s.status[n] + 1);
    }
    marks.forEach((mark, column) => {
      if (!mark) return;
      g.fillStyle = mark === ERROR + 1 ? color("--error") : mark === WARNING + 1 ? color("--warn") : `${item.color}70`;
      g.fillRect(LANE_LEFT + column, y + 5, mark === DECODED + 1 ? 1 : 2, lane - 10);
    });
  });
  g.fillStyle = color("--faint");
  g.font = `10px ${color("--mono")}`;
  for (let k = 0; k <= 6; k++) { const ts = start + span * k / 6; g.fillText(formatClock(ts).slice(0, 8), Math.min(x(ts) + 2, width - 56), height - 3); }
  if (together.chosen >= 0) {
    const ts = together.merged.ts[together.chosen];
    g.fillStyle = color("--select"); g.fillRect(x(ts - NEAR_US), 0, Math.max(1, x(ts + NEAR_US) - x(ts - NEAR_US)), height - 14);
    g.fillStyle = color("--accent"); g.fillRect(x(ts) - 1, 0, 2, height - 14);
  }
}

async function showColumns() {
  const asked = ++together.asked, box = $("t-detail"), merged = together.merged, scrolled = box.scrollLeft;
  if (!merged || together.chosen < 0) {
    box.textContent = "";
    box.append(el("div", { class: "t-empty" }, "Choose a message: it opens here, with the messages the other runs received at that moment beside it."));
    return;
  }
  const mainLane = together.view[merged.session[together.chosen]], ts = merged.ts[together.chosen];
  const picks = [{ lane: mainLane, n: merged.number[together.chosen], main: true }];
  for (const lane of together.view) {
    if (lane === mainLane) continue;
    const n = nearestIndex(lane.s.ts, lane.s.count, ts);
    picks.push(n >= 0 && Math.abs(lane.s.ts[n] - ts) <= NEAR_US ? { lane, n } : { lane, none: true });
  }
  let answers;
  try {
    answers = await Promise.all(picks.map(p => p.none ? null : p.lane.s.message(p.n)));
  } catch (error) {
    if (asked === together.asked) { box.textContent = ""; box.append(el("div", { class: "t-empty" }, `Cannot read the messages: ${error.message || error}`)); }
    return;
  }
  if (asked !== together.asked) return;  // another message was chosen meanwhile
  box.textContent = "";
  picks.forEach((p, k) => {
    const s = p.lane.s, column = el("div", { class: `t-col${p.main ? " main" : ""}` });
    column.append(el("div", { class: "t-col-head" },
      el("span", { class: "lane", title: p.lane.name, style: `background:${p.lane.color}26;color:${p.lane.color}` }, p.lane.name),
      p.none ? el("span", { class: "muted" }, "nothing within 2 s") : el("span", {}, `#${(p.n + 1).toLocaleString("en-US")} of ${s.count.toLocaleString("en-US")}`),
      p.none || p.main ? null : el("span", { class: "muted" }, formatDelta(s.ts[p.n] - ts)),
      el("span", { class: "spacer" }),
      p.none ? null : el("button", { title: "Leave Together and open this message in its session", onclick: () => { showTogether(false); openAt(s.path, p.n); } }, "Open in its session")));
    const answer = answers[k];
    if (answer) {
      const record = answer.record, fields = record.fields || record.partial_fields || null;
      column.append(kvList([["Time", formatTime(s.ts[p.n])], ["Status", record.decode_status + (record.root_type ? ` (${record.root_type})` : "")]]));
      for (const warning of record.warnings || []) column.append(el("div", { class: "box warning" }, `${warning.field}: ${warning.message}`));
      if (record.error) {
        column.append(el("div", { class: "box error" }, `Decoding error ${record.error.kind}` +
          (record.error.field_path ? ` in ${record.error.field_path}` : "") + `: ${record.error.message}`));
      }
      if (fields) {
        const changed = new Set();
        if (answer.previous) diff(answer.previous, fields, "", changed);
        const warnings = new Map((record.warnings || []).map(w => [w.field, w.message]));
        const open = answer.previous ? branchesOf([...changed, ...warnings.keys(), record.error && record.error.field_path]) : null;
        column.append(el("div", { class: "tree" }, renderFields(fields, "", changed, warnings, open, () => false, answer.previous)));
      }
    }
    box.append(column);
  });
  box.scrollLeft = scrolled;  // the same message read again (a running session) keeps its place
}

$("together-button").addEventListener("click", () => {
  if ($("together-view").hidden) openTogether(); else showTogether(false);
});
$("t-close").addEventListener("click", () => showTogether(false));
$("t-list").addEventListener("scroll", renderTogetherList);
$("t-timeline").addEventListener("click", event => {
  const t = together.timeline;
  if (!t) return;
  if (event.offsetX < LANE_LEFT) {  // a session's name: hide or show it
    const item = together.lanes[Math.floor(event.offsetY / t.lane)];
    if (item) { item.on = !item.on; mergeTogether(); }
    return;
  }
  if (!together.merged || !together.merged.count) return;
  chooseTogether(nearestIndex(together.merged.ts, together.merged.count, t.start + (event.offsetX - LANE_LEFT) / t.plot * t.span), true);
});
$("t-timeline").addEventListener("mousemove", event => {
  const canvas = $("t-timeline"), t = together.timeline, names = event.offsetX < LANE_LEFT;
  const item = names && t ? together.lanes[Math.floor(event.offsetY / t.lane)] : null;
  canvas.style.cursor = names ? "pointer" : "crosshair";
  canvas.title = item ? `${item.name}: click to ${item.on ? "hide" : "show"} it` : "";
});
// Together is drawn for the window's size: drawn again when it changes (the list and the columns follow by CSS).
window.addEventListener("resize", () => {
  if ($("together-view").hidden) return;
  document.body.dataset.layout = layoutMode();
  drawTogether();
  renderTogetherList();
});

/* Keys while Together is shown: ↑ ↓ PgUp PgDn Home End move, Esc leaves. */
function togetherKey(event) {
  const page = Math.max(1, Math.floor($("t-list").clientHeight / ROW) - 1), at = together.chosen;
  const moves = { ArrowDown: at + 1, ArrowUp: at - 1, PageDown: at + page, PageUp: at - page, Home: 0, End: Infinity };
  if (event.key === "Escape" || shortcutKey(event).key === "t") { event.preventDefault(); showTogether(false); return true; }
  if (!(event.key in moves) || !together.merged || !together.merged.count) return false;
  event.preventDefault();
  chooseTogether(at < 0 && event.key !== "End" ? 0 : moves[event.key], true);
  return true;
}
