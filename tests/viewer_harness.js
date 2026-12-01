// Runs the page-independent code of viewer.html outside a browser (JavaScriptCore's jsc
// or Node). test_viewer.py inserts the viewer's own code at the VIEWER line and the
// inputs as CHECKS, and compares the printed JSON.

const output = typeof print === "function" ? print : console.log;

// Just enough of the DOM for el() and hexDump(): text, with <mark> as [..].
class Node {
  constructor(tag) { this.tag = tag; this.children = []; }
  append(...children) { this.children.push(...children); }
  setAttribute() {}
  addEventListener() {}
  get text() {
    return this.children.map(c => c instanceof Node ? (c.tag === "mark" ? `[${c.text}]` : c.text) : c).join("");
  }
}
globalThis.Node = Node;
globalThis.document = { createElement: tag => new Node(tag) };

/* VIEWER */

(() => {
  const result = { diff: [], hex: [], paths: [], lanes: [], copies: [], typing: [], values: [], columns: [], deltas: [], merges: [], nearest: [], summaries: [], limits: [], states: [], monitor: [], layout: [], flat: [] };
  for (const [previous, current] of CHECKS.diff || []) {
    const changed = new Set();
    diff(previous, current, "", changed);
    result.diff.push([...changed].sort());
  }
  for (const [payloadHex, offset] of CHECKS.hex || []) result.hex.push(hexDump(payloadHex, offset).text);
  for (const path of CHECKS.paths || []) {
    try { result.paths.push(formatFieldPath(parseFieldPath(path))); } catch (error) { result.paths.push("error: " + error.message); }
  }
  for (const changes of CHECKS.changeLanes || []) result.lanes.push(changeLanes(changes).map(l => [l.key, l.total]));
  for (const [bytes, start, format] of CHECKS.copies || []) result.copies.push(copyBytesAs(bytes, start, format));
  for (const target of CHECKS.typing || []) result.typing.push(isTyping(target));
  for (const [fields, path] of CHECKS.values || []) result.values.push(valueAt(fields, path) ?? null);
  for (const [rows, summaryCount] of CHECKS.columns || []) {
    const buffer = new ArrayBuffer(13 * rows.length), view = new DataView(buffer);
    rows.forEach(([ts, length, status], i) => {
      view.setFloat64(8 * i, ts, true);
      view.setUint32(8 * rows.length + 4 * i, length, true);
      view.setUint8(12 * rows.length + i, status);
    });
    const columns = indexColumns(buffer, summaryCount);
    result.columns.push([columns.count, [...columns.ts], [...columns.length], [...columns.status]]);
  }
  for (const micros of CHECKS.deltas || []) result.deltas.push(formatDelta(micros));
  for (const sessions of CHECKS.merges || []) {
    const merged = mergeByTime(sessions.map(ts => ({ ts, count: ts.length })));
    result.merges.push([...Array(merged.count).keys()].map(k => [merged.session[k], merged.number[k]]));
  }
  for (const [ts, value] of CHECKS.nearest || []) result.nearest.push(nearestIndex(ts, ts.length, value));
  for (const [chart, rules] of CHECKS.summaries || []) result.summaries.push(chartSummary(chart, rules));
  for (const rules of CHECKS.limits || []) { const l = chartLimits(rules); result.limits.push([l.min ?? null, l.max ?? null]); }
  for (const [info, modified, running] of CHECKS.states || []) result.states.push(sessionState(info, modified, running));
  for (const [what, ...args] of CHECKS.monitor || []) {
    const fn = { runWords, parseRunArgs, lineRunNames, savedRunsHeading, recentRuns, startBodyOf, originText }[what];
    result.monitor.push(fn(...args));
  }
  for (const [fields, changed, warnings] of CHECKS.flat || [])
    result.flat.push(flattenFields(fields, "", new Set(changed), new Map(Object.entries(warnings))));
  for (const [what, ...args] of CHECKS.layout || []) result.layout.push({ fitSize, splitHeight }[what](...args));
  // 0.21.3: exact integers, Caps Lock-proof keys, short names.
  result.exact = (CHECKS.exact || []).map(text => parseExactJson(text));
  result.keys = (CHECKS.keys || []).map(event => shortcutKey(event));
  result.names = (CHECKS.names || []).map(([name, limit]) => shortName(name, limit));
  // A fixed offset, or one that changes at ``at`` (a daylight-saving change), in µs.
  result.ticks = (CHECKS.ticks || []).map(([start, end, unit, before, after, at]) =>
    timeTicks(start, end, unit, ts => (at != null && ts >= at ? after : before)));
  output(JSON.stringify(result));
})();
