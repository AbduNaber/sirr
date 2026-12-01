// @ts-check
/* A tree whose rows come from one fetch of the control API; refresh() redraws it. */
"use strict";

const vscode = require("vscode");
const icons = require("../icons");

/** A row's icon: SIRR's own "sirr-NAME" ({light, dark} files of media/icons/), a UI
    icon named as the codicon it replaces (media/icons/ui/, D-44), or else the codicon. */
function iconOf(icon) {
  const root = vscode.Uri.file(require("path").join(__dirname, "..", ".."));
  const own = icons.ownIcon(icon);
  if (own) return icons.iconUris(vscode, root, own);
  return icons.uiIconUris(vscode, root, icon) || new vscode.ThemeIcon(icon);
}

class Item extends vscode.TreeItem {
  /** @param {string} label @param {object} [options] */
  constructor(label, options = {}) {
    // Only a row with children is collapsible (an empty list is no children: no chevron).
    super(label, options.children && options.children.length ? vscode.TreeItemCollapsibleState.Expanded : vscode.TreeItemCollapsibleState.None);
    if (options.description) this.description = options.description;
    if (options.tooltip) this.tooltip = options.tooltip;
    if (options.context) this.contextValue = options.context;
    if (options.icon) this.iconPath = iconOf(options.icon);
    if (options.command) this.command = options.command;
    /** @type {Item[]} */
    this.children = options.children || [];
    /** The API row behind the item, for the commands. */
    this.data = options.data || null;
  }
}

/** The ids of the rows (D-49): as VS Code makes a row's handle without one (the parent's, the
    place and the label), with the tree's generation first, so that Expand All gives new ids. */
function withIds(rows, parent) {
  rows.forEach((row, index) => {
    const label = typeof row.label === "string" ? row.label : row.label && row.label.label || "";
    row.id = `${parent}/${index}:${label}`;
    withIds(row.children || [], row.id);
  });
}

class ApiView {
  constructor(api) {
    this.api = api;
    this._emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this._emitter.event;
    /** @type {Item[] | null} */
    this.rows = null;
    /** D-49: Expand All makes every row new to VS Code (a new id), and a new row with children
        comes expanded; VS Code has no "expand all" of a tree of its own. */
    this.generation = 0;
  }
  refresh() { this.rows = null; this._emitter.fire(undefined); }
  /** Expand All (D-49): every row of the tree comes expanded. */
  expandAll() { this.generation += 1; this.refresh(); }
  getTreeItem(item) { return item; }
  async getChildren(item) {
    if (item) return item.children;
    if (this.rows === null) {
      try { this.rows = await this.load(); }
      catch (error) { this.rows = [new Item("SIRR server not reachable", { description: String(error.message || error), icon: "warning" })]; }
      withIds(this.rows, String(this.generation));
    }
    return this.rows;
  }
  /** @returns {Promise<Item[]>} */
  async load() { return []; }
}

module.exports = { Item, ApiView, withIds };
