// @ts-check
/* The Send panel: one editor tab per send form.
   Every field of `sirr send`; the command line it runs; the next messages, from the server's
   /api/send-preview (sirr send's own generator, nothing sent); Start / Stop sending; Save (a
   line of the saved send of its target; a form of a saved line saves its changes
   back to that line). The Send tree lists the open forms.
   D-40 point 2: while it sends, the top line says what was sent, the rate, the
   time and what is left, from the shared look at /api/sends (src/sendsWatch.js); a line above
   the preview says which message went out last; at the end a note says how it ended. */
"use strict";

const fs = require("fs");
const path = require("path");
const F = require("./forms");
const H = require("./helpers");
const { FormPanel, nonce } = require("./formPanel");

const PREVIEW_DELAY_MS = 300;
/** A send a form started counts as its own this long before /api/sends lists it. */
const OWN_GRACE_MS = 3000;
/** A send asked to stop is left out this long at most while /api/sends still lists it. */
const STOPPING_MS = 10000;
const LOG_TAIL_BYTES = 4096;

/** The end of a send's log (its error line and totals), "" when it cannot be read. */
async function logTail(file) {
  try {
    const handle = await fs.promises.open(file, "r");
    try {
      const { size } = await handle.stat();
      const length = Math.min(size, LOG_TAIL_BYTES);
      const buffer = Buffer.alloc(length);
      await handle.read(buffer, 0, length, size - length);
      return buffer.toString("utf8");
    } finally { await handle.close(); }
  } catch (error) { return ""; }
}

class SendPanels {
  /**
   * @param {import("./api").Api} api
   * @param {{call: (name: string, body: any) => Promise<any>, saveSend: (state: any) => Promise<{name: string, line: number} | null>,
   *          listen?: (body: any) => Promise<any>,
   *          changed: () => void}} ui what the panels need from the commands
   */
  constructor(api, ui) {
    this.api = api;
    this.ui = ui;
    /** @type {Map<string, {state: any, form: FormPanel}>} */
    this.forms = new Map();  // open send forms by key (not "open": that is the method)
    this.counter = 0;
    /** The shared look at /api/sends (src/sendsWatch.js), set by the extension. @type {any} */
    this.watch = null;
    /** The saved send files and the sends of the last look (the Send tree's, or the watch's). */
    this.saved = [];
    /** @type {any[]} */
    this.sends = [];
    /** The sends asked to stop that /api/sends still lists: pid → when. @type {Map<number, number>} */
    this.stopping = new Map();
  }

  /** The open forms, for the Send tree and sendMatches: `sending` is the send the form started
      itself (what it sends, mine or not, is `state.sending`). */
  list() {
    return [...this.forms.entries()].map(([key, { state }]) => ({ key, protocol: state.protocol, host: state.host, port: state.port,
                                                                   sending: state.own ? { pid: state.own.pid, command: state.own.command } : null,
                                                                   origin: state.origin }));
  }

  reveal(key) { const entry = this.forms.get(key); if (entry) entry.form.reveal(); }

  /** The sends of the shared look at /api/sends (every second while something sends), or of a
      load of the Send tree: each form shows what sends of it run now. Returns the sends the
      Send tree shows (those asked to stop are left out until they are gone). */
  onSends(sends, tell = true) {
    const all = sends || [];
    const alive = new Set(all.map(send => send.pid));
    const now = Date.now();
    for (const [pid, at] of this.stopping) if (!alive.has(pid) || now - at > STOPPING_MS) this.stopping.delete(pid);
    for (const { state } of this.forms.values()) {
      const own = state.own;
      if (!own) continue;
      if (alive.has(own.pid)) own.seen = true;
      else if (own.seen || now - own.at > OWN_GRACE_MS) state.own = null;  // it ended (or never came)
    }
    this.sends = all;
    return this.apply(tell);
  }

  /** The look of the Send tree (its saved send files and /api/sends): the forms follow the same
      sends as its rows, in the same moment (the tree draws itself: it is not told again). The
      sends the tree shows. */
  sync(savedSends, sends) {
    this.saved = savedSends || [];
    return this.onSends(sends, false);
  }

