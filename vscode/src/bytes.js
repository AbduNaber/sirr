// @ts-check
/* The bytes of the selected message (D-38 point 12): the webview view
   "Bytes" in SIRR Details (the secondary side bar, VS Code 1.106 and later). It follows the
   selected message of the active session tab. The page of the tab already asks /api/message
   (or gets it in the answer of a look) for its message panel; while this view is shown, the
   page also sends here the part of that answer the hex dump needs, so the view makes no request
   of its own (D-37). Before 1.106 there is no secondary side bar: the bytes are a read-only
   document (src/session.js, `bytesDocument`), and this view is not in the activity bar.

   The view looks as a fenced code block of a Markdown
   preview (a caption above it, the dump in a framed box), follows its width (16, 8 or 4 bytes a
   line, `bytesPerLine`), and copies the selected bytes or all in the five formats of the browser
   viewer (`copyBytesAs`, the same text as src/sirr/viewer/source/field.js) from its right-click
   menu and its title icon. The pure functions below run in the extension, in the tests (jsc)
   and, as their source text, in the page of the view (`PAGE_FUNCTIONS`).

   Hovering a byte shows the field it belongs to: for the message it shows, the view asks
   /api/field-ranges (one message a request) where each field is in the payload; the server
   decodes the payload once more with the protocol's position parser (made by `sirr protocol add`
   and `update`). A protocol without a position parser answers nothing: the dump stays plain, as before.

   The fields are blocks. Every byte of a field
   has a flat band of its TOP-LEVEL field (`header`, `status`, …; nested fields share it), in the
   hex and the ASCII column, the gaps between its bytes too, with small rounded ends on each line
   (`fieldBlocks` once a message, `lineRuns` a line): two calm tones of the theme that alternate,
   so neighbours differ by lightness only (separated by contrast, not by many colours);
   the field under the mouse in ONE accent, the logo's yellow. The mouse over a byte lights
   the innermost field that holds it and dims the rest; a card under the dump, in a fixed place,
   names it: its path, its decoded value (as the session tab shows it), its type and its bytes
   (`cardOf`). The value and the type are asked only when the mouse is on a field, once a message
   (/api/message, as the tab asks it, and /api/schema once a protocol). The field the session tab
   selects is lit the same way, without dimming the rest. The small label near the byte is gone. */
"use strict";

const vscode = require("vscode");
const { momentText } = require("./helpers");

const VIEW_ID = "sirr.bytes";
/** The view draws the latest message at most this often (a held key, a live tab that follows). */
const BYTES_MS = 120;
/** After the view's page has loaded, the focus goes back to the session tab once more after this
    long (VS Code may give a view that loads after `.focus` the focus late). */
const GIVE_BACK_MS = 250;
/** A focus to give back is forgotten after this long (the page of the view never loaded). */
const GIVE_BACK_UNTIL_MS = 3000;
/** How long the status bar says "Copied …". */
const COPIED_MS = 3000;

/** The formats of the browser viewer's "Copy as" (field.js COPY_FORMATS), in its order. */
const COPY_FORMATS = [["stream", "Hex stream"], ["hexascii", "Hex + ASCII"], ["hex", "Hex dump"],
                      ["c", "C array"], ["escaped", "Escaped string"]];
/** The commands of the right-click menu of the dump ("Copy as Hex stream" …); the first is also
    the copy icon in the view's title. */
const COPY_COMMANDS = {
  "sirr.bytes.copyStream": "stream",
  "sirr.bytes.copyHexAscii": "hexascii",
  "sirr.bytes.copyHex": "hex",
  "sirr.bytes.copyC": "c",
  "sirr.bytes.copyEscaped": "escaped",
};

/** The one colour of the field under the mouse (the logo's yellow), a darker amber for light
    themes, where the yellow would hardly stand out from the white ground, and the near-black text
    on it. */
const ACCENT = "#FFC107";
const ACCENT_LIGHT = "#FFA000";
const INK = "#1B1B1B";
/** The two tones of the bands: the editor's text colour mixed into the ground at these strengths
    (and, while the mouse is on another field, at the dim ones). */
const TONES = [10, 26];
const TONES_DIM = [4, 10];
/** How long the protocol's types (/api/schema) are kept. */
const SCHEMA_MS = 30000;

/* ---- pure functions (also in the page: PAGE_FUNCTIONS) ---------------------------------- */

/** The bytes of a record's payload_hex ("0x41 0x42", or "41 42"). Pure. */
function parseHex(text) {
  const out = [];
  for (const x of String(text || "").split(" ")) if (x) out.push(parseInt(x, 16));
  return out;
}

/** Bytes as text to paste elsewhere; `start` is their offset in the payload (for the dumps).
    The same text as the browser viewer's copyBytesAs (src/sirr/viewer/source/field.js). Pure. */
function copyBytesAs(bytes, start, format) {
  const hex = b => b.toString(16).padStart(2, "0");
  if (format === "stream") return bytes.map(hex).join("");
  if (format === "escaped") return bytes.map(b => `\\x${hex(b)}`).join("");
  if (format === "c") {
    const lines = [];
    for (let i = 0; i < bytes.length; i += 12) lines.push("  " + bytes.slice(i, i + 12).map(b => `0x${hex(b)}`).join(", "));
    return `unsigned char bytes[${bytes.length}] = {\n${lines.join(",\n")}\n};`;
  }
  const lines = [];
  for (let i = 0; i < bytes.length; i += 16) {
    const chunk = bytes.slice(i, i + 16);
    let line = (start + i).toString(16).padStart(6, "0") + "  " + chunk.map(hex).join(" ");
    if (format === "hexascii") {
      line = line.padEnd(8 + 16 * 3) + " " + chunk.map(b => (b >= 32 && b < 127 ? String.fromCharCode(b) : ".")).join("");
    }
    lines.push(line);
  }
  return lines.join("\n");
}

/** The digits of the offset column: 4, or more for a payload of more than 64 KB. Pure. */
function offsetDigits(length) { return Math.max(4, Math.max(0, length - 1).toString(16).length); }

/** The characters of a dump line: offset, 2 spaces, `n` bytes in hex with a space between, and
    with `ascii` 2 spaces and `n` characters. Pure. */
function lineChars(n, ascii, digits) { return digits + 2 + n * 3 - 1 + (ascii ? 2 + n : 0); }

