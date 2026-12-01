// @ts-check
/* The harness of vscode/test-harness/index.html: draws a form of src/forms.js (global FORMS)
   in a frame, and plays the extension's part of the conversation with the same functions. */
/* global FORMS */
"use strict";

(function () {
  const F = /** @type {any} */ (window).FORMS || FORMS;
  const THEMES = {
    dark: {
      "editor-background": "#1e1e1e", "foreground": "#cccccc", "descriptionForeground": "#9d9d9d", "panel-border": "#80808059",
      "focusBorder": "#007fd4", "button-background": "#0e639c", "button-foreground": "#ffffff", "button-hoverBackground": "#1177bb",
      "button-secondaryBackground": "#3a3d41", "button-secondaryForeground": "#cccccc", "button-secondaryHoverBackground": "#45494e",
      "input-background": "#3c3c3c", "input-foreground": "#cccccc", "input-border": "#3c3c3c", "dropdown-background": "#3c3c3c",
      "dropdown-foreground": "#f0f0f0", "dropdown-border": "#3c3c3c", "textCodeBlock-background": "#0a0a0a66",
      "errorForeground": "#f48771", "editorWarning-foreground": "#cca700", "charts-green": "#89d185",
      "editorWidget-background": "#252526", "editorWidget-border": "#454545", "widget-shadow": "#0000005c",
      "list-hoverBackground": "#2a2d2e", "font-family": "-apple-system, 'Segoe UI', sans-serif", "font-size": "13px",
      "editor-font-family": "Menlo, Consolas, monospace", "editor-foreground": "#d4d4d4", "testing-iconPassed": "#73c991",
      "charts-yellow": "#cca700", "badge-background": "#4d4d4d", "badge-foreground": "#ffffff" },
    light: {
      "editor-background": "#ffffff", "foreground": "#616161", "descriptionForeground": "#717171", "panel-border": "#80808059",
      "focusBorder": "#0090f1", "button-background": "#007acc", "button-foreground": "#ffffff", "button-hoverBackground": "#0062a3",
      "button-secondaryBackground": "#5f6a79", "button-secondaryForeground": "#ffffff", "button-secondaryHoverBackground": "#4c5561",
      "input-background": "#ffffff", "input-foreground": "#616161", "input-border": "#cecece", "dropdown-background": "#ffffff",
      "dropdown-foreground": "#616161", "dropdown-border": "#cecece", "textCodeBlock-background": "#dcdcdc66",
      "errorForeground": "#a1260d", "editorWarning-foreground": "#bf8803", "charts-green": "#388a34",
      "editorWidget-background": "#f3f3f3", "editorWidget-border": "#c8c8c8", "widget-shadow": "#00000029",
      "list-hoverBackground": "#e8e8e8", "font-family": "-apple-system, 'Segoe UI', sans-serif", "font-size": "13px",
      "editor-font-family": "Menlo, Consolas, monospace", "editor-foreground": "#000000", "testing-iconPassed": "#388a34",
      "charts-yellow": "#bf8803", "badge-background": "#c4c4c4", "badge-foreground": "#333333" },
  };
  const PROTOCOLS = [{ name: "meter", rules: ["bench", "meter"] }, { name: "status", rules: ["status"] }, { name: "weather", rules: ["weather"] }];
  const FIELDS = ["msg_id", "counter", "status.state", "status.flag", "pump.mode", "tank.level", "items[*].kind", "items[*].value"];
  const RUNS = [{ port: 5006, protocol: "meter" }];  // 5005 does not listen: the form shows "Listen on udp/5005"
  const fakeRows = s => Array.from({ length: 8 }, (_, i) => {
    const n = i + 1, truncate = Number(s.truncate) && n % Number(s.truncate) === 0, invalid = !truncate && Number(s.invalid) && n % Number(s.invalid) === 0;
    const values = { msg_id: 3, counter: 1000 + n, "status.state": "OK", "status.flag": true, "pump.mode": s.wild ? ["OFF", "ON", "SERVICE"][n % 3] : "ON",
                     "tank.level": invalid ? 95 : 50 + (n % 4 === 0 ? 0.14 : 0), "items[0].kind": "TEMP", "items[0].value": 20 + n };
    for (const x of s.sets || []) if (x.f && x.v !== "") values[x.f.replace("[*]", "[0]")] = isNaN(Number(x.v)) ? x.v : Number(x.v);
    return truncate ? { number: n, kind: "truncated", note: `cut after 9 of 40 bytes`, values: {} }
      : { number: n, kind: invalid ? "invalid" : "valid", note: invalid ? "tank.level#on: 95 above max 80 (when pump.mode == ON)" : null, values };
  });

  /** The forms: each has its page and the extension's answers to its messages. */
  const send = { protocol: "meter", protocolNames: PROTOCOLS.map(p => p.name), sourceFile: "meter.hexpat", rulesFiles: ["bench", "meter"], rules: "meter", host: "127.0.0.1", port: "5005", rate: "10",
                 count: "", invalid: "0", truncate: "0", seed: "", wild: false, keep: false, sets: [{ f: "pump.mode", v: "ON" }],
                 fields: FIELDS, origin: "ad hoc", sending: null, error: "", preview: { rows: [], rules: ["tank.level#on", "status.flag#valid", "counter"] } };
  send.preview.rows = fakeRows(send);
  send.dest = F.destNote(send, RUNS);
  const listen = { protocols: PROTOCOLS, savedNames: ["lab", "lab-b"], chosen: ["meter"], rules: "", port: "5007", into: null, save: "", error: "" };
  // As src/commands.js nameDialog: the command line and the note follow the name.
  const nameParts = d => ({ cmd: F.esc(F.nameCommand(d)), note: F.esc(F.nameNote(d)) });
  const FORMS_SHOWN = {
    "Send panel": {
      page: nonce => F.sendForm(send, nonce),
      answer: (m, reply) => {
        Object.assign(send, F.mergeSendValues(send, m.values || {}));
        if (m.type === "act" && m.act === "setadd") send.sets = [...send.sets, { f: FIELDS[0], v: "" }];
        if (m.type === "act" && m.act === "setdel") send.sets = send.sets.filter((_, i) => i !== Number(m.arg));
        if (m.type === "act" && m.act === "start") { const p = F.sendProblem(send); if (p) { reply({ error: F.esc(p) }); return; } send.sending = { pid: 4242 }; }
        if (m.type === "act" && m.act === "listen") RUNS.push({ port: Number(m.arg), protocol: send.protocol });  // as sirr run would
        if (m.type === "act" && m.act === "stop") send.sending = null;
        if (m.type === "act" && m.act === "saveto") send.origin = { file: "bench", line: 2 };
        send.preview.rows = fakeRows(send);
        send.dest = F.destNote(send, RUNS);
        const parts = F.sendParts(send);
        if (m.type === "change") delete parts.setsBox;
        reply(parts);
      } },
    "Listen on a port": { page: nonce => F.listenForm(listen, nonce), answer: (m, reply) => {
      F.mergeListenValues(listen, m.values || {});  // Several protocols, ✕ removes one
      if (m.type === "act" && m.act === "remove") F.removeListenProtocol(listen, m.arg);
      if (m.type === "act" && m.act === "ok" && !F.isPort(listen.port)) { reply({ error: "Port: give a number between 1 and 65535." }); return; }
      reply(F.listenParts(listen));
    } },
    "Add a line to lab": { page: nonce => F.listenForm({ ...listen, into: "lab", port: "5008" }, nonce), answer: () => {} },
    "Send to": { page: nonce => F.sendToForm({ protocols: PROTOCOLS, protocol: "meter", host: "127.0.0.1", port: "" }, nonce),
                 answer: (m, reply) => reply(F.sendToParts({ protocols: PROTOCOLS, ...m.values })) },
    "Copy protocol": { page: nonce => F.nameForm({ kind: "copyProtocol", protocol: "meter", name: "meter-malformed" }, nonce),
                       answer: (m, reply) => reply({ cmd: F.esc(F.nameCommand({ kind: "copyProtocol", protocol: "meter", ...m.values })) }) },
    "New rules file": { page: nonce => F.nameForm({ kind: "newRules", protocol: "meter", rules: ["bench", "meter"], from: "meter", name: "malformed" }, nonce),
                        answer: (m, reply) => reply({ cmd: F.esc(F.nameCommand({ kind: "newRules", protocol: "meter", ...m.values })) }) },
    "Add a protocol": { page: nonce => F.nameForm({ kind: "addProtocol", file: "C:\\inbox\\gamma.hexpat", name: "gamma" }, nonce),
                        answer: (m, reply) => reply(nameParts({ kind: "addProtocol", ...m.values })) },
  };

  const query = new URLSearchParams(location.search);
  let theme = query.get("theme") || "light";
  let shown = query.get("form") || "Send panel";
  // ?sending=1: the send form while it sends (the pill and Stop sending); ?frame=1: the frame alone
  // (for a screenshot of the form: vscode/TESTING.md)
  if (query.get("sending")) send.sending = { pid: 4242, command: F.sendCommand(send), text: "● 1,240 sent · 10.0/s · 2 min 04 s" };
  if (query.get("frame")) document.body.classList.add("frame-only");
  const log = text => { const box = document.getElementById("log"); box.textContent = `${text}\n${box.textContent}`.slice(0, 20000); };
  const frame = /** @type {HTMLIFrameElement} */ (document.getElementById("frame"));

  function draw() {
    const nonce = "harness";
    const vars = Object.entries(THEMES[theme]).map(([k, v]) => `--vscode-${k}: ${v};`).join(" ");
    // As VS Code does: the theme's colors on the page, and the API of the webview.
    const stub = `<style>html { ${vars} color-scheme: ${theme}; }</style><script nonce="${nonce}">
      function acquireVsCodeApi() { return { postMessage: m => parent.postMessage({ harness: true, message: m }, "*"), getState() {}, setState() {} }; }
    <\/script>`;
    const html = FORMS_SHOWN[shown].page(nonce).replace("<head>", `<head>${stub}`);
    frame.srcdoc = html;
    for (const b of document.querySelectorAll("[data-theme]")) b.setAttribute("aria-pressed", String(b.getAttribute("data-theme") === theme));
    for (const b of document.querySelectorAll("[data-form]")) b.setAttribute("aria-pressed", String(b.getAttribute("data-form") === shown));
  }
  window.addEventListener("message", event => {
    if (!event.data || !event.data.harness) return;
    const m = event.data.message;
    log(JSON.stringify(m));
    if (m.type === "act" && (m.act === "cancel" || (m.act === "ok" && shown !== "Listen on a port"))) { log(`(the extension would ${m.act === "ok" ? "run it and close" : "close"} the dialog)`); }
    FORMS_SHOWN[shown].answer(m, parts => frame.contentWindow && frame.contentWindow.postMessage({ type: "replace", parts }, "*"));
  });
  const forms = document.getElementById("forms");
  for (const name of Object.keys(FORMS_SHOWN)) {
    const b = document.createElement("button");
    b.textContent = name; b.setAttribute("data-form", name);
    b.addEventListener("click", () => { shown = name; draw(); });
    forms.append(b);
  }
  for (const b of document.querySelectorAll("[data-theme]")) b.addEventListener("click", () => { theme = b.getAttribute("data-theme") || "light"; draw(); });
  draw();
})();
