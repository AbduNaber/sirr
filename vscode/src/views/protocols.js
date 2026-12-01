// @ts-check
/* Protocols: name · source · parser state; below it the schema file, the conversion report
   and the rules files, each opening in the editor. The protocol can be dragged onto Monitor or Send;
   its menu (package.json) has the rest. */
"use strict";

const path = require("path");
const vscode = require("vscode");
const { Item, ApiView } = require("./base");
const { protocolPorts } = require("../helpers");

class ProtocolsView extends ApiView {
  /** @param {any} api @param {import("./monitor").PendingPorts | null} [pending] the ports kept in Monitor */
  constructor(api, pending = null) { super(api); this.pending = pending; }
  async load() {
    // the ports a protocol's row names: where it listens now or a row holds it (protocolPorts)
    const [answer, running, saved] = await Promise.all([this.api.get("protocols"), this.api.get("running").catch(() => ({ runs: [] })),
                                                        this.api.get("saved").catch(() => ({ saved: [] }))]);
    const runs = running.runs || [], savedRuns = (saved.saved || []).filter(f => f.kind === "run");
    const kept = this.pending ? this.pending.list() : [];
    const protocols = answer.protocols || [];
    const add = new Item("Add protocol (.hexpat or .ksy)…", { context: "add-protocol", icon: "add",
                                                               command: { command: "sirr.addProtocol", title: "Add a protocol" } });
    // With no protocol, the view's welcome text (viewsWelcome) asks for one.
    vscode.commands.executeCommand("setContext", "sirr.noProtocols", !protocols.length);
    if (!protocols.length) return [];
    return [...protocols.map(p => {
      const children = [];
      if (p.source_file) {
        children.push(new Item(path.basename(p.source_file), {
          description: "schema (read it; change the source and run sirr protocol add)", context: "schema", icon: /\.hexpat$/i.test(p.source_file) ? "sirr-hexpat" : "sirr-ksy",
          command: { command: "sirr.openSchema", title: "Open the schema", arguments: [{ data: { path: p.source_file, report: p.report } }] },
          data: { path: p.source_file, report: p.report } }));
      }
      if (p.report) {
        children.push(new Item(path.basename(p.report), {
          description: "conversion report", context: "report", icon: "notebook",
          command: { command: "sirr.openReport", title: "Open the report", arguments: [{ data: { path: p.report } }] },
          data: { path: p.report } }));
      }
      for (const rules of p.rules_files || []) {
        children.push(new Item(`${rules.name}.rules.ini`, {
          description: rules.name === p.name ? "default rules" : "", context: "rules", icon: "sirr-rules",
          command: { command: "sirr.openRules", title: "Open the rules file", arguments: [{ data: { path: rules.path, protocol: p.name, name: rules.name } }] },
          data: { path: rules.path, protocol: p.name, name: rules.name } }));
      }
      // D-38 point 3: a new rules file is in the protocol's menu, not a row here.
      const ports = protocolPorts(p.name, runs, savedRuns, kept);
      return new Item(p.name, {
        description: `${p.source} · ${p.parser}${ports.length ? ` · ports ${ports.join(", ")}` : ""}`,
        tooltip: `${p.folder}\nDrag onto Monitor or Send; right-click: Listen on a port, Send, a new rules file…`, context: "protocol", icon: "sirr-protocol", children, data: p });
    }), add];
  }
}

module.exports = { ProtocolsView };
