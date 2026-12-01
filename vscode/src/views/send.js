// @ts-check
/* Send: a tree of targets, as Monitor's ports (D-43 point 3; D-40). The rows are
   made by helpers.js sendTree: one row for each target "→ 203.0.113.7:5005" (a saved send file),
   its protocols under it, each ○ or ● when a send of it runs; the targets that have no protocol
   yet (`pending`, kept in the workspace state until a protocol is dropped on them: a saved send file cannot be
   empty); the sends that are not saved as one group "not saved": an open send form
   (src/sendPanel.js; a form that sends and its process are one row) or a process of
   /api/sends. One inline button per row (▶ or ■), the rest in the menu; then "+ Send to a
   port…". A ● row shows the rate; the tree follows the shared look at /api/sends
   (src/sendsWatch.js, every second while something sends) and has no timer of its own. */
"use strict";

const { Item, ApiView } = require("./base");
const { sendTree, sameTarget, targetFileOf } = require("../helpers");

/** A row of sendTree as a tree item: a click runs `click` with the row's data. */
function itemOf(row) {
  return new Item(row.label, {
    description: row.description, tooltip: row.tooltip, context: row.context, icon: row.icon, data: row.data,
    children: row.children.map(itemOf),
    command: row.click ? { command: row.click, title: row.label, arguments: [{ data: row.data }] } : undefined });
}

/** Some row of the tree sends. */
const sendsNow = row => Boolean(row.data && row.data.stop && row.data.stop.length) || row.children.some(sendsNow);

const PENDING_KEY = "sirr.sendTargets";

class SendView extends ApiView {
  /** @param {import("../api").Api} api @param {import("../sendsWatch").SendsWatch} [watch]
      @param {{get: Function, update: Function}} [state] the workspace state: the targets with no
      protocol survive a reload of the window, as Monitor's ports that do not listen yet (D-43) */
  constructor(api, watch, state) {
    super(api);
    this.watch = watch || null;
    /** The sends of the last look of the watch, used by the next load. @type {any[] | null} */
    this.known = null;
    this.state = state || null;
    /** The targets with no protocol yet ({host, port}). @type {{host: string, port: number}[]} */
    this.pending = (this.state && this.state.get(PENDING_KEY)) || [];
    if (this.watch) this.watch.onSends((sends, changed) => { if (changed) { this.known = sends; this.refresh(); } });
  }

  /** "+ Send to a port…" made a target: it shows until it has a saved send file. */
  addPending(target) {
    if (!this.pending.some(t => sameTarget(t, target))) this.pending.push({ host: target.host, port: Number(target.port) });
    this.keepPending();
    this.refresh();
  }
  forgetPending(target) { this.pending = this.pending.filter(t => !sameTarget(t, target)); this.keepPending(); this.refresh(); }
  keepPending() { if (this.state) this.state.update(PENDING_KEY, this.pending); }

  async load() {
    const known = this.known;
    this.known = null;
    const [saved, sends] = await Promise.all([this.api.get("saved"), known ? { sends: known } : this.api.get("sends")]);
    const files = (saved.saved || []).filter(f => f.kind === "send");
    const before = this.pending.length;
    this.pending = this.pending.filter(t => !targetFileOf(files, t));  // saved now: the file is the target
    if (this.pending.length !== before) this.keepPending();
    // the send forms follow the same saved lines and sends (sendMatches): a row and its form agree
    const shown = this.forms ? this.forms.sync(files, sends.sends || []) : sends.sends || [];
    const rows = sendTree(files, shown, this.forms ? this.forms.list() : [], this.pending);
    if (this.watch && rows.some(sendsNow)) this.watch.kick(known ? undefined : sends.sends || []);
    return [
      ...rows.map(itemOf),
      new Item("Send to a port…", { context: "add-send", icon: "add", tooltip: "Give a host and port; then drop protocols on the new target",
                                     command: { command: "sirr.send", title: "Send to a port" } }),
    ];
  }
}

module.exports = { SendView, itemOf };
