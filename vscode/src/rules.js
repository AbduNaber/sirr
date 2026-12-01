// @ts-check
/* Problems from SIRR: a saved rules file is checked with `sirr rules check --json`; a
   protocol's .hexpat gets the converter report's unsupported lines. The rules preview's
   tables come from here too (`--table --json`, `--stdin` for unsaved text). */
"use strict";

const vscode = require("vscode");
const fs = require("fs");
const path = require("path");
const { execFile } = require("child_process");
const { locateProblem } = require("./language");
const { isRulesDocument } = require("./helpers");

class RulesChecker {
  /** @param {import("./api").Api} api @param {{python: string, env: object}} tools @param {vscode.OutputChannel} output */
  constructor(api, tools, output) {
    this.api = api;
    this.tools = tools;
    this.output = output;
    this.diagnostics = vscode.languages.createDiagnosticCollection("sirr");
  }

  dispose() { this.diagnostics.dispose(); }

  /** A document was saved: when it is a rules file of a protocol, check it. */
  async onSaved(document) {
    if (!isRulesDocument(document)) return;
    const found = await this.rulesFileOf(document.fileName);
    if (!found) return;
    await this.check(found.protocol, found.name, document.uri);
  }

  /** The protocol and rules name a path belongs to, from /api/protocols; null when none. */
  async rulesFileOf(fileName) {
    let protocols;
    try { protocols = (await this.api.get("protocols")).protocols || []; } catch (error) { return null; }
    return findRulesFile(protocols, fileName);
  }

  /** `sirr rules check PROTOCOL --rules NAME --json` → Problems on the file. */
  check(protocol, name, uri) {
    const args = ["rules", "check", protocol, ...(name !== protocol ? ["--rules", name] : []), "--json"];
    this.output.appendLine(`sirr ${args.join(" ")}`);
    return new Promise(resolve => {
      execFile(this.tools.python, ["-m", "sirr", ...args], { env: this.tools.env, timeout: 30000 }, (error, stdout, stderr) => {
        const result = parseCheck(String(stdout), String(stderr), error ? error.message : "");
        // The squiggle under the word that is wrong, when the rule's lines show it.
        const open = vscode.workspace.textDocuments.find(d => d.uri.toString() === uri.toString());
        const lines = open ? open.getText().split(/\r?\n/) : null;
        this.diagnostics.set(uri, result.problems.map(problem => {
          const line = Math.max(0, (problem.line || 1) - 1);
          const at = lines && line < lines.length ? locateProblem(lines, line, problem.message) : { line, start: 0, end: 1000 };
          const diagnostic = new vscode.Diagnostic(new vscode.Range(at.line, at.start, at.line, Math.max(at.end, at.start + 1)), problem.message,
            severityOf(problem.severity));
          diagnostic.source = "sirr";
          return diagnostic;
        }));
        this.output.appendLine(result.ok ? `# OK: ${result.rules} rules active` : `# ${result.problems.length} problem(s)`);
        resolve(result);
      });
    });
  }

  /** The decision tables for the rules preview: `sirr rules check PROTOCOL [--rules NAME]
      --table --json`, of the file, or of `text` (an editor's unsaved text, `--stdin`). Not
      written to the Output channel: the preview runs it after every pause in typing. */
  tables(protocol, name, text) {
    const args = ["rules", "check", protocol, ...(name !== protocol ? ["--rules", name] : []), "--table", "--json",
                  ...(text !== null && text !== undefined ? ["--stdin"] : [])];
    return new Promise(resolve => {
      const child = execFile(this.tools.python, ["-m", "sirr", ...args], { env: this.tools.env, timeout: 30000, maxBuffer: 16 * 1024 * 1024 },
        (error, stdout, stderr) => resolve(parseTables(String(stdout), String(stderr), error ? error.message : "")));
      if (child.stdin) {
        child.stdin.on("error", () => { /* the process ended before it read everything */ });
        child.stdin.end(text !== null && text !== undefined ? text : "", "utf8");
      }
    });
  }

