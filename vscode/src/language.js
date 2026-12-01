// @ts-check
/* Language support for rules files (D-34): hover (a field's type and values from
   the protocol's schema, /api/schema), completion (field paths, enum values, the keys of a
   rule), a Quick Fix for "did you mean …?", and a CodeLens on each rule with its warnings in
   the protocol's latest session (a click opens the session with only those messages).
   The problems themselves come from `sirr rules check --json` (src/rules.js). */
"use strict";

const vscode = require("vscode");
const { sessionTitle, sectionHeader, ruleSection, RULES_SELECTOR } = require("./helpers");  // D-38: "meter@5005 · Nov 24 14:29"; headers

const PATH = /[A-Za-z_][A-Za-z0-9_]*(?:\[(?:\d+|\*)\])*(?:\.[A-Za-z_][A-Za-z0-9_]*(?:\[(?:\d+|\*)\])*)*/g;
const KEYS = [["min", "the lowest value allowed"], ["max", "the highest value allowed"], ["expected", "the values allowed, separated by commas"],
              ["never_decreases", "true: the value never goes down from one message to the next"], ["when", "a condition: the rule applies only when it is true"]];

/* ---------------------------------------------------------------- pure ---- */

const generic = path => String(path).replace(/\[\d+\]/g, "[*]");

/** The section a line belongs to: the header's line number and its field path, or null. */
function sectionAt(lines, line) {
  for (let i = Math.min(line, lines.length - 1); i >= 0; i--) {
    const h = ruleSection(lines[i]);  // A path with indexes ([*], [2]) too
    if (h) return { line: i, path: h.path, label: h.label || "" };
  }
  return null;
}
/** The lines of a section: from its header to the line before the next header. */
function sectionLines(lines, header) {
  let end = header + 1;
  while (end < lines.length && !/^\s*\[/.test(lines[end])) end++;
  return [header, end];
}
function editDistance(a, b) {
  const d = Array.from({ length: a.length + 1 }, (_, i) => [i]);
  for (let j = 1; j <= b.length; j++) d[0][j] = j;
  for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++)
    d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
  return d[a.length][b.length];
}
/** Where a problem of `sirr rules check` is in the text, and its fix: for "when: X: …" the
    text X; for "(did you mean Y?)" the word most like Y in the rule's lines. */
