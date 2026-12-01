// @ts-check
/* The control API of `sirr report` (D-30): GET and POST with the run's token; an error is
   the text the command would print.

   Node's http module with one keep-alive agent, so that the requests of the
   tabs use a few kept connections (the server speaks HTTP/1.1) instead of a new connection
   for each request. At most MAX_SOCKETS at a time; more wait for a free one. An idle
   connection is closed after IDLE_MS (before the server's own time, 15 s). A request sent on
   a kept connection that the server closed at that moment is sent once more (a GET only). */
"use strict";

const http = require("http");

const MAX_SOCKETS = 16;
const IDLE_MS = 10000;

class Api {
  /** @param {string} url the viewer's address with the token @param {string} token */
  constructor(url, token) {
    this.base = url.split("?")[0].replace(/\/$/, "");
    this.token = token;
    this.agent = new http.Agent({ keepAlive: true, maxSockets: MAX_SOCKETS, maxFreeSockets: MAX_SOCKETS, timeout: IDLE_MS });
  }

  /** The address of a path with the token, for the browser. */
  pageUrl(open) {
    return `${this.base}/?token=${this.token}${open ? `&open=${encodeURIComponent(open)}` : ""}`;
  }

  async get(name, query = {}) { return JSON.parse((await this.fetch(name, query)).toString("utf8")); }

  /** The bytes of an answer (/api/index, /api/live), as an ArrayBuffer. */
  async getBytes(name, query = {}) {
    const data = await this.fetch(name, query);
    return data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength);
  }

  /** The text of an answer, for JSON whose large integers must stay exact. */
  async getText(name, query = {}) { return (await this.fetch(name, query)).toString("utf8"); }

  /** The body of a GET answer (a Buffer); an Error with the server's text when it is not 200. */
  fetch(name, query = {}) {
    const url = new URL(`${this.base}/api/${name}`);
    for (const [key, value] of Object.entries({ ...query, token: this.token })) url.searchParams.set(key, String(value));
    return this.request("GET", url, null);
  }

  async post(name, body = {}) {
    const url = new URL(`${this.base}/api/${name}`);
    url.searchParams.set("token", this.token);
    return JSON.parse((await this.request("POST", url, Buffer.from(JSON.stringify(body), "utf8"))).toString("utf8"));
  }

  /** One request on the agent's connections. */
  request(method, url, body, again = true) {
    return new Promise((resolve, reject) => {
      const headers = body ? { "Content-Type": "application/json", "Content-Length": String(body.length) } : {};
      const request = http.request(url, { method, agent: this.agent, headers }, response => {
        const chunks = [];
        response.on("data", chunk => chunks.push(chunk));
        response.on("error", reject);
        response.on("end", () => {
          const data = Buffer.concat(chunks);
          if (response.statusCode === 200) resolve(data);
          else reject(new Error(data.toString("utf8") || `${response.statusCode} ${response.statusMessage}`));
        });
      });
      request.on("error", error => {
        // A kept connection the server closed just before (its idle time): once more on a new one.
        // Only a GET: a POST is an action (start, stop, send) and must not happen twice.
        if (again && method === "GET" && request.reusedSocket && /** @type {any} */ (error).code === "ECONNRESET") {
          this.request(method, url, body, false).then(resolve, reject);
        } else reject(error);
      });
      request.end(body || undefined);
    });
  }

  /** Close the kept connections (the extension stops). */
  close() { this.agent.destroy(); }
}

module.exports = { Api };