  /** The converter report's unsupported findings as Problems on the .hexpat. */
  reportProblems(hexpatUri, reportPath) {
    let text;
    try { text = fs.readFileSync(reportPath, "utf-8"); } catch (error) { return 0; }
    const findings = parseReport(text);
    this.diagnostics.set(hexpatUri, findings.map(f => {
      const line = Math.max(0, f.line - 1), column = Math.max(0, f.column - 1);
      const diagnostic = new vscode.Diagnostic(new vscode.Range(line, column, line, 1000), `${f.construct}: ${f.message}`,
                                               vscode.DiagnosticSeverity.Warning);
      diagnostic.source = "sirr (hexpat2ksy)";
      return diagnostic;
    }));
    return findings.length;
  }
}

/** SIRR's severity as VS Code's: a note ("info": a gap, a duplicate, a rule that narrows
    another) is Information, not Error (0.23.2: notes were red errors in Problems). */
function severityOf(severity) {
  const S = vscode.DiagnosticSeverity;
  return severity === "warning" ? S.Warning : severity === "info" || severity === "note" ? S.Information : S.Error;
}

/** The JSON of `sirr rules check --json`; any other output becomes one problem at line 1. */
function parseCheck(stdout, stderr, errorText) {
  try {
    const answer = JSON.parse(stdout);
    if (answer && Array.isArray(answer.problems)) {
      return { ok: Boolean(answer.ok), rules: answer.rules || 0,
               problems: answer.problems.map(p => ({ line: Number(p.line) || 1, message: String(p.message), severity: p.severity || "error" })) };
    }
  } catch (error) { /* not JSON */ }
  const message = (stderr || stdout || errorText || "sirr rules check failed").trim();
  return { ok: false, rules: 0, problems: [{ line: 1, message, severity: "error" }] };
}

/** The JSON of `sirr rules check --table --json` as the preview shows it; any other output
    becomes `error` (the text the command printed). Pure. */
function parseTables(stdout, stderr, errorText) {
  try {
    const answer = JSON.parse(stdout);
    if (answer && Array.isArray(answer.problems)) {
      return { ok: Boolean(answer.ok), rules: answer.rules || 0, problems: answer.problems,
               tables: Array.isArray(answer.tables) ? answer.tables : null, error: null };
    }
  } catch (error) { /* not JSON */ }
  const message = (stderr || stdout || errorText || "sirr rules check failed").trim().split(/\r?\n/).slice(-3).join(" ");
  return { ok: false, rules: 0, problems: [], tables: null, error: message };
}

/** The findings table of a conversion report; only the unsupported rows. */
function parseReport(text) {
  const rows = [];
  const row = /^\|\s*(\d+|-)\s*\|\s*(\d+|-)\s*\|\s*unsupported\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*$/;
  for (const line of text.split("\n")) {
    const match = row.exec(line);
    if (match) rows.push({ line: Number(match[1]) || 1, column: Number(match[2]) || 1,
                           construct: unescapeCell(match[3]), message: unescapeCell(match[4]) });
  }
  return rows;
}
function unescapeCell(cell) { return cell.replace(/\\\|/g, "|").replace(/^`|`$/g, ""); }

/** Whether two file paths name the same file. On Windows the case does not count and VS Code
    gives the drive letter in lower case (c:\…) where SIRR gives it in upper case (C:\…). */
function samePath(a, b, platform = process.platform) {
  const norm = p => {
    const resolved = platform === "win32" ? path.win32.resolve(p) : path.resolve(p);
    return platform === "win32" ? resolved.toLowerCase() : resolved;
  };
  return norm(a) === norm(b);
}

/** The protocol and rules name of `fileName` among `/api/protocols`' answer; null when none. */
function findRulesFile(protocols, fileName, platform = process.platform) {
  for (const protocol of protocols) {
    for (const rules of protocol.rules_files || []) {
      if (samePath(rules.path, fileName, platform)) return { protocol: protocol.name, name: rules.name };
    }
  }
  return null;
}

module.exports = { RulesChecker, parseCheck, parseTables, parseReport, samePath, findRulesFile, severityOf };
