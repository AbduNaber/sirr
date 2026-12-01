// @ts-check
/* Recordings: the run folders (meter@5005) and their sessions; a session opens in a session tab.
   D-38: a session's row is its date ("Nov 24 14:29"); its duration, messages and
   anomalies in the description, the folder name in the tooltip (helpers.js sessionRow). A
   session recorded now has the context session-live: no "Move to trash…" on it. */
"use strict";

const { Item, ApiView } = require("./base");
const { sessionRow, hiddenUnmatched } = require("../helpers");

class RecordingsView extends ApiView {
  async load() {
    const [listing, running] = await Promise.all([this.api.get("list", { path: "" }), this.api.get("running").catch(() => ({ runs: [] }))]);
    const configs = listing.configs || [];
    // the unmatched session of a port whose protocols read every datagram so far is not listed
    const hidden = hiddenUnmatched(running.runs || []);
    const items = [];
    for (const config of configs) {
      const all = (await this.api.get("list", { path: config.name })).sessions || [];
      const shown = hidden.has(config.name) ? all.filter(session => !session.running) : all;
      if (!shown.length) continue;
      const children = shown.map(session => {
        const row = sessionRow(config.name, session);
        const data = { path: row.path, start: (session.info || {}).start || null, running: Boolean(session.running) };
        return new Item(row.label, {
          description: row.description, tooltip: row.tooltip, context: row.context, icon: session.running ? "sirr-recording" : "sirr-session",
          command: { command: "sirr.openRecording", title: "Open", arguments: [{ data }] }, data });
      });
      items.push(new Item(config.name, { description: `${shown.length} session${shown.length === 1 ? "" : "s"}`,
                                         context: "recording", icon: "sirr-run-folder", children, data: { name: config.name } }));
    }
    return items.length ? items : [new Item("no recordings yet", { icon: "circle-slash" })];
  }
}

module.exports = { RecordingsView };
