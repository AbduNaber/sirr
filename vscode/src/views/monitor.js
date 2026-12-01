// @ts-check
/* Monitor: Ports and "Open a port…" (docs/DECISIONS.md, D-25, D-47;
   D-38 point 1): one list of ports; Running goes. The rows are made by
   helpers.js portsTree: the saved runs (one directly, several as groups by name) and the ports
   that are not saved as one more group; each saved run keeps "+ add a line". D-43
   points 2 and 4: a row for each port (udp/5005), its protocols and ≠ other under it; a port
   opened with "+ Open a port…" is a row that does not listen yet, kept in the workspace state. */
"use strict";

const { Item, ApiView } = require("./base");
const { portsTree, pendingList, pendingLeft, pendingKeep } = require("../helpers");

/** A row of portsTree as a tree item: a click on a row that listens opens its live view. */
function itemOf(row) {
  return new Item(row.label, {
    description: row.description, tooltip: row.tooltip, context: row.context, icon: row.icon, data: row.data,
    children: row.children.map(itemOf),
    command: row.open ? { command: "sirr.openLive", title: "Open the live view", arguments: [{ data: row.data }] }
      : row.click ? { command: row.click, title: row.label, arguments: [{ data: row.data }] } : undefined });
}

/** D-43 point 4: the ports opened with "+ Open a port…" and the
    "not saved" ports that listened, in the workspace state (they stay after a reload of the
    window), as [{port, protocols}]; the ones that do not listen now are rows with ▷. */
class PendingPorts {
  /** @param {{get: (key: string, fallback: any) => any, update: (key: string, value: any) => Thenable<void>} | null} state */
  constructor(state) { this.state = state; }
  list() { return pendingList(this.state ? this.state.get(PendingPorts.KEY, []) : []); }
  async set(list) { if (this.state) await this.state.update(PendingPorts.KEY, pendingList(list)); }
}
PendingPorts.KEY = "sirr.openedPorts";

class MonitorView extends ApiView {
  /** @param {any} api @param {PendingPorts | null} [pending] */
  constructor(api, pending = null) { super(api); this.pending = pending; }
  async load() {
    const [running, saved] = await Promise.all([this.api.get("running"), this.api.get("saved")]);
    const runs = running.runs || [];
    const savedRuns = (saved.saved || []).filter(f => f.kind === "run");
    this.runs = runs;
    // the ports kept as rows (pendingKeep): a port opened here, and a "not saved" port that
    // listens, which keeps its row after it stops; while it listens it is an ordinary port row
    const opened = this.pending ? this.pending.list() : [];
    const kept = this.pending ? pendingKeep(opened, runs, savedRuns) : [];
    if (this.pending && JSON.stringify(kept) !== JSON.stringify(opened)) await this.pending.set(kept);
    const left = pendingLeft(kept, runs);
    const sections = [itemOf(portsTree(runs, savedRuns, left))];
    // D-47: one add row for a new port, as Send's "Send to a port…"; the listen form stays (the +
    // of the view's title, a protocol's "Listen on a port with this protocol…", a drop on Monitor).
    sections.push(new Item("Open a port…", { context: "add-port", icon: "add",
                                               tooltip: "A port row that does not listen yet: drop protocols on it, then ▷ starts sirr run PROTOCOLS --port N",
                                               command: { command: "sirr.openPort", title: "Open a port" } }));
    // Recent is gone: Recordings lists the earlier runs.
    return sections;
  }
}

module.exports = { MonitorView, PendingPorts, itemOf };