function locateProblem(lines, line, message) {
  const section = sectionAt(lines, line);
  const [from, to] = section ? sectionLines(lines, section.line) : [line, line + 1];
  const close = /\(did you mean ([^?)]+)\?\)/.exec(message);
  const when = /^when: (\S+?): /.exec(message);
  const quoted = /^when: \S+?: '([^']+)' is not a value/.exec(message);
  const target = quoted ? quoted[1] : when ? when[1] : null;
  let best = null;
  for (let i = from; i < Math.min(to, lines.length); i++) {
    // the words that can be wrong: a header's path, or what follows "=" (comments and labels out)
    const header = sectionHeader(lines[i]);
    const value = /^(\s*[a-z_]+\s*=)([^;#]*)/.exec(lines[i]);
    const text = header ? " ".repeat(header.start) + header.path : value ? " ".repeat(value[1].length) + value[2] : "";
    for (const m of text.matchAll(new RegExp(PATH.source, "g"))) {
      const word = m[0];
      if (KEYS.some(([k]) => k === word) || /^(and|or|not|in|true|false)$/.test(word)) continue;
      const score = target ? (word === target ? 0 : Infinity) : close ? (word === close[1] ? Infinity : editDistance(word, close[1])) : Infinity;
      if (score < (best ? best.score : Infinity)) best = { line: i, start: m.index, end: m.index + word.length, word, score };
    }
  }
  if (!best && section && !close) return { line: section.line, start: 0, end: lines[section.line].length, replacement: null };
  if (!best) return { line, start: 0, end: (lines[line] || "").length, replacement: null };
  return { line: best.line, start: best.start, end: best.end, replacement: close ? close[1] : null };
}
/** What the cursor is in: a header ("path"), a condition ("when": a path, or a value after
    ==, != or in (…)), a rule's key ("key"), or nothing. */
function completionContext(lines, line, character) {
  const text = (lines[line] || "").slice(0, character);
  const header = sectionHeader(text);  // in a header's path, an index perhaps not closed yet
  if (header && !header.closed && header.label === null && /^(\[[^\]]*)?$/.test(header.rest)) return { kind: "path" };
  const when = /^\s*when\s*=\s*(.*)$/.exec(text);
  if (when) {
    const value = /([A-Za-z_][\w.\[\]*]*)\s*(?:==|!=|\bin\s*\()\s*(?:[A-Za-z_0-9]+\s*,\s*)*[A-Za-z_0-9]*$/.exec(when[1]);
    return value ? { kind: "value", path: value[1] } : { kind: "path" };
  }
  if (/^\s*[a-z_]*$/.test(text) && sectionAt(lines, line)) return { kind: "key" };
  return { kind: null };
}
/** The warnings of a section of a rules file among a session's rule hits (the
    "fields" of /api/rule-hits count every rule by section: its field with [*] for each index, and
    its condition or null). Pure. */
function ruleCount(fields, path, when) {
  const field = generic(path);
  return (fields || []).filter(f => generic(f.field) === field && (when ? f.when === when : f.when === null || f.when === undefined))
    .reduce((sum, f) => sum + f.count, 0);
}

/** Whether a section of a rules file is one the session did not check: /api/rule-hits's
    "unchecked" lists the sections of the current rules file that are newer than the session,
    named as the items of its "fields" (field with [*], condition or null). Pure. */
function isUnchecked(unchecked, path, when) {
  const field = generic(path);
  return (unchecked || []).some(u => u && generic(u.field) === field && (when ? u.when === when : u.when === null || u.when === undefined));
}
/** The CodeLens above a section: {title, count}: "3 warnings in demo@5005 · Dec 1 06:56", "no
    warnings in …", or for a section the session did not check "not checked in …: the rule is
    newer than this session" (count 0). `title`: the session's title. Pure. */
function sectionLens(fields, unchecked, path, when, title) {
  if (isUnchecked(unchecked, path, when)) return { title: `not checked in ${title}: the rule is newer than this session`, count: 0 };
  const count = ruleCount(fields, path, when);
  return { title: count ? `${count.toLocaleString("en-US")} warning${count === 1 ? "" : "s"} in ${title}` : `no warnings in ${title}`, count };
}

/** The text of a field's gaps for its CodeLens: "⚠ 3 gaps, not checked: status.mode == idle;
    status.mode == standby; status.mode == fault"; null when it has none. Pure. */
function gapText(table) {
  const gaps = table.gaps || [], count = gaps.length + (table.gaps_more || 0);
  if (!count) return null;
  const shown = gaps.slice(0, 3).map(g => Object.entries(g).map(([k, v]) => `${k} ${v}`).join(", "));
  const rest = count - shown.length;
  return `⚠ ${count} gap${count === 1 ? "" : "s"}, not checked: ${shown.join("; ")}${rest > 0 ? `; and ${rest} more` : ""}`;
}
/* The menus of a session tab that open its rules file. */
/** The condition of a section (its `when =` line, without a comment), or null. */
function sectionWhen(lines, header) {
  const [, end] = sectionLines(lines, header);
  const whenLine = lines.slice(header + 1, end).find(l => /^\s*when\s*=/.test(l));
  return whenLine ? whenLine.replace(/^\s*when\s*=\s*/, "").replace(/\s*;.*$/, "").trim() : null;
}
/** Add a rule for FIELD…: the text added at the end of a rules file (a blank line, then the
    section of the field's path with [*] for each index; with a label "#2", "#3"… when the file
    has that section already: two sections of one name are not allowed) and the line of the
    cursor after it (the empty line below the header). `lines`: the file's lines. Pure. */
function newRuleSection(lines, path) {
  const field = generic(path);
  const used = new Set(lines.map(ruleSection).filter(Boolean).map(h => `${h.path}#${h.label || ""}`));
  let label = "";
  for (let k = 2; used.has(`${field}#${label}`); k++) label = String(k);
  const header = label ? `[${field} #${label}]` : `[${field}]`;
  const n = lines.length, last = n ? lines[n - 1] : "";
  let text = last !== "" ? "\n" : "";  // the last line ends first
  const before = last !== "" ? last : n >= 2 ? lines[n - 2] : "";
  if (before.trim() !== "") text += "\n";  // a blank line between sections
  text += `${header}\n`;
  return { text, header, line: Math.max(0, n - 1) + (text.match(/\n/g) || []).length };
}
/** Open the rule in the rules file (a rule hit): the line of the section of the hit's field
    (the same path, or the same with [*] for each index) and condition, as the CodeLens counts
    them; a section of the field with another condition when none has it; -1 when none. Pure. */
function findRuleSection(lines, field, when) {
  let best = -1, score = 0;
  for (let i = 0; i < lines.length; i++) {
    const head = ruleSection(lines[i]); if (!head) continue;
    const path = head.path;
    if (path !== field && generic(path) !== generic(field)) continue;
    const got = (sectionWhen(lines, i) || null) === (when || null) ? 2 : 1;
    const here = got * 2 + (path === field ? 1 : 0);
    if (here > score) { best = i; score = here; }
  }
  return best;
}
/** The condition of a rule hit: the warning's text ends with " (when ...)" (rule_section of
    src/sirr/report/queries.py); null without one. Pure. */
function whenOfHit(message) { const m = / \(when (.*)\)$/.exec(String(message || "")); return m ? m[1] : null; }

if (typeof module !== "undefined" && module.exports) Object.assign(module.exports, { sectionAt, locateProblem, completionContext, ruleCount, isUnchecked, sectionLens, editDistance, gapText,
  sectionWhen, newRuleSection, findRuleSection, whenOfHit });

/* --------------------------------------------------------------- vscode ---- */

/** The gap lenses: one above the first rule of each field with gaps; a click opens the
    rules preview, where its decision table shows them. */
function gapLenses(tables, document) {
  const lenses = [];
  for (const table of tables) {
    const title = gapText(table);
    const lines = (table.rows || []).map(r => Number(r.line)).filter(n => n > 0);
    if (!title || !lines.length) continue;
    const line = Math.min(...lines) - 1;
    lenses.push(new vscode.CodeLens(new vscode.Range(line, 0, line, 0),
      { title, tooltip: `No rule of ${table.field} applies to these values. Click: the decision table.`,
        command: "sirr.openRulesPreview", arguments: [document.uri] }));
  }
  return lenses;
}

class RulesLanguage {
  /** @param {vscode.ExtensionContext} context @param {import("./api").Api} api
      @param {import("./rules").RulesChecker} rules @param {import("./session").SessionTabs} sessions */
  constructor(context, api, rules, sessions) {
    this.api = api; this.rules = rules; this.sessions = sessions;
    /** @type {Map<string, {at: number, fields: any[]}>} */ this.schemas = new Map();
    /** @type {Map<string, {at: number, session: string | null, title: string, fields: any[], unchecked: any[]}>} */ this.latest = new Map();
    this.lensChange = new vscode.EventEmitter();
    const selector = RULES_SELECTOR;  // The language sirr-rules, and any *.rules.ini
    context.subscriptions.push(this.lensChange,
      vscode.languages.registerHoverProvider(selector, { provideHover: (d, p) => this.hover(d, p) }),
      vscode.languages.registerCompletionItemProvider(selector, { provideCompletionItems: (d, p) => this.complete(d, p) }, "[", ".", " ", "="),
      vscode.languages.registerCodeActionsProvider(selector, { provideCodeActions: (d, r, c) => this.fixes(d, c) }, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }),
      vscode.languages.registerCodeLensProvider(selector, { onDidChangeCodeLenses: this.lensChange.event, provideCodeLenses: d => this.lenses(d) }),
      vscode.commands.registerCommand("sirr.showRuleHits", (session, label, section) => this.showHits(session, label, section)));
  }

  async protocolOf(document) { const found = await this.rules.rulesFileOf(document.fileName); return found ? found.protocol : null; }

  async fields(protocol) {
    const known = this.schemas.get(protocol);
    if (known && Date.now() - known.at < 30000) return known.fields;
    let fields = [];
    try { fields = (await this.api.get("schema", { protocol })).fields || []; } catch (error) { /* no schema */ }
    this.schemas.set(protocol, { at: Date.now(), fields });
    return fields;
  }

  async hover(document, position) {
    const range = document.getWordRangeAtPosition(position, new RegExp(PATH.source));
    if (!range) return null;
    const protocol = await this.protocolOf(document); if (!protocol) return null;
    const word = document.getText(range);
    const field = (await this.fields(protocol)).find(f => f.path === generic(word) || f.path === word);
    if (!field) return null;
    const text = new vscode.MarkdownString();
    text.appendMarkdown(`**${field.path}** · ${field.describe}`);
    if (field.conditional) text.appendMarkdown("\n\nNot in every message (if, switch or repeat in the schema).");
    text.appendMarkdown(`\n\n_${protocol}.ksy_`);
    return new vscode.Hover(text, range);
  }

  async complete(document, position) {
    const protocol = await this.protocolOf(document); if (!protocol) return [];
    const lines = document.getText().split(/\r?\n/);
    const where = completionContext(lines, position.line, position.character);
    if (where.kind === "key") return KEYS.map(([k, d]) => { const item = new vscode.CompletionItem(k, vscode.CompletionItemKind.Property); item.detail = d; item.insertText = `${k} = `; return item; });
    const fields = await this.fields(protocol);
    if (where.kind === "value") {
      const field = fields.find(f => f.path === generic(where.path));
      if (!field) return [];
      if (field.kind === "boolean") return ["true", "false"].map(v => new vscode.CompletionItem(v, vscode.CompletionItemKind.Value));
      return (field.enum || []).map(([name, value]) => { const item = new vscode.CompletionItem(name, vscode.CompletionItemKind.EnumMember); item.detail = `${value}`; return item; });
    }
    if (where.kind === "path") {
      return fields.filter(f => f.kind !== "structure").map(f => {
        const item = new vscode.CompletionItem(f.path, f.kind === "enum" ? vscode.CompletionItemKind.Enum : vscode.CompletionItemKind.Field);
        item.detail = f.describe; return item;
      });
    }
    return [];
  }

  fixes(document, context) {
    const lines = document.getText().split(/\r?\n/);
    const actions = [];
    for (const diagnostic of context.diagnostics) {
      if (!String(diagnostic.source || "").startsWith("sirr")) continue;
      const at = locateProblem(lines, diagnostic.range.start.line, diagnostic.message);
      if (!at.replacement) continue;
      const action = new vscode.CodeAction(`Change '${lines[at.line].slice(at.start, at.end)}' to '${at.replacement}'`, vscode.CodeActionKind.QuickFix);
      action.edit = new vscode.WorkspaceEdit();
      action.edit.replace(document.uri, new vscode.Range(at.line, at.start, at.line, at.end), at.replacement);
      action.diagnostics = [diagnostic]; action.isPreferred = true;
      actions.push(action);
    }
    return actions;
  }

  /** The protocol's latest session and its rule hits, kept for 15 s. */
  async latestOf(protocol) {
    const known = this.latest.get(protocol);
    if (known && Date.now() - known.at < 15000) return known;
    let found = { at: Date.now(), session: null, title: "", fields: [], unchecked: [] };
    try {
      const configs = ((await this.api.get("list", { path: "" })).configs || []).filter(c => c.name.startsWith(`${protocol}@`));
      let best = null;
      for (const config of configs) {
        const sessions = (await this.api.get("list", { path: config.name })).sessions || [];
        if (sessions.length && (!best || sessions[0].name > best.name)) best = { run: config.name, name: sessions[0].name };
      }
      if (best) {
        const session = `${best.run}/${best.name}`;
        const hits = await this.api.get("rule-hits", { path: session });
        // unchecked: the sections the session did not check (newer than it); an older server does not say
        found = { at: Date.now(), session, title: sessionTitle(session), fields: hits.fields || [], unchecked: hits.unchecked || [] };
      }
    } catch (error) { /* the server is gone */ }
    this.latest.set(protocol, found);
    return found;
  }

  async lenses(document) {
    const found = await this.rules.rulesFileOf(document.fileName); if (!found) return [];
    const protocol = found.protocol;
    // "⚠ gap": above the first rule of a field whose rules leave
    // combinations of their condition fields unchecked, a line that names them.
    const lenses = gapLenses(await this.tablesOf(document, found), document);
    const latest = await this.latestOf(protocol);
    if (!latest.session) return lenses;
    const lines = document.getText().split(/\r?\n/);
    for (let i = 0; i < lines.length; i++) {
      const head = ruleSection(lines[i]);  // "[samples[*].value]" is samples[*].value
      if (!head) continue;
      const when = sectionWhen(lines, i);
      const { title, count } = sectionLens(latest.fields, latest.unchecked, head.path, when, latest.title);
      lenses.push(new vscode.CodeLens(new vscode.Range(i, 0, i, 0), count
        ? { title, command: "sirr.showRuleHits", arguments: [latest.session, `${head.path}${head.label ? " #" + head.label : ""}`, { field: generic(head.path), when }] }
        : { title, command: "" }));
    }
    return lenses;
  }

  /** The decision tables of the document's text (`sirr rules check --table --json --stdin`),
      kept per document version: VS Code asks for the lenses often. */
  async tablesOf(document, found) {
    const key = document.uri.toString(), known = this.tables && this.tables.get(key);
    if (known && known.version === document.version) return known.tables;
    const answer = await this.rules.tables(found.protocol, found.name, document.getText());
    const tables = answer.tables || [];
    (this.tables = this.tables || new Map()).set(key, { version: document.version, tables });
    return tables;
  }

  /** The session tab shows only the messages of a section of a rules file (all its rules). */
  showHits(session, label, section) {
    if (!session) return;
    this.sessions.open(session);
    this.sessions.tell(session, "rules", { label, field: section && section.field, when: section && section.when || "" });
  }

  /** Rules files changed or a session ended: the lenses again. */
  refresh() { this.latest.clear(); this.lensChange.fire(); }
}

if (typeof module !== "undefined" && module.exports) module.exports.RulesLanguage = RulesLanguage;