  /** What each form shows, from sendMatches (the same matching as the Send tree's rows): a form
      that has a send that runs shows its status and Stop sending, whoever started it (its Start
      sending, ▷ of its line or of its target, a terminal, before the form opened); a form whose
      sends ended or were stopped elsewhere shows Start again and, when the process is gone, a
      note of how it ended. `tell`: the Send tree draws its rows again when a form changed. */
  apply(tell = true) {
    const shown = this.sends.filter(send => !this.stopping.has(send.pid));
    const alive = new Set(this.sends.map(send => send.pid));
    const byPid = new Map(shown.map(send => [send.pid, send]));
    const owners = H.sendMatches(this.saved, shown, this.list()).forms;
    let changed = false;
    for (const [key, entry] of this.forms) {
      const { state, form } = entry;
      const pids = owners.get(key) || [];
      if (pids.length) {
        const pid = pids[0];
        const line = state.origin && typeof state.origin === "object" ? state.origin.line : null;
        const record = byPid.has(pid) ? H.lineRecord(byPid.get(pid), line) : null;
        const own = state.own && state.own.pid === pid ? state.own : null;
        const before = state.sending;
        if (!before || before.pid !== pid || before.pids.join() !== pids.join()) {
          changed = true;
          if (!before) { state.ending = null; state.error = ""; form.replace({ ended: "", error: "" }); }
        }
        state.sending = { pid, pids, command: (record && record.command) || (own && own.command) || "",
                          log: (own && own.log) || (record && record.log) || "", record: null, text: "" };
        state.sending.record = record;
        state.sending.text = H.sendStatusText(record);
        form.replace({ head: F.sendHead(state), lastSent: F.lastSentLine(state) });
      } else if (state.sending) {
        state.ending = state.sending;
        state.sending = null;
        form.replace({ head: F.sendHead(state), lastSent: "" });
        changed = true;
      }
      if (state.ending && !alive.has(state.ending.pid)) {
        const ending = state.ending;
        state.ending = null;
        this.ended(entry, ending);
      }
    }
    if (changed && tell) this.ui.changed();
    return shown;
  }

  /** A form or a row wants the look at /api/sends: a send of a form runs or has not ended yet,
      or a form of a saved line is open (a send of its line can start elsewhere: a terminal). */
  anySending() {
    return [...this.forms.values()].some(entry => entry.state.sending || entry.state.ending || entry.state.own
                                                  || (entry.state.origin && typeof entry.state.origin === "object"));
  }

  /** A send of form `key` started (its Start sending or ▶ of its row): `answer` of /api/send. */
  started(key, answer) {
    const entry = this.forms.get(key);
    if (!entry) return;
    entry.state.own = { pid: answer.pid, command: answer.command, log: answer.log || "", at: Date.now(), seen: false };
    this.apply();
    if (this.watch) this.watch.kick();
  }

  /** The send `pid` was asked to stop (Stop sending of a form, ■ of a row): every form that
      shows it goes back at once (the tree leaves it out too); the note comes when the process
      is gone. */
  stopped(pid) {
    this.stopping.set(pid, Date.now());
    for (const { state } of this.forms.values()) if (state.own && state.own.pid === pid) state.own = null;
    this.apply();
    if (this.watch) this.watch.kick();
  }

  /** The note of how a send ended: its totals or its problem (its log, its last status). */
  async ended(entry, ending) {
    const end = H.sendEndText(ending.record, ending.log ? await logTail(ending.log) : "");
    if (entry.form.disposed) return;
    entry.form.replace(end.bad ? { ended: "", error: F.esc(end.text) } : { ended: F.esc(end.text) });
  }

