// @ts-check
/* A form in an editor tab: a WebviewPanel whose page comes from src/forms.js.
   The page sends its values ("change") and its buttons ("act"); the extension answers by
   replacing parts of the page (the command line, an error, the preview), never the page,
   so that what is typed and the focus stay. */
"use strict";

const vscode = require("vscode");
const path = require("path");
const { iconUris } = require("./icons");

function nonce() { return Math.random().toString(36).slice(2) + Date.now().toString(36); }

class FormPanel {
  /**
   * @param {string} viewType @param {string} title
   * @param {(nonce: string) => string} html the whole page
   * @param {{onChange?: (values: any, form: FormPanel) => any, onAct?: (act: string, arg: string, values: any, form: FormPanel) => any,
   *          onDispose?: () => void}} handlers
   * @param {{column?: vscode.ViewColumn, retain?: boolean, icon?: string}} [options] `icon`: one of SIRR's own icons (src/icons.js)
   */
  constructor(viewType, title, html, handlers, options = {}) {
    this.panel = vscode.window.createWebviewPanel(viewType, title, options.column || vscode.ViewColumn.Active,
                                                  { enableScripts: true, retainContextWhenHidden: Boolean(options.retain) });
    if (options.icon) this.panel.iconPath = iconUris(vscode, vscode.Uri.file(path.join(__dirname, "..")), options.icon);
    this.disposed = false;
    this.panel.webview.html = html(nonce());
    this.panel.webview.onDidReceiveMessage(async message => {
      if (!message || this.disposed) return;
      try {
        if (message.type === "change" && handlers.onChange) await handlers.onChange(message.values || {}, this);
        if (message.type === "act" && handlers.onAct) await handlers.onAct(String(message.act), String(message.arg || ""), message.values || {}, this);
      } catch (error) {
        this.error(String(error && error.message || error));
      }
    });
    this.panel.onDidDispose(() => { this.disposed = true; if (handlers.onDispose) handlers.onDispose(); });
  }
  /** Replace parts of the page: {element id: html}. */
  replace(parts) { if (!this.disposed) this.panel.webview.postMessage({ type: "replace", parts }); }
  error(text) { this.replace({ error: String(text || "").replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c])) }); }
  focus(id) { if (!this.disposed) this.panel.webview.postMessage({ type: "focus", id }); }
  set title(text) { if (!this.disposed) this.panel.title = text; }
  reveal() { if (!this.disposed) this.panel.reveal(); }
  dispose() { if (!this.disposed) this.panel.dispose(); }
}

/**
 * A dialog: a small form in a tab of its own. `submit(values)` does the work and answers an
 * error text (the dialog stays, the error shown) or nothing (the dialog closes). `parts(values)`
 * gives the parts to refresh after an edit (the command line). `browse` handles a Browse… button.
 * `acts`: the other buttons of the page, {act: (arg, values) => parts to refresh}
 * (✕ of a protocol in the listen form).
 * @returns {FormPanel}
 */
function showDialog(title, html, { parts, submit, browse, acts }) {
  let busy = false;
  return new FormPanel("sirr.dialog", title, html, {
    onChange: (values, form) => { if (parts) form.replace(parts(values)); },
    onAct: async (act, arg, values, form) => {
      if (act === "cancel") { form.dispose(); return; }
      if (act === "browse" && browse) { await browse(values, form); return; }
      if (acts && Object.prototype.hasOwnProperty.call(acts, act)) { form.replace(await acts[act](arg, values)); return; }
      if (act !== "ok" || busy) return;
      busy = true;
      try {
        const problem = await submit(values, form);
        if (problem) form.error(problem); else form.dispose();
      } finally { busy = false; }
    },
  });
}

module.exports = { FormPanel, showDialog, nonce };
