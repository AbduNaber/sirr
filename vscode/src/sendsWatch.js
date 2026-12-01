// @ts-check
/* D-40 point 2: the one look at /api/sends that the Send tree and the send
   forms share. While something sends (a send in /api/sends, or a form that sends or waits for
   its send's end) it looks every second and tells its listeners; when nothing sends it does
   not look (D-37: no polling when idle). A start (a form's Start sending, a load of the tree
   that finds a send) kicks it. */
"use strict";

const SENDS_POLL_MS = 1000;

class SendsWatch {
  /** @param {import("./api").Api} api @param {number} [interval] ms */
  constructor(api, interval = SENDS_POLL_MS) {
    this.api = api;
    this.interval = interval;
    /** The last answer of /api/sends. @type {any[]} */
    this.sends = [];
    /** @type {((sends: any[], changed: boolean) => void)[]} */
    this.listeners = [];
    /** Things besides /api/sends that want looks (a form that sends). @type {(() => boolean)[]} */
    this.wanted = [];
    this.timer = null;
    this.busy = false;
    this.disposed = false;
  }

  /** Tell `listener` each look: the sends and whether they changed since the last look. Returns
      a function that stops telling it (a replay waits for its end this way). */
  onSends(listener) {
    this.listeners.push(listener);
    return () => { this.listeners = this.listeners.filter(other => other !== listener); };
  }
  want(wanted) { this.wanted.push(wanted); }

  /** Whether something sends: then it keeps looking. */
  sending() { return this.sends.length > 0 || this.wanted.some(wanted => wanted()); }

  /** Something may send now: look after one interval, and every interval while something
      sends. `sends`: an answer of /api/sends fetched elsewhere (the tree's load). */
  kick(sends) {
    if (Array.isArray(sends)) this.sends = sends;
    if (this.timer || this.busy || this.disposed) return;
    this.timer = setTimeout(() => this.look(), this.interval);
  }

  async look() {
    this.timer = null;
    this.busy = true;
    let sends = this.sends;
    try { sends = (await this.api.get("sends")).sends || []; } catch (error) { /* the server is away: the next look tells */ }
    const changed = JSON.stringify(sends) !== JSON.stringify(this.sends);
    this.sends = sends;
    this.busy = false;
    if (this.disposed) return;
    for (const listener of this.listeners) {
      try { listener(sends, changed); } catch (error) { /* one listener must not stop the others */ }
    }
    if (this.sending()) this.kick();
  }

  dispose() { this.disposed = true; clearTimeout(this.timer); this.timer = null; this.listeners = []; }
}

module.exports = { SendsWatch, SENDS_POLL_MS };
