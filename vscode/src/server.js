// @ts-check
/* The SIRR server the extension starts: `python -m sirr report --serve` prints one JSON line
   (url, port, token) and serves until its standard input closes (D-30 rule 3). */
"use strict";

const { spawn, execFile } = require("child_process");
const fs = require("fs");
const path = require("path");
const readline = require("readline");

/** Where the Windows user package (install.cmd) puts SIRR's own Python. */
function windowsPackagePython(env = process.env) {
  return env.LOCALAPPDATA ? path.join(env.LOCALAPPDATA, "Programs", "SIRR", "python", "python.exe") : "";
}

/** The Python that runs SIRR: the setting; else, on Windows, the Python of the Windows user
    package when it is installed (its usual place); else python on Windows and python3
    elsewhere, from PATH. */
function pythonCommand(setting, env = process.env, exists = fs.existsSync) {
  const chosen = String(setting || "").trim();
  if (chosen) return chosen;
  if (process.platform === "win32") {
    const packaged = windowsPackagePython(env);
    if (packaged && exists(packaged)) return packaged;
    return "python";
  }
  return "python3";
}

/** What to tell the user when the Python found cannot run SIRR. */
function notFoundHint(python, env = process.env) {
  const packaged = process.platform === "win32" ? windowsPackagePython(env) : "";
  return `Set the setting sirr.python to the python.exe that runs SIRR` +
    (packaged ? ` (for the Windows package: ${packaged})` : ` (the Python of SIRR's venv)`) +
    `, then reload the window. Now it is "${python}".`;
}

/** `sirr --version`: { version } or { error }. */
function checkVersion(python, env) {
  return new Promise(resolve => {
    execFile(python, ["-m", "sirr", "--version"], { env, timeout: 15000 }, (error, stdout, stderr) => {
      if (error) {
        resolve({ error: `cannot run ${python} -m sirr --version: ${String(stderr || error.message).trim()}` });
        return;
      }
      const match = /sirr\s+(\d+\.\d+\.\d+)/.exec(String(stdout));
      resolve(match ? { version: match[1] } : { error: `unexpected answer to --version: ${String(stdout).trim()}` });
    });
  });
}

class SirrServer {
  /** @param {string} python @param {NodeJS.ProcessEnv} env @param {{appendLine: (line: string) => void}} output */
  constructor(python, env, output) {
    this.python = python;
    this.env = env;
    this.output = output;
    /** @type {import("child_process").ChildProcess | null} */
    this.child = null;
    this.info = null;
  }

  /** Start the server; resolves with { url, port, token } from its first line. */
  start() {
    return new Promise((resolve, reject) => {
      const child = spawn(this.python, ["-m", "sirr", "report", "--serve"], { env: this.env, stdio: ["pipe", "pipe", "pipe"] });
      this.child = child;
      let settled = false;
      const lines = readline.createInterface({ input: child.stdout });
      lines.on("line", line => {
        if (settled) { this.output.appendLine(line); return; }
        try {
          const info = JSON.parse(line);
          if (!info.url || !info.token) throw new Error("no url or token");
          settled = true;
          this.info = info;
          resolve(info);
        } catch (error) {
          this.output.appendLine(line);
        }
      });
      child.stderr.on("data", data => this.output.appendLine(String(data).trimEnd()));
      child.on("error", error => { if (!settled) { settled = true; reject(new Error(`cannot start ${this.python}: ${error.message}`)); } });
      child.on("exit", code => {
        this.output.appendLine(`# sirr report --serve ended (code ${code})`);
        if (!settled) { settled = true; reject(new Error(`sirr report --serve ended with code ${code} before it listened; see the SIRR output`)); }
        this.child = null;
      });
    });
  }

  /** End the server: closing its standard input is how it stops (D-30 rule 3). */
  stop() {
    const child = this.child;
    if (!child) return;
    try { child.stdin.end(); } catch (error) { /* already gone */ }
    setTimeout(() => { if (this.child === child) { try { child.kill(); } catch (error) { /* gone */ } } }, 3000);
  }
}

module.exports = { SirrServer, checkVersion, pythonCommand, notFoundHint, windowsPackagePython };