/** Bytes a line for a dump `width` pixels wide in a font of `ch` pixels a character: the largest
    of 16, 8 and 4 whose line with the ASCII column fits; when even 4 with ASCII does not fit,
    4 without the ASCII column (the hex is always seen). Pure. */
function bytesPerLine(width, ch, digits) {
  for (const n of [16, 8, 4]) if (lineChars(n, true, digits) * ch <= width + 0.5) return { n, ascii: true };
  return { n: 4, ascii: false };
}

/** The bytes [start, end) a selection covers from the byte of its first cell `a` to the byte of
    its last cell `b` (a hex cell or an ASCII character; either order); null without both. Pure. */
function selectedRange(a, b) {
  if (!Number.isInteger(a) || !Number.isInteger(b)) return null;
  return [Math.min(a, b), Math.max(a, b) + 1];
}

/** One line of the dump as HTML: the offset, the bytes as <i> (hex) and, with `ascii`, as <u>
    (their characters), with spaces between them so that the line copies as text; the byte where
    decoding stopped (`stop`) has the class "s", a 00 byte the class "z". With `blocks`
    (fieldBlocks), the bytes of one top-level field on the line are inside one <b class="r kN">
    (hex, its gaps with it) and one <b class="ra kN"> (characters): a band of tone N. Short
    tags: a line of a 64 KB message is built 4096 times. Pure. */
function lineHtml(bytes, o, n, ascii, digits, stop, blocks) {
  const end = Math.min(o + n, bytes.length);
  let hex = "", text = "";
  for (const [from, to, j] of lineRuns(blocks ? blocks.owner : null, o, end)) {
    let h = "", t = "";
    for (let i = from; i < to; i++) {
      const b = bytes[i];
      h += (i > from ? " " : "") + (i === stop ? '<i class="s" title="decoding stopped here">' : b === 0 ? '<i class="z">' : "<i>")
        + (b < 16 ? "0" : "") + b.toString(16) + "</i>";
      if (ascii) {
        const c = b >= 32 && b < 127 ? String.fromCharCode(b) : ".";
        t += (i === stop ? '<u class="s">' : "<u>") + (c === "<" ? "&lt;" : c === ">" ? "&gt;" : c === "&" ? "&amp;" : c) + "</u>";
      }
    }
    const k = j >= 0 ? blocks.tops[j].k : -1;
    hex += (from > o ? " " : "") + (k >= 0 ? '<b class="r k' + k + '">' + h + "</b>" : h);
    if (ascii) text += k >= 0 ? '<b class="ra k' + k + '">' + t + "</b>" : t;
  }
  const tail = ascii ? " ".repeat((n - (end - o)) * 3) + "  " + text : "";
  return '<div class="l" data-o="' + o + '"><span class="o">' + o.toString(16).padStart(digits, "0") + "</span>  " + hex + tail + "</div>";
}

