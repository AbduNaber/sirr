// @ts-check
/* Drag and drop between the trees: a protocol dragged from Protocols onto Monitor or Send. */
"use strict";

const vscode = require("vscode");

/* Our own type, not the tree's (application/vnd.code.tree.sirr.protocols), where VS Code puts
   its own data ({"id", "itemHandles"}). Under every type of dragMimeTypes VS Code also puts
   an empty placeholder ("") when the drag starts, and handleDrag's item comes after it, so
   dataTransfer.get() gives the placeholder: the drop reads every item of the type
   (namesOf). 0.23.0 read only the first item of the tree's type: a drop did nothing. */
const MIME = "application/vnd.sirr.protocol-names";

/** The Protocols view gives its protocol names. */
class ProtocolsDragController {
  constructor() { this.dragMimeTypes = [MIME]; this.dropMimeTypes = []; }
  handleDrag(source, dataTransfer) {
    const names = source.filter(item => item.contextValue === "protocol").map(item => item.data.name);
    if (names.length) dataTransfer.set(MIME, new vscode.DataTransferItem(JSON.stringify(names)));
  }
  handleDrop() { /* nothing is dropped here */ }
}

/** A view that takes protocols: onDrop(target item or undefined, names). */
class ProtocolsDropController {
  /** @param {(target: any, names: string[]) => Promise<void>} onDrop */
  constructor(onDrop) { this.dragMimeTypes = []; this.dropMimeTypes = [MIME]; this.onDrop = onDrop; }
  handleDrag() { /* nothing is dragged from here */ }
  async handleDrop(target, dataTransfer) {
    const items = [];
    dataTransfer.forEach((item, mime) => { if (mime === MIME) items.push(item); });
    if (!items.length) return;
    const names = await namesOf(items);
    if (names.length) await this.onDrop(target, names);
    else vscode.window.showWarningMessage("SIRR: drag a protocol from the Protocols view (the protocol's own row).");
  }
}

/** The protocol names in the first item that holds a JSON list of them; [] when none does. */
async function namesOf(items) {
  for (const item of items) {
    let names = null;
    try { names = JSON.parse(await item.asString()); } catch (error) { /* the empty placeholder */ }
    if (Array.isArray(names) && names.length) return names.map(String);
  }
  return [];
}

module.exports = { MIME, ProtocolsDragController, ProtocolsDropController, namesOf };