  /** Open a send form: `initial` has protocol, host, port and any other value; `origin` is
      "ad hoc" or {file, line} of a saved send. */
  async open(initial) {
    const [protocols, running] = await Promise.all([
      this.api.get("protocols").then(a => a.protocols || []).catch(() => []),
      this.api.get("running").then(a => a.runs || []).catch(() => [])]);
    // D-34 rule 5: "+ send" opens this form at once; the protocol is chosen in it.
    const ready = protocols.filter(p => /^ok/.test(String(p.parser)));
    const usable = ready.length ? ready : protocols;
    if (!initial.protocol && usable.length) initial = { ...initial, protocol: usable[0].name };
    const protocol = protocols.find(p => p.name === initial.protocol);
    const state = {
      host: "127.0.0.1", port: "", rules: "", rate: "10", count: "", invalid: "0", truncate: "0", seed: "",
      wild: false, keep: false, sets: [], origin: "ad hoc", ...initial,
      sourceFile: protocol && protocol.source_file ? path.basename(protocol.source_file) : "",
      rulesFiles: protocol ? (protocol.rules_files || []).map(r => r.name) : [],
      fields: [], preview: { loading: true }, sending: null, ending: null, own: null, error: "", runs: running,
      protocolNames: usable.map(p => p.name),
    };
    if (!state.rules) state.rules = initial.protocol;
    // The line a form of a saved line came from, as the form writes it (Save shows when it differs)
    if (state.origin && typeof state.origin === "object") state.savedLine = F.shellJoin(F.sendWords(state));
    state.dest = F.destNote(state, running);
    const key = `send-${++this.counter}`;
    const title = () => `send · ${state.protocol} → ${String(state.port).trim() || "PORT"}`;
    let timer = null, sequence = 0;
    const preview = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const mine = ++sequence;
        const body = { ...F.sendBody(state), preview: 8 };
        if (!F.isPort(state.port)) body.port = 9;  // nothing is sent: any port makes the same messages
        let answer;
        try { answer = await this.api.post("send-preview", body); }
        catch (error) { answer = { fields: state.fields, messages: [], error: String(error.message || error) }; }
        if (mine !== sequence || form.disposed) return;
        const hadFields = state.fields.length;
        state.fields = answer.fields || state.fields;
        state.preview = { rows: answer.messages || [], rules: answer.rules || [], error: answer.error || "" };
        form.replace({ preview: F.previewTable(state), ...(hadFields ? {} : { setsBox: F.setRows(state) }) });
      }, PREVIEW_DELAY_MS);
    };
    const refresh = (extra = {}) => {
      state.dest = F.destNote(state, state.runs);
      const parts = F.sendParts(state);
      form.replace({ head: parts.head, cmd: parts.cmd, dest: parts.dest, ...extra });
      form.title = title();
    };
    const form = new FormPanel("sirr.send", title(), nonce => F.sendForm(state, nonce), {
      onChange: values => {
        if (values.protocol && values.protocol !== state.protocol && !state.sending) {
          const chosen = protocols.find(p => p.name === values.protocol);
          Object.assign(state, F.mergeSendValues(state, values), {
            protocol: values.protocol, rules: values.protocol, sets: [], fields: [], error: "", origin: "ad hoc", savedLine: undefined,
            sourceFile: chosen && chosen.source_file ? path.basename(chosen.source_file) : "",
            rulesFiles: chosen ? (chosen.rules_files || []).map(r => r.name) : [] });
          form.panel.webview.html = F.sendForm(state, nonce());
          form.title = title(); this.ui.changed(); preview();
          return;
        }
        Object.assign(state, F.mergeSendValues(state, values), { error: "" });
        refresh({ error: "" });
        preview();
      },
      onAct: async (act, arg, values) => {
        Object.assign(state, F.mergeSendValues(state, values));
        if (act === "setadd") {
          state.sets = [...state.sets, { f: state.fields.find(f => !state.sets.some(x => x.f === f)) || state.fields[0] || "", v: "" }];
          refresh({ setsBox: F.setRows(state) });
          return;
        }
        if (act === "setdel") {
          state.sets = state.sets.filter((_, i) => i !== Number(arg));
          refresh({ setsBox: F.setRows(state) });
          preview();
          return;
        }
        if (act === "start") {
          const problem = F.sendProblem(state);
          if (problem) { form.error(problem); return; }
          try {
            const answer = await this.ui.call("send", F.sendBody(state));
            this.started(key, answer);
            refresh({ error: "" });
          } catch (error) { form.error(String(error.message || error)); this.ui.changed(); }
          return;
        }
        if (act === "stop" && state.sending) {
          // every send of it, whoever started it (as ■ of its row in the Send tree)
          for (const pid of state.sending.pids || [state.sending.pid]) {
            try { await this.ui.call("send-stop", { pid }); this.stopped(pid); } catch (error) { form.error(String(error.message || error)); }
          }
          refresh();
          return;
        }
        // "Listen on udp/N" of the row "Nothing on this computer listens on udp/N": sirr run with the
        // form's protocol on that port (the start of the extension: its live view opens)
        if (act === "listen") {
          const port = Number(arg || String(state.port).trim());
          if (!this.ui.listen || !F.isPort(String(port))) return;
          const answer = await this.ui.listen({ protocols: [state.protocol], ports: [port] });
          if (!answer) return;
          state.runs = await this.api.get("running").then(a => a.runs || []).catch(() => state.runs);
          if (!form.disposed) refresh();
          return;
        }
        if (act === "saveto") {
          const problem = F.sendProblem(state);
          if (problem) { form.error(problem); return; }
          const saved = await this.ui.saveSend(state);
          if (saved) { state.origin = { file: saved.name, line: saved.line }; state.savedLine = F.shellJoin(F.sendWords(state)); refresh(); this.ui.changed(); }
        }
      },
      onDispose: () => { clearTimeout(timer); this.forms.delete(key); this.ui.changed(); },
    }, { retain: true, icon: "sending" });
    this.forms.set(key, { state, form });
    this.apply();  // a send of its line that runs already (the last look; the tree's load that follows looks again)
    if (this.watch) this.watch.kick();
    this.ui.changed();
    preview();
    return key;
  }
}

module.exports = { SendPanels };