/** The top-level field of a path: its first name ("samples[2].value": "samples"). Pure. */
function topOf(path) { const m = /^[^.[]+/.exec(String(path)); return m ? m[0] : String(path); }

/** The blocks of a message (once a message): {tops, owner}. `tops`: each top-level field of the
    ranges {path, start, end} with the bytes from the first to the last of its ranges, in the
    order of the payload, and `k`, its tone of `count` (they alternate; a field skips the tone of a
    field before it that it touches or overlaps, a parse instance inside another field, so
    neighbours always differ). `owner`: for each
    byte of a payload of `size` bytes the index in `tops` of the field it belongs to (the first
    field that holds it), -1 for none. Pure. */
function fieldBlocks(ranges, size, count) {
  const byName = new Map();
  for (const r of ranges || []) {
    if (!(r.end > r.start)) continue;
    const name = topOf(r.path), t = byName.get(name);
    if (!t) byName.set(name, { path: name, start: r.start, end: r.end, order: byName.size, k: 0 });
    else { if (r.start < t.start) t.start = r.start; if (r.end > t.end) t.end = r.end; }
  }
  const tops = [...byName.values()].sort((a, b) => a.start - b.start || a.order - b.order);
  const owner = new Int32Array(Math.max(0, size)).fill(-1);
  tops.forEach((t, j) => {
    const near = [];
    for (let q = j - 1; q >= 0 && q >= j - 16; q--) if (tops[q].end >= t.start) near.push(tops[q].k);
    let k = j ? (tops[j - 1].k + 1) % count : 0;
    for (let tries = 0; tries < count && near.includes(k); tries++) k = (k + 1) % count;
    t.k = k;
    for (let b = t.start, e = Math.min(t.end, size); b < e; b++) if (owner[b] < 0) owner[b] = j;
  });
  return { tops, owner };
}

/** Whether two blocks colour the same bytes the same way (the dump is then not drawn again). Pure. */
function sameBlocks(a, b) {
  if (!a || !b || a.tops.length !== b.tops.length || a.owner.length !== b.owner.length) return false;
  return a.tops.every((t, j) => t.path === b.tops[j].path && t.start === b.tops[j].start && t.end === b.tops[j].end && t.k === b.tops[j].k);
}

/** The runs of the bytes [o, end) of one line: [from, to, top] for each piece of bytes of one
    top-level field (top: its index in `tops`) or of none (-1). Without `owner`: one run. Pure. */
function lineRuns(owner, o, end) {
  if (!owner) return end > o ? [[o, end, -1]] : [];
  const runs = [], at = i => (i < owner.length ? owner[i] : -1);
  for (let i = o; i < end;) {
    const j = at(i);
    let e = i + 1;
    while (e < end && at(e) === j) e++;
    runs.push([i, e, j]);
    i = e;
  }
  return runs;
}

/** How deep a field path is: its dots and brackets ("samples[2].value": 2). Pure. */
function pathDepth(path) { return (String(path).match(/[.[]/g) || []).length; }

/** The innermost fields that hold byte `i`: of the ranges {path, start, end} (end not
    included) with `i` in them, those of the fewest bytes, and of them the deepest paths; several
    when fields share those bytes (the bit fields of one byte). [] when no field holds it. Pure. */
function fieldsAt(ranges, i) {
  let best = [], size = Infinity, depth = -1;
  for (const r of ranges || []) {
    if (!(r.start <= i && i < r.end)) continue;
    const s = r.end - r.start, d = pathDepth(r.path);
    if (s < size || (s === size && d > depth)) { best = [r]; size = s; depth = d; }
    else if (s === size && d === depth) best.push(r);
  }
  return best;
}

/** The value at `path` ("samples[2].value") in decoded fields; undefined when it is not there. Pure. */
function valueAt(fields, path) {
  let v = fields;
  for (const m of String(path).matchAll(/([^.[\]]+)|\[(\d+)\]/g)) {
    if (v === null || typeof v !== "object") return undefined;
    v = m[2] !== undefined ? (Array.isArray(v) ? v[Number(m[2])] : undefined) : (Array.isArray(v) ? undefined : v[m[1]]);
    if (v === undefined) return undefined;
  }
  return v;
}

/** A decoded value as the session tab shows it (its valueText): an enum "telemetry (1)", a
    number, true; a text in quotes (`kind` "string" of the schema; without a schema, a text that
    is not an integer: a 64-bit integer comes as its digits); a structure "structure, 3 fields",
    an array "array, 2 items". null when there is no value. Pure. */
function fieldValueText(v, kind) {
  if (v === undefined) return null;
  if (v && typeof v === "object" && !Array.isArray(v) && "name" in v && "value" in v && Object.keys(v).length === 2) return `${v.name} (${v.value})`;
  if (Array.isArray(v)) return `array, ${v.length} item${v.length === 1 ? "" : "s"}`;
  if (v && typeof v === "object") { const c = Object.keys(v).filter(x => x !== "_raw").length; return `structure, ${c} field${c === 1 ? "" : "s"}`; }
  if (typeof v === "string") return kind === "string" || (!kind && !/^-?\d+$/.test(v)) ? JSON.stringify(v) : v;
  return String(v);
}

/** A path as the schema writes it: every index as [*] ("samples[2].value": "samples[*].value"). Pure. */
function genericPath(path) { return String(path).replace(/\[\d+\]/g, "[*]"); }

/** The type of a field from `types` (schemaTypes): [text, kind], or null; an array itself
    ("samples", the schema has "samples[*]") is "array of …". Pure. */
function typeOf(types, path) {
  if (!types) return null;
  const g = genericPath(path);
  if (types[g]) return types[g];
  const item = types[g + "[*]"];
  return item ? [`array of ${item[0]}`, "array"] : null;
}

/** "4–7 · 4 bytes", "16 · 1 byte": the bytes [start, end), from 0 as the dump counts. Pure. */
function bytesText(start, end) {
  const n = end - start;
  return n === 1 ? `${start} · 1 byte` : `${start}–${end - 1} · ${n.toLocaleString("en-US")} bytes`;
}

/** The card under the dump for the byte `at`: {title, top, rows: [[label, text]]}. `fields`:
    those of fieldsAt (null: the message's fields are not known, no position parser or not yet);
    the bit fields of one byte are all named (at most 4, the others counted), each value after
    its name. `details`: {fields, types} of the message (undefined: asked, not here yet, "…";
    fields or types null: that row is left out). Pure. */
function cardOf(fields, at, details) {
  if (!fields) return { title: "fields not known for this message", top: "", rows: [["bytes", bytesText(at, at + 1)]] };
  if (!fields.length) return { title: "no field", top: "", rows: [["bytes", bytesText(at, at + 1)]] };
  const shown = fields.slice(0, 4), several = fields.length > 1;
  const title = shown.map(f => f.path).join(", ") + (fields.length > 4 ? ` and ${fields.length - 4} more` : "");
  const name = path => String(path).split(".").pop();
  const rows = [];
  const types = details ? details.types : null;
  if (!details) rows.push(["value", "…"]);
  else if (details.fields) {
    const values = shown.map(f => { const t = typeOf(types, f.path); return [f, fieldValueText(valueAt(details.fields, f.path), t ? t[1] : "")]; });
    if (values.some(([, v]) => v !== null)) rows.push(["value", values.map(([f, v]) => (several ? `${name(f.path)} ` : "") + (v === null ? "?" : v)).join(" · ")]);
  }
  const typed = shown.map(f => [f, typeOf(types, f.path)]);
  if (typed.some(([, t]) => t)) rows.push(["type", typed.map(([f, t]) => (several ? `${name(f.path)} ` : "") + (t ? t[0] : "?")).join(" · ")]);
  rows.push(["bytes", bytesText(fields[0].start, fields[0].end)]);
  return { title, top: topOf(fields[0].path), rows };
}

/** The functions the page of the view uses, as source text (one copy of each). */
const PAGE_FUNCTIONS = [parseHex, copyBytesAs, offsetDigits, lineChars, bytesPerLine, selectedRange, lineHtml, topOf, fieldBlocks, sameBlocks,
  lineRuns, pathDepth, fieldsAt, valueAt, fieldValueText, genericPath, typeOf, bytesText, cardOf]
  .map(f => f.toString()).join("\n");

/* ---- colours and the details of a message (the extension) ---------------------------------- */

/** The CSS of the bands and the accent: `--c` the fill of a lit field and `--t` its text, `--m`
    a band at rest and `--d` a band while the mouse is on another field. Pure. */
function bandsCss() {
  const fg = "var(--vscode-editor-foreground, var(--vscode-foreground))";
  const mix = (pct) => `color-mix(in srgb, ${fg} ${pct}%, transparent)`;
  return `body { --c: ${ACCENT}; --t: ${INK}; }
  body.vscode-light, body.vscode-high-contrast-light { --c: ${ACCENT_LIGHT}; }
  ` + TONES.map((pct, i) => `.dump .k${i} { --m: ${mix(pct)}; --d: ${mix(TONES_DIM[i])}; }`).join("\n  ");
}

/** The protocol of a session path ("demo@5005/20261124-145800": "demo"); "" for none (a port
    without a protocol). Pure. */
function protocolOfPath(path) {
  const run = String(path || "").split("/")[0], at = run.lastIndexOf("@");
  return at > 0 && !run.startsWith("port-") ? run.slice(0, at) : "";
}

/** The type text of each field of /api/schema by its path: [text, kind]: "u4", "enum mode · u1",
    "f4be", "b1", "string", "bytes", a structure's type name, "computed". Pure. */
function schemaTypes(fields) {
  const out = {};
  for (const f of fields || []) {
    if (!f || !f.path) continue;
    const text = f.kind === "enum" ? String(f.describe || "enum").split(":")[0] + (f.type ? ` · ${f.type}` : "") : f.type || f.kind || "";
    if (text) out[f.path] = [text, f.kind || ""];
  }
  return out;
}

/** JSON with every integer exact: one beyond 2^53 is kept as its digits (as the session tab's
    parseExactJson). Pure. */
function exactJson(text) {
  return JSON.parse(String(text).replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,
    t => t[0] === '"' || /[.eE]/.test(t) || Number.isSafeInteger(Number(t)) ? t : `"${t}"`));
}

/* ---- the caption --------------------------------------------------------------------------- */

/** The caption above the dump: the message (from 0 in `number`), its time in the one date form
    with local milliseconds ("Nov 24 11:12:05.185"), its size and source. Pure. */
function bytesCaption(number, record, now = new Date()) {
  const size = parseHex(record.payload_hex).length;
  return `#${(number + 1).toLocaleString("en-US")} · ${momentText(record.timestamp || "", now)} · `
    + `${size.toLocaleString("en-US")} byte${size === 1 ? "" : "s"} · from ${record.source_ip || "?"}:${record.source_port ?? ""}`;
}

/** The decode line under the caption: {text, error}: decoded to the last byte, the error and
    where it stopped, or the note of an unmatched message. Pure. */
function decodeLine(record) {
  const stop = stopOf(record);
  if (record.error) {
    const after = stop >= 0 && stop >= parseHex(record.payload_hex).length ? " (after the last byte)" : "";
    return { text: `${record.error.kind}: ${record.error.message}${stop >= 0 ? ` · stopped at offset 0x${stop.toString(16)}${after}` : ""}`, error: true };
  }
  if (record.decode_status === "unmatched") return { text: "unmatched: not a message of this protocol", error: false };
  return { text: "decoded to the last byte", error: false };
}

/** The offset where decoding stopped, or -1. Pure. */
function stopOf(record) { return record.error && Number.isInteger(record.error.offset) ? record.error.offset : -1; }

/** The lines of the bytes document (VS Code before 1.106, plain text): the caption and the decode
    line of the view, then offset, 16 bytes in hex and their ASCII; where decoding stopped the
    byte has a "[" before it. `number` from 0. Pure. */
function bytesLines(number, record, now = new Date()) {
  const hex = parseHex(record.payload_hex), stop = stopOf(record), decode = decodeLine(record);
  const lines = [bytesCaption(number, record, now), decode.text + (stop >= 0 && stop < hex.length ? " (marked with [)" : ""), ""];
  for (let o = 0; o < hex.length; o += 16) {
    const row = hex.slice(o, o + 16);
    const cells = row.map((x, j) => (o + j === stop ? "[" : "") + x.toString(16).padStart(2, "0")).join(" ");
    lines.push(`${o.toString(16).padStart(8, "0")}  ${cells.padEnd(49)}  ${row.map(x => x >= 32 && x < 127 ? String.fromCharCode(x) : ".").join("")}`);
  }
  if (!hex.length) lines.push("(no bytes)");
  return lines;
}

/** What the view shows for a content: a message {caption, decode, error, hex, stop}, or {note}.
    Pure. */
function bytesContent(content, now = new Date()) {
  if (!content || !content.path) return { note: "Open a session tab: the bytes of its selected message are shown here (p)." };
  if (!(content.n >= 0) || !content.record) return { note: "No message selected." };
  const record = content.record, decode = decodeLine(record);
  return { caption: bytesCaption(content.n, record, now), decode: decode.text, error: decode.error,
           hex: String(record.payload_hex || ""), stop: stopOf(record), key: rangesKey(content), field: content.field || null };
}

/** Which message a ranges answer is for: its session and number. Pure. */
function rangesKey(content) { return content && content.path && content.n >= 0 ? `${content.path}#${content.n}` : ""; }

/** "Copied 44 bytes as Hex stream" (the status bar after a copy). Pure. */
function copiedText(count, format) {
  const label = (COPY_FORMATS.find(([f]) => f === format) || [format, format])[1];
  return `Copied ${count.toLocaleString("en-US")} byte${count === 1 ? "" : "s"} as ${label}`;
}

/* ---- the page ------------------------------------------------------------------------------ */

/** The page of the view: a caption in the UI font, then the dump in a box with the look of a
    code block in VS Code's Markdown preview (VS Code's colour variables and the accent: light,
    dark and high contrast), then the card of the field under the mouse in a
    fixed place (the dump scrolls inside its box: the card never covers a byte). The page builds
    the HTML of the lines once a message, a piece at a time (CHUNK lines, so that 64 KB do not
    freeze it), and builds them again only when the width changes the bytes a line (a
    ResizeObserver; no message to the extension) or when the fields' blocks come and differ. A
    right-click on the dump keeps the bytes and the selected range of that moment (its
    data-vscode-context): the menu item comes later, and the view may have drawn another message
    meanwhile. */
function bytesHtml(nonceText, cspSource) {
  return `<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${cspSource} 'nonce-${nonceText}'; script-src 'nonce-${nonceText}';">
<style nonce="${nonceText}">
  html, body { height: 100%; }
  body { margin: 0; padding: 6px 8px 8px; color: var(--vscode-foreground); background: transparent; box-sizing: border-box;
         display: flex; flex-direction: column; font-family: var(--vscode-font-family); font-size: var(--vscode-font-size); }
  .cap { flex: none; color: var(--vscode-descriptionForeground); line-height: 1.4; overflow-wrap: anywhere; }
  .cap .dec { margin-bottom: 6px; }
  .cap .dec.err { color: var(--vscode-errorForeground); }
  .note { color: var(--vscode-descriptionForeground); }
  .box { flex: 0 1 auto; min-height: 2.8em; background: var(--vscode-textCodeBlock-background, var(--vscode-editor-background));
         border: 1px solid var(--vscode-widget-border, var(--vscode-panel-border, transparent));
         border-radius: 4px; padding: 8px 10px; overflow: auto; }
  .dump, .probe { font-family: var(--vscode-editor-font-family); font-size: var(--vscode-editor-font-size);
                  font-weight: var(--vscode-editor-font-weight); line-height: 1.4; white-space: pre; user-select: text; }
  .dump { color: var(--vscode-editor-foreground, var(--vscode-foreground)); }
  .c { content-visibility: auto; contain-intrinsic-block-size: auto calc(var(--lines) * 1.4em); width: max-content; min-width: 100%; }
  .probe { position: absolute; visibility: hidden; left: -9999px; top: 0; }
  .o, .dump u { color: var(--vscode-descriptionForeground); }
  .dump i, .dump u, .dump b { font-style: normal; font-weight: inherit; text-decoration: none; }
  .dump i, .dump u { border-radius: 2px; }
  .dump i.z { opacity: 0.7; }
  body.vscode-high-contrast .dump i.z, body.vscode-high-contrast-light .dump i.z { opacity: 1; }
  /* the two tones of the bands and the accent */
  ${bandsCss()}
  /* the fields as blocks: a band for each piece of a top-level
     field on a line, its gaps with it, 2 px more at its ends (shadows: the text does not move) */
  .dump .r, .dump .ra { background: var(--m); border-radius: 3px; }
  .dump .r { box-shadow: -2px 0 0 var(--m), 2px 0 0 var(--m); }
  .dump.dim .r, .dump.dim .ra { background: var(--d); }
  .dump.dim .r { box-shadow: -2px 0 0 var(--d), 2px 0 0 var(--d); }
  .dump.dim i:not(.fh), .dump.dim u:not(.fh) { opacity: 0.45; }
  /* a byte no field holds, under the mouse, and its character */
  .dump .hl { background: var(--vscode-editor-hoverHighlightBackground); }
  /* a lit field: the selected one (fs) and the one under the mouse (fh, over it): the full colour,
     bold text that contrasts; its gaps filled by shadows; rounded at its ends on a line (sa sz, ha hz) */
  .dump .fs, .dump .fh { --f: var(--c); background: var(--f); color: var(--t); font-weight: 700; border-radius: 0; }
  .dump i.fs, .dump u.fs, .dump i.fh, .dump u.fh { opacity: 1; }
  /* the selected field while the mouse is on another one: dimmed by its colour, not by opacity (the
     filled gaps overlap a little, which would show as seams) */
  .dump.dim .fs:not(.fh) { --f: color-mix(in srgb, var(--c) 38%, var(--vscode-textCodeBlock-background, var(--vscode-editor-background)));
                           color: color-mix(in srgb, var(--vscode-editor-foreground, var(--vscode-foreground)) 60%, transparent); font-weight: inherit; }
  .dump i.fs, .dump i.fh { box-shadow: -0.6ch 0 0 var(--f), 0.6ch 0 0 var(--f); }
  .dump i.fs.sa, .dump i.fh.ha { box-shadow: -2px 0 0 var(--f), 0.6ch 0 0 var(--f); }
  .dump i.fs.sz, .dump i.fh.hz { box-shadow: -0.6ch 0 0 var(--f), 2px 0 0 var(--f); }
  .dump i.fs.sa.sz, .dump i.fh.ha.hz { box-shadow: -2px 0 0 var(--f), 2px 0 0 var(--f); }
  .dump .fs.sa, .dump .fh.ha { border-top-left-radius: 3px; border-bottom-left-radius: 3px; }
  .dump .fs.sz, .dump .fh.hz { border-top-right-radius: 3px; border-bottom-right-radius: 3px; }
  /* the byte under the mouse itself, in a lit field */
  .dump .fh.hl { outline: 1px solid var(--t); outline-offset: -1px; }
  body.vscode-high-contrast .dump .fh, body.vscode-high-contrast-light .dump .fh,
  body.vscode-high-contrast .dump .fs, body.vscode-high-contrast-light .dump .fs { outline: 1px solid var(--vscode-contrastActiveBorder); outline-offset: -1px; }
  /* where decoding stopped: red and framed, also on a band or a lit field */
  .dump .s { color: var(--vscode-errorForeground); font-weight: bold; outline: 1px solid var(--vscode-errorForeground); outline-offset: -1px; }
  .dump .fh.s, .dump .fs.s { color: var(--t); outline: 2px solid var(--vscode-errorForeground); outline-offset: -2px; }
  /* the card of the field under the mouse: under the dump, its height kept */
  .card { flex: none; box-sizing: border-box; height: calc(4 * 1.45em + 14px); margin-top: 6px; padding: 6px 10px; line-height: 1.45;
          border-radius: 4px; overflow: hidden; color: var(--vscode-editorHoverWidget-foreground, var(--vscode-foreground));
          background: var(--vscode-editorHoverWidget-background, var(--vscode-editor-background));
          border: 1px solid var(--vscode-editorHoverWidget-border, transparent); }
  .card .hint { color: var(--vscode-descriptionForeground); }
  .ct { display: flex; align-items: center; gap: 7px; font-weight: 600; white-space: nowrap; }
  .ct span:last-child, .cr span:last-child { overflow: hidden; text-overflow: ellipsis; }
  .sw { flex: none; width: 11px; height: 11px; border-radius: 2px; background: var(--c); }
  .cr { display: flex; gap: 8px; white-space: nowrap; }
  .cr span:first-child { flex: none; width: 3.4em; color: var(--vscode-descriptionForeground); }
  .cr span:last-child { font-family: var(--vscode-editor-font-family); font-size: var(--vscode-editor-font-size); }
  [hidden] { display: none !important; }
</style></head><body data-vscode-context='{"preventDefaultContextMenuItems":true}'>
<div id="note" class="note"></div>
<div id="cap" class="cap" hidden><div id="caption"></div><div id="decode" class="dec"></div></div>
<div id="box" class="box" hidden><div id="dump" class="dump" aria-label="The bytes of the selected message"></div></div>
<div id="card" class="card" hidden aria-live="polite"><div id="hint" class="hint">Put the mouse on a byte to see its field.</div>
  <div id="field" hidden><div class="ct"><span id="swatch" class="sw"></span><span id="title"></span></div><div id="rows"></div></div></div>
<span id="probe" class="probe" aria-hidden="true">${"0".repeat(64)}</span>
<script nonce="${nonceText}">
  ${PAGE_FUNCTIONS}
  const vscode = acquireVsCodeApi(), $ = id => document.getElementById(id);
  const box = $("box"), dump = $("dump");
  /** Lines built in one piece; the next piece comes in the next task. */
  const CHUNK = 256;
  /** A lit field lights at most this many bytes (a field of 64 KB stays light). */
  const HOVER_BYTES = 4096;
  /** The tones of the bands. */
  const TONES = ${TONES.length};
  let bytes = [], stop = -1, layout = null, width = -1, gen = 0, menu = null, resizing = false;
  /* The message shown (its key); the ranges of its fields (null until they come, and when its
     protocol has no position parser); its blocks (kept from the message before until they come:
     no flicker of the bands when the fields stay where they were); the field the session tab selected; the value and type of its fields (asked once). */
  let key = "", ranges = null, blocks = null, chosen = null, details = null, asked = "";

  function show(note) {
    $("note").textContent = note || ""; $("note").hidden = !note;
    $("cap").hidden = box.hidden = $("card").hidden = Boolean(note);
  }
  function boxWidth() { const s = getComputedStyle(box); return box.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight); }
  /** The bytes a line for the width now; the lines again only when that changes (or \`force\`). */
  function flow(force) {
    if (box.hidden) return;
    width = boxWidth();
    const next = bytesPerLine(width, $("probe").getBoundingClientRect().width / 64, offsetDigits(bytes.length));
    if (!force && layout && layout.n === next.n && layout.ascii === next.ascii) return;
    layout = next; draw();
  }
  function draw() {
    const my = ++gen, { n, ascii } = layout, digits = offsetDigits(bytes.length), top = box.scrollTop;
    const shown = blocks && blocks.owner.length === bytes.length ? blocks : null;
    hover(null);
    dump.textContent = "";
    if (!bytes.length) { dump.textContent = "(no bytes)"; return; }
    let o = 0;
    const piece = () => {
      if (my !== gen) return;
      const until = Math.min(bytes.length, o + CHUNK * n), lines = [];
      for (; o < until; o += n) lines.push(lineHtml(bytes, o, n, ascii, digits, stop, shown));
      const part = document.createElement("div");
      part.className = "c"; part.style.setProperty("--lines", String(lines.length)); part.innerHTML = lines.join("");
      dump.append(part);
      if (top && box.scrollTop < top) box.scrollTop = top;  // drawn again: where it was
      markChosen();
      if (o < bytes.length) setTimeout(piece, 0);
    };
    piece();
  }
  new ResizeObserver(() => {
    if (resizing) return;
    resizing = true;
    requestAnimationFrame(() => { resizing = false; if (!box.hidden && boxWidth() !== width) flow(false); });
  }).observe(box);

  /* The byte under the mouse and its character: both marked. */
  let lit = [];
  function cellOf(node) {
    const element = node && (node.nodeType === 1 ? node : node.parentElement), cell = element && element.closest("i, u");
    return cell && dump.contains(cell) ? cell : null;
  }
  /** The line of a cell, its place among the hex cells (or the characters) of the line, its byte. */
  function lineOf(cell) { return cell.closest(".l"); }
  function place(cell) { return [...lineOf(cell).getElementsByTagName(cell.tagName)].indexOf(cell); }
  function indexOf(cell) { return Number(lineOf(cell).dataset.o) + place(cell); }
  function light(cell) {
    for (const c of lit) c.classList.remove("hl");
    lit = [];
    if (!cell) return;
    const line = lineOf(cell), j = place(cell);
    lit = [line.getElementsByTagName("i")[j], line.getElementsByTagName("u")[j]].filter(Boolean);
    for (const c of lit) c.classList.add("hl");
  }

  /* A lit field: its cells get "fh" (under the mouse) or "fs" (selected in the tab), filled with
     the accent, and its ends on each line; at most HOVER_BYTES bytes, only lines drawn. */
  const lines = dump.getElementsByClassName("l");
  function mark(start, end, p) {
    const n = layout ? layout.n : 16, cells = [];
    const lit = p === "h" ? "fh" : "fs";
    for (let b = start; b < Math.min(end, start + HOVER_BYTES, bytes.length); b++) {
      const line = lines[Math.floor(b / n)];
      if (!line) break;  // not drawn yet
      const first = b === start || b % n === 0, last = b === end - 1 || b % n === n - 1 || b === bytes.length - 1;
      for (const c of [line.getElementsByTagName("i")[b % n], line.getElementsByTagName("u")[b % n]]) {
        if (!c) continue;
        c.classList.add(lit);
        if (first) c.classList.add(p + "a");
        if (last) c.classList.add(p + "z");
        cells.push(c);
      }
    }
    return cells;
  }
  function unmark(cells, p) { for (const c of cells) c.classList.remove(p === "h" ? "fh" : "fs", p + "a", p + "z"); }

  /* The field the session tab selected: lit as the one under the mouse, the rest not dimmed. */
  let chosenCells = [];
  function markChosen() {
    unmark(chosenCells, "s"); chosenCells = [];
    const r = ranges && chosen ? ranges.find(x => x.path === chosen) : null;
    if (!r) return;
    chosenCells = mark(r.start, r.end, "s");
  }

  /* The field under the mouse: the innermost one that holds the byte, lit; the rest dimmed; the card. */
  let hoverCells = [], hoverKey = "", hovered = null;
  function hover(cell) {
    if (!cell) {
      unmark(hoverCells, "h"); hoverCells = []; hoverKey = ""; hovered = null;
      dump.classList.remove("dim"); card(null); return;
    }
    const i = indexOf(cell), found = ranges ? fieldsAt(ranges, i) : null;
    const k = found && found.length ? found[0].start + "-" + found[0].end + "-" + found[0].path : "";
    if (k !== hoverKey) {
      unmark(hoverCells, "h"); hoverCells = []; hoverKey = k;
      if (k) hoverCells = mark(found[0].start, found[0].end, "h");
    }
    dump.classList.toggle("dim", Boolean(k));
    hovered = { found, i };
    card(hovered);
    if (k && key && asked !== key) { asked = key; vscode.postMessage({ type: "details", key }); }  // the values: once a message
  }
  function card(at) {
    $("hint").hidden = Boolean(at); $("field").hidden = !at;
    if (!at) return;
    const c = cardOf(at.found, at.i, details || undefined);
    $("swatch").hidden = !c.top;
    $("title").textContent = c.title; $("title").title = c.title;
    const rows = $("rows"); rows.textContent = "";
    for (const [label, text] of c.rows) {
      const row = document.createElement("div"), a = document.createElement("span"), b = document.createElement("span");
      row.className = "cr"; a.textContent = label; b.textContent = text; b.title = text;
      row.append(a, b); rows.append(row);
    }
  }
  dump.addEventListener("mouseover", event => {
    const cell = cellOf(event.target);
    // a gap between two bytes keeps what is shown (no flicker); the offsets end it
    if (!cell && event.target.nodeType === 1 && event.target.closest(".l") && !event.target.closest(".o")) return;
    light(cell); hover(cell);
  });
  dump.addEventListener("mouseleave", () => { light(null); hover(null); });

  /* The bytes a selection in the dump covers: from the cell where it starts to the cell where it
     ends (a hex cell or a character); null when nothing in the dump is selected. */
  function lastLeaf(node) { while (node.lastChild) node = node.lastChild; return node; }
  function edgeCell(container, offset, forward) {
    let node = container, own = true;
    if (container.nodeType === 1) {
      if (forward && offset < container.childNodes.length) node = container.childNodes[offset];
      else if (forward) { node = lastLeaf(container); own = false; }
      else if (offset > 0) node = lastLeaf(container.childNodes[offset - 1]);
      else own = false;
    }
    const cell = own ? cellOf(node) : null;
    if (cell) return cell;
    const walker = document.createTreeWalker(dump, NodeFilter.SHOW_ELEMENT,
      { acceptNode: n => n.tagName === "I" || n.tagName === "U" ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP });
    walker.currentNode = node;
    return forward ? walker.nextNode() : walker.previousNode();
  }
  function selected() {
    const selection = getSelection();
    if (!selection || !selection.rangeCount || selection.isCollapsed || !bytes.length) return null;
    const range = selection.getRangeAt(0);
    if (!range.intersectsNode(dump)) return null;
    const first = dump.contains(range.startContainer) ? edgeCell(range.startContainer, range.startOffset, true) : dump.querySelector("i, u");
    const all = dump.getElementsByTagName("i");
    const last = dump.contains(range.endContainer) ? edgeCell(range.endContainer, range.endOffset, false) : all[all.length - 1];
    if (!first || !last) return null;
    if (first !== last && (first.compareDocumentPosition(last) & Node.DOCUMENT_POSITION_PRECEDING)) return null;  // only spaces
    return selectedRange(indexOf(first), indexOf(last));
  }

  /* A right-click on the dump: its menu copies the range selected now, of these bytes. */
  box.addEventListener("contextmenu", () => {
    const [start, end] = selected() || [0, bytes.length];
    menu = { bytes, start, end };
    box.dataset.vscodeContext = JSON.stringify({ webviewSection: "dump", start, end, preventDefaultContextMenuItems: true });
  });

  window.addEventListener("message", event => {
    const m = event.data || {};
    if (m.type === "note") { gen++; bytes = []; key = ""; ranges = null; blocks = null; details = null; hover(null); dump.textContent = ""; show(m.text); return; }
    if (m.type === "ranges") {  // where the fields of the message are: its blocks, drawn again only when they differ
      if (m.key !== key) return;
      ranges = m.ranges;
      const next = fieldBlocks(ranges, bytes.length, TONES);
      if (sameBlocks(next, blocks)) { blocks = next; hover(null); markChosen(); } else { blocks = next; if (layout) draw(); }
      return;
    }
    if (m.type === "details") { if (m.key === key) { details = m; if (hovered) card(hovered); } return; }
    if (m.type === "field") { if (m.key === key) { chosen = m.path || null; markChosen(); } return; }
    if (m.type === "bytes") {
      $("caption").textContent = m.caption; $("decode").textContent = m.decode; $("decode").className = m.error ? "dec err" : "dec";
      bytes = parseHex(m.hex); stop = m.stop; chosen = m.field || null;
      if (m.key !== key) {
        key = m.key || ""; ranges = null; details = null; asked = "";
        const mine = key;  // blocks kept from the message before go when this message's do not come
        if (blocks) setTimeout(() => { if (key === mine && ranges === null && blocks) { blocks = null; if (layout) draw(); } }, 1000);
      }
      show("");
      flow(true);
      return;
    }
    if (m.type === "copy") {  // a menu item (the range of the right-click) or the title icon (now)
      const from = m.menu && menu ? menu.bytes : bytes;
      const [s0, e0] = m.menu && menu ? [Number.isInteger(m.start) ? m.start : menu.start, Number.isInteger(m.end) ? m.end : menu.end]
        : selected() || [0, bytes.length];
      const start = Math.max(0, Math.min(s0, from.length)), end = Math.max(start, Math.min(e0, from.length));
      vscode.postMessage({ type: "copied", format: m.format, count: end - start, text: copyBytesAs(from.slice(start, end), start, m.format) });
    }
  });
  vscode.postMessage({ type: "ready" });
</script></body></html>`;
}

function nonce() { return Math.random().toString(36).slice(2) + Date.now().toString(36); }

class BytesView {
  constructor() {
    /** @type {vscode.WebviewView | null} */ this.view = null;
    /** @type {any} the latest content: {path, n, record}, or null (no session tab active) */ this.content = null;
    /** @type {boolean} the page shows a message (not a note): there is something to copy */ this.shows = false;
    /** @type {any} */ this.timer = null;
    /** @type {(wanted: boolean) => void} told when the view is shown or hidden (SessionTabs) */ this.onWanted = () => {};
    /** @type {{back: () => void, until: number} | null} the session tab that keeps the keys after p */ this.giveBack = null;
    /** @type {((path: string, n: number) => Promise<any>) | null} asks the server where
        the fields of a message are (/api/field-ranges); SessionTabs gives it */ this.askRanges = null;
    /** @type {{key: string, ranges: any[] | null} | null} the ranges of the latest message asked */ this.ranges = null;
    /** @type {((path: string, n: number) => Promise<string>) | null} the card: the message as the
        session tab asks it (/api/message, as text); SessionTabs gives it */ this.askMessage = null;
    /** @type {((protocol: string) => Promise<any>) | null} the card: the types of a protocol's
        fields (/api/schema); SessionTabs gives it */ this.askSchema = null;
    /** @type {{key: string, answer: any} | null} the value and type of the fields of the latest message asked */ this.details = null;
    /** @type {Map<string, {at: number, types: Promise<any>}>} the types of each protocol, kept SCHEMA_MS */ this.schemas = new Map();
  }
  /** @param {vscode.WebviewView} view */
  resolveWebviewView(view) {
    this.view = view;
    view.webview.options = { enableScripts: true, localResourceRoots: [] };
    view.webview.html = bytesHtml(nonce(), view.webview.cspSource);
    view.webview.onDidReceiveMessage(m => {
      if (m && m.type === "ready") { this.draw(); this.focusBack(); }
      if (m && m.type === "copied") this.copied(m);
      if (m && m.type === "details") this.sendDetails(String(m.key));
    });
    view.onDidChangeVisibility(() => this.onWanted(view.visible));
    view.onDidDispose(() => { if (this.view === view) { this.view = null; this.shows = false; } this.onWanted(false); });
    this.onWanted(view.visible);
  }
  /** Whether the pages must send the bytes: the view is shown. */
  get wanted() { return Boolean(this.view && this.view.visible); }
  /** A new content; drawn after BYTES_MS, only the latest. */
  set(content) {
    this.content = content;
    if (this.timer) return;
    this.timer = setTimeout(() => { this.timer = null; this.draw(); }, BYTES_MS);
  }
  draw() {
    if (!this.view) return;
    const shown = bytesContent(this.content);
    this.shows = !shown.note;
    this.view.webview.postMessage(shown.note ? { type: "note", text: shown.note } : { type: "bytes", ...shown });
    if (!shown.note) this.sendRanges(shown.key);
  }
  /** The ranges of the fields of the message drawn, asked once a message (only for
      the one drawn: the view draws at most every BYTES_MS). No position parser, or a server
      without the request: none, and the page shows no label. */
  sendRanges(key) {
    const view = this.view, content = this.content;
    if (!view || !key || !this.askRanges) return;
    if (this.ranges && this.ranges.key === key) {  // answered (sent again: the page may be new), or on its way
      if (this.ranges.ranges) view.webview.postMessage({ type: "ranges", key, ranges: this.ranges.ranges });
      return;
    }
    const asked = this.ranges = { key, ranges: null };
    this.askRanges(content.path, Number(content.n)).then(answer => {
      if (this.ranges !== asked || !answer || !answer.available || !Array.isArray(answer.ranges)) return;
      asked.ranges = answer.ranges;
      if (this.view && rangesKey(this.content) === key) this.view.webview.postMessage({ type: "ranges", key, ranges: asked.ranges });
    }, () => {});
  }
  /** The card under the dump: the decoded fields of the message drawn and the types of its
      protocol, asked when the page first has the mouse on a field of that message (once a
      message: not for every message drawn). A failed request leaves that row out of the card. */
  sendDetails(key) {
    const view = this.view, content = this.content;
    if (!view || !key || rangesKey(content) !== key || !this.askMessage) return;
    if (this.details && this.details.key === key) {  // answered (sent again: the page may be new), or on its way
      if (this.details.answer) view.webview.postMessage(this.details.answer);
      return;
    }
    const asked = this.details = { key, answer: null };
    const message = this.askMessage(content.path, Number(content.n)).then(text => {
      const record = (exactJson(text) || {}).record || {};
      return record.fields || record.partial_fields || null;
    }, () => null);
    Promise.all([message, this.typesOf(protocolOfPath(content.path))]).then(([fields, types]) => {
      if (this.details !== asked) return;
      asked.answer = { type: "details", key, fields, types };
      if (this.view && rangesKey(this.content) === key) this.view.webview.postMessage(asked.answer);
    });
  }
  /** The types of the fields of `protocol` (schemaTypes), null without; kept SCHEMA_MS. */
  typesOf(protocol) {
    if (!protocol || !this.askSchema) return Promise.resolve(null);
    const known = this.schemas.get(protocol);
    if (known && Date.now() - known.at < SCHEMA_MS) return known.types;
    const types = this.askSchema(protocol).then(answer => schemaTypes(answer && answer.fields), () => null);
    this.schemas.set(protocol, { at: Date.now(), types });
    return types;
  }
  /** The session tab selected the field `field` of the session `path`: lit when it shows that session. */
  selectField(path, field) {
    if (!this.content || this.content.path !== path) return;
    this.content = { ...this.content, field };
    if (this.view && this.shows) this.view.webview.postMessage({ type: "field", key: rangesKey(this.content), path: field });
  }
  /** Copy as `format`: from the menu of the dump (`ctx`: the range of the right-click), else (the
      title icon) the bytes selected now or all. The page makes the text (it has the bytes it
      shows); `copied` puts it on the clipboard. */
  copy(format, ctx) {
    if (!this.view || !this.shows) { vscode.window.showInformationMessage("SIRR: the Bytes view shows no message."); return; }
    const menu = Boolean(ctx && ctx.webviewSection === "dump");
    this.view.webview.postMessage({ type: "copy", format, menu, start: menu ? ctx.start : undefined, end: menu ? ctx.end : undefined });
  }
  async copied(m) {
    await vscode.env.clipboard.writeText(String(m.text));
    vscode.window.setStatusBarMessage(`$(check) ${copiedText(Number(m.count) || 0, String(m.format))}`, COPIED_MS);
  }
  /** p / Show bytes: the view comes forward; the keys stay with the session tab (`back` gives it
      the focus). Visible already: shown without the focus. Else VS Code can only open it with the
      focus (`.focus`), and when its page loads later, VS Code gives that page the focus then: so
      the focus goes back at once, and again when the page has loaded (focusBack). */
  async reveal(back) {
    if (this.view && this.view.visible) { this.view.show(true); return; }
    this.giveBack = { back, until: Date.now() + GIVE_BACK_UNTIL_MS };
    await vscode.commands.executeCommand(`${VIEW_ID}.focus`);
    back();
  }
  /** The page of the view has loaded: the focus goes back to the session tab, now and once more
      GIVE_BACK_MS later; only after a reveal of p, and only for a short time after it. */
  focusBack() {
    const give = this.giveBack; this.giveBack = null;
    if (!give || Date.now() > give.until) return;
    give.back();
    setTimeout(give.back, GIVE_BACK_MS);
  }
}

/** The Copy as commands of the view (its menu and its title icon). */
function registerBytesCommands(context, view) {
  for (const [command, format] of Object.entries(COPY_COMMANDS)) {
    context.subscriptions.push(vscode.commands.registerCommand(command, ctx => view.copy(format, ctx)));
  }
}

module.exports = { VIEW_ID, BYTES_MS, COPY_FORMATS, COPY_COMMANDS, parseHex, copyBytesAs, offsetDigits, lineChars, bytesPerLine,
  selectedRange, lineHtml, topOf, fieldBlocks, sameBlocks, lineRuns, pathDepth, fieldsAt, valueAt, fieldValueText, genericPath, typeOf,
  bytesText, cardOf, ACCENT, ACCENT_LIGHT, INK, TONES, bandsCss,
  protocolOfPath, schemaTypes, exactJson, rangesKey, bytesCaption, decodeLine, bytesLines, bytesContent, copiedText,
  bytesHtml, BytesView, registerBytesCommands };
