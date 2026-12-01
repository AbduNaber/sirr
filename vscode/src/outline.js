// @ts-check
/* Outlines of a protocol's files: `.hexpat`, `.ksy` and `*.rules.ini`. The
   symbols come from SIRR (`POST /api/outline` with the editor's text: the converter's own
   parser for a .hexpat, the YAML nodes of a .ksy, a rules file's fields with their gaps).
   They feed the SIRR Details Outline view and VS Code's own Outline and breadcrumbs (a
   DocumentSymbolProvider). Without the server, a rules file and a .ksy get the line-based
   outline of views/details.js; a .hexpat none. */
"use strict";

const vscode = require("vscode");

const SUFFIXES = [".hexpat", ".ksy", ".rules.ini"];
const SELECTOR = [{ scheme: "file", pattern: "**/*.{hexpat,ksy}" }, { scheme: "file", pattern: "**/*.rules.ini" },
                  { scheme: "untitled", pattern: "**/*.{hexpat,ksy}" }];

/** The file has an outline here. */
function outlined(fileName) {
  const name = String(fileName).toLowerCase();
  return SUFFIXES.some(suffix => name.endsWith(suffix));
}

/** The codicon and its colour for a symbol of the answer (kind, state). Pure. */
function iconOf(kind, state) {
  if (state === "unsupported") return { id: "error", color: "errorForeground" };
  if (state === "gap" && kind === "gap") return { id: "warning", color: "editorWarning.foreground" };
  const icons = { struct: "symbol-structure", bitfield: "symbol-structure", enum: "symbol-enum",
                  "enum-member": "symbol-enum-member", field: "symbol-field", padding: "symbol-null",
                  root: "symbol-variable", meta: "symbol-namespace", seq: "symbol-array", instances: "symbol-namespace",
                  instance: "symbol-property", type: "symbol-class", "rules-field": "symbol-field",
                  rule: "symbol-property" };
  return { id: icons[kind] || "symbol-misc", color: state === "gap" ? "editorWarning.foreground" : null };
}

/** vscode.SymbolKind's name for a symbol's kind. Pure. */
function symbolKindName(kind) {
  return ({ struct: "Struct", bitfield: "Struct", enum: "Enum", "enum-member": "EnumMember", field: "Field",
            padding: "Null", unsupported: "Null", root: "Variable", meta: "Namespace", seq: "Array",
            instances: "Namespace", instance: "Property", type: "Class", "rules-field": "Field", rule: "Property",
            gap: "Event" })[kind] || "Field";
}

/** The answer's symbols with 0-based lines, each symbol's range grown to hold its children
    and kept inside the document (`lineCount`). Pure. */
function normalize(symbols, lineCount) {
  const last = Math.max(0, (lineCount || 1) - 1);
  const walk = symbol => {
    const children = (symbol.children || []).map(walk);
    const line = Math.min(last, Math.max(0, (Number(symbol.line) || 1) - 1));
    let end = Math.min(last, Math.max(line, (Number(symbol.end) || Number(symbol.line) || 1) - 1));
    for (const child of children) end = Math.max(end, child.end);
    return { name: String(symbol.name || "?"), detail: String(symbol.detail || ""), kind: String(symbol.kind || ""),
             state: symbol.state || null, line, end, children };
  };
  return (symbols || []).map(walk);
}

/** The line-based outline of views/details.js in the answer's shape (no server). Pure. */
function fromLocal(entries) {
  return (entries || []).map(entry => ({
    name: entry.label, detail: entry.detail || "", kind: entry.icon === "symbol-class" ? "type" : "field",
    line: entry.line + 1, end: entry.line + 1, state: null, children: fromLocal(entry.children) }));
}

/** The outline answers of the open documents, one request per document version. */
class OutlineSource {
  /** @param {(text: string, fileName: string) => any[] | null} local the outline without the server */
  constructor(local) {
    /** @type {import("./api").Api | null} */
    this.api = null;
    this.local = local;
    /** @type {Map<string, {version: number, answer: Promise<any>}>} */
    this.cache = new Map();
    this._emitter = new vscode.EventEmitter();
    /** Fires when the server becomes reachable: every outline can be asked again. */
    this.onDidChange = this._emitter.event;
  }

  /** @param {import("./api").Api} api */
  attach(api) { this.api = api; this.cache.clear(); this._emitter.fire(undefined); }

  /** { kind, symbols (0-based, normalized), problems } for a document; null when it has no outline. */
  get(document) {
    if (!document || !outlined(document.fileName)) return Promise.resolve(null);
    const key = document.uri.toString();
    const cached = this.cache.get(key);
    if (cached && cached.version === document.version && this.api) return cached.answer;
    const answer = this.fetch(document);
    if (this.api) this.cache.set(key, { version: document.version, answer });
    return answer;
  }

  async fetch(document) {
    const lineCount = document.lineCount;
    if (this.api) {
      try {
        const answer = await this.api.post("outline", { path: document.fileName, text: document.getText() });
        return { kind: answer.kind, symbols: normalize(answer.symbols, lineCount), problems: answer.problems || [],
                 fromServer: true };
      } catch (error) { /* the server is gone or refuses: the local outline below */ }
    }
    const local = this.local(document.getText(), document.fileName);
    return local ? { kind: "local", symbols: normalize(fromLocal(local), lineCount), problems: [], fromServer: false } : null;
  }

  forget(document) { this.cache.delete(document.uri.toString()); }
}

/** VS Code's Outline and breadcrumbs for the three kinds of file. */
class SymbolProvider {
  /** @param {OutlineSource} source */
  constructor(source) { this.source = source; }

  /** @param {vscode.TextDocument} document */
  async provideDocumentSymbols(document) {
    const answer = await this.source.get(document);
    if (!answer) return [];
    const toSymbol = symbol => {
      const endText = document.lineAt(symbol.end).text;
      const range = new vscode.Range(symbol.line, 0, symbol.end, endText.length);
      const selection = new vscode.Range(symbol.line, 0, symbol.line, document.lineAt(symbol.line).text.length);
      const item = new vscode.DocumentSymbol(symbol.name, symbol.detail, vscode.SymbolKind[symbolKindName(symbol.kind)],
                                             range, selection);
      item.children = symbol.children.map(toSymbol);
      return item;
    };
    return answer.symbols.map(toSymbol);
  }
}

/** Register the provider; the source's answers are asked again when the server comes. */
function registerSymbols(context, source) {
  const provider = new SymbolProvider(source);
  context.subscriptions.push(vscode.languages.registerDocumentSymbolProvider(SELECTOR, provider,
                                                                             { label: "SIRR" }));
  context.subscriptions.push(vscode.workspace.onDidCloseTextDocument(document => source.forget(document)));
  return provider;
}

module.exports = { OutlineSource, SymbolProvider, registerSymbols, outlined, iconOf, symbolKindName, normalize,
                   fromLocal, SELECTOR };
