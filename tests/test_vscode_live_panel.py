"""D-55: the message panel of the session tab is updated in place.

A draw makes the panel's blocks as before (each with a key: a field's path), and panelReconcile
keeps the elements of the last draw: a block with the same html is not touched, one with another
html is changed in place (morph), blocks come and go only where the keys changed. anchorTake and
anchorShift keep the block at the top of the panel where it is. The pure functions of
media/session.js run in macOS's JavaScriptCore shell (skipped elsewhere) on small fake nodes that
log every change; the page itself is checked as text, and in Chromium by test_viewer_browser.py."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

VSCODE = Path(__file__).resolve().parent.parent / "vscode"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
PAGE = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
needs_jsc = pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")

# Nodes enough for panelReconcile and morph: every change goes to LOG.
FAKE_DOM = r"""
const LOG = [];
class N {
  constructor(type, name, value) { this.nodeType = type; this.nodeName = name; this._v = value === undefined ? null : value;
    this.childNodes = []; this.parentNode = null; this.attrs = new Map(); }
  get nodeValue() { return this._v; }
  set nodeValue(v) { LOG.push(["text", this._v, v]); this._v = v; }
  get attributes() { return [...this.attrs].map(([name, value]) => ({ name, value })); }
  hasAttribute(n) { return this.attrs.has(n); }
  getAttribute(n) { return this.attrs.has(n) ? this.attrs.get(n) : null; }
  setAttribute(n, v) { LOG.push(["attr", n, v]); this.attrs.set(n, String(v)); }
  removeAttribute(n) { LOG.push(["unattr", n]); this.attrs.delete(n); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get nextSibling() { if (!this.parentNode) return null; const s = this.parentNode.childNodes; return s[s.indexOf(this) + 1] || null; }
  _out() { if (this.parentNode) { const s = this.parentNode.childNodes; s.splice(s.indexOf(this), 1); this.parentNode = null; } }
  insertBefore(n, ref) { n._out(); const i = ref ? this.childNodes.indexOf(ref) : this.childNodes.length;
    this.childNodes.splice(i, 0, n); n.parentNode = this; LOG.push(["insert", label(n)]); return n; }
  appendChild(n) { return this.insertBefore(n, null); }
  removeChild(n) { LOG.push(["remove", label(n)]); n._out(); return n; }
  replaceChild(n, old) { LOG.push(["replace", label(old), label(n)]); const i = this.childNodes.indexOf(old); n._out();
    this.childNodes[i] = n; n.parentNode = this; old.parentNode = null; return old; }
}
const label = n => n.nodeType === 3 ? JSON.stringify(n._v) : n.attrs.get("data-k") || n.nodeName;
function h(tag, attrs, ...kids) {
  const el = new N(1, tag.toUpperCase());
  for (const [k, v] of Object.entries(attrs || {})) el.attrs.set(k, String(v));
  for (const kid of kids) { const c = typeof kid === "string" ? new N(3, "#text", kid) : kid; el.childNodes.push(c); c.parentNode = el; }
  return el;
}
function html(n) {
  if (n.nodeType === 3) return n._v;
  return `<${n.nodeName.toLowerCase()}${[...n.attrs].map(([k, v]) => ` ${k}="${v}"`).join("")}>${n.childNodes.map(html).join("")}</${n.nodeName.toLowerCase()}>`;
}
// A field's row as the panel draws it (the value, the old value while lit, the chart button).
const field = (path, value, cls = "", old = null) => h("div", { class: `f ${cls}`, "data-k": path, "data-path": path },
  h("span", { class: "tw" }), h("span", { class: "k" }, path), h("span", { class: "v" }, value),
  ...(old === null ? [] : [h("span", { class: "old" }, `← ${old}`)]), h("span", { class: "acts" }, h("button", { "data-a": "chart" }, "∿")));
const branch = (path, open, count) => h("div", { class: "f", "data-k": path, "data-branch": path },
  h("span", { class: "tw" }, open ? "⌄" : "›"), h("span", { class: "k" }, path), h("span", { class: "v mut" }, `${count} items`));
const row = (key, node) => ({ key, node, html: html(node) });
const make = r => r.node;
// One draw: the box and its kept elements; returns the stats (LOG emptied before).
function draw(box, state, rows) {
  LOG.length = 0;
  const done = m.panelReconcile(box, state.kept, rows, make, (el, r) => m.morph(el, r.node));
  state.kept = done.kept;
  return done.stats;
}
const kids = box => box.childNodes.map(label);
"""


def _panel(expression: str) -> Any:
    """media/session.js in jsc without acquireVsCodeApi (only its pure functions load); `m` its
    exports, with the fake nodes above."""
    script = ("const module = { exports: {} };\n" + PAGE + "\nconst m = module.exports;\n" + FAKE_DOM
              + f"\nprint(JSON.stringify({expression}));")
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_jsc
def test_the_same_rows_touch_nothing() -> None:
    got = _panel("""(() => {
      const box = h("div"), state = { kept: new Map() };
      const rows = () => [row("info", h("div", { "data-k": "info" }, "12:00 · 40 bytes")), row("b header", branch("header", true, 0)),
                          row("f header.sequence", field("header.sequence", "7")), row("f status", field("status", "ok"))];
      const first = draw(box, state, rows()), els = [...box.childNodes];
      const again = draw(box, state, rows());
      return { first, again, log: LOG, same: box.childNodes.every((el, i) => el === els[i]), kids: kids(box) };
    })()""")
    assert got["first"] == {"made": 4, "patched": 0, "removed": 0, "moved": 0}
    assert got["again"] == {"made": 0, "patched": 0, "removed": 0, "moved": 0}
    assert got["log"] == [] and got["same"] is True
    assert got["kids"] == ["info", "header", "header.sequence", "status"]


@needs_jsc
def test_one_value_changed_changes_only_that_value() -> None:
    got = _panel("""(() => {
      const box = h("div"), state = { kept: new Map() };
      draw(box, state, [row("f a", field("a", "1")), row("f b", field("b", "2")), row("f c", field("c", "3"))]);
      const els = [...box.childNodes], value = els[1].childNodes[2], text = value.childNodes[0], button = els[1].childNodes[3].childNodes[0];
      const stats = draw(box, state, [row("f a", field("a", "1")), row("f b", field("b", "5")), row("f c", field("c", "3"))]);
      const one = { stats, log: [...LOG], same: box.childNodes.every((el, i) => el === els[i]),
                    parts: [els[1].childNodes[2] === value, value.childNodes[0] === text, els[1].childNodes[3].childNodes[0] === button],
                    html: html(box.childNodes[1]) === html(field("b", "5")) };
      // lit: the class changes and the old value comes in; then the light goes and the old value with it
      const lit = draw(box, state, [row("f a", field("a", "1")), row("f b", field("b", "6", "chg", "5")), row("f c", field("c", "3"))]);
      const litLog = [...LOG], litHtml = html(box.childNodes[1]) === html(field("b", "6", "chg", "5"));
      const out = draw(box, state, [row("f a", field("a", "1")), row("f b", field("b", "6")), row("f c", field("c", "3"))]);
      return { one, lit, litLog, litHtml, out, outLog: [...LOG], outHtml: html(box.childNodes[1]) === html(field("b", "6")),
               still: box.childNodes[1] === els[1] && els[1].childNodes[2] === value,
               button: els[1].childNodes[3].childNodes[0] === button };
    })()""")
    one = got["one"]
    assert one["stats"] == {"made": 0, "patched": 1, "removed": 0, "moved": 0}
    assert one["log"] == [["text", "2", "5"]]  # only the text of the value
    assert one["same"] is True and one["parts"] == [True, True, True] and one["html"] is True
    assert got["lit"] == {"made": 0, "patched": 1, "removed": 0, "moved": 0}
    # the old value goes in before the chart button, which stays; then it goes out again
    assert got["litLog"] == [["attr", "class", "f chg"], ["text", "5", "6"], ["insert", "SPAN"]]
    assert got["out"] == {"made": 0, "patched": 1, "removed": 0, "moved": 0}
    assert got["outLog"] == [["attr", "class", "f "], ["remove", "SPAN"]]
    assert got["litHtml"] is True and got["outHtml"] is True and got["still"] is True and got["button"] is True


@needs_jsc
def test_an_array_longer_or_shorter_inserts_or_removes_rows_in_place() -> None:
    got = _panel("""(() => {
      const box = h("div"), state = { kept: new Map() };
      const rows = n => [row("b xs", branch("xs", true, n)), ...Array.from({ length: n }, (_, i) => row(`f xs[${i}]`, field(`xs[${i}]`, String(i)))),
                         row("f last", field("last", "z"))];
      draw(box, state, rows(2));
      const els = [...box.childNodes];
      const longer = draw(box, state, rows(3)), longerLog = [...LOG], afterLonger = kids(box);
      const kept = [0, 1, 2, 3].map(i => box.childNodes[[0, 1, 2, 4][i]] === els[i]);
      const shorter = draw(box, state, rows(1)), shorterLog = [...LOG], afterShorter = kids(box);
      return { longer, longerLog, afterLonger, kept, shorter, shorterLog, afterShorter,
               keptShort: box.childNodes[0] === els[0] && box.childNodes[1] === els[1] && box.childNodes[2] === els[3] };
    })()""")
    assert got["longer"] == {"made": 1, "patched": 1, "removed": 0, "moved": 0}  # the branch's "3 items"
    assert got["longerLog"] == [["text", "2 items", "3 items"], ["insert", "xs[2]"]]  # one row in, before `last`
    assert got["afterLonger"] == ["xs", "xs[0]", "xs[1]", "xs[2]", "last"] and got["kept"] == [True] * 4
    assert got["shorter"] == {"made": 0, "patched": 1, "removed": 2, "moved": 0}
    assert got["shorterLog"] == [["text", "3 items", "1 items"], ["remove", "xs[1]"], ["remove", "xs[2]"]]
    assert got["afterShorter"] == ["xs", "xs[0]", "last"] and got["keptShort"] is True


@needs_jsc
def test_a_branch_closed_and_another_structure() -> None:
    got = _panel("""(() => {
      const box = h("div"), state = { kept: new Map() };
      draw(box, state, [row("b s", branch("s", true, 2)), row("f s[0]", field("s[0]", "a")), row("f s[1]", field("s[1]", "b")), row("f t", field("t", "c"))]);
      const t = box.childNodes[3];
      const closed = draw(box, state, [row("b s", branch("s", false, 2)), row("f t", field("t", "c"))]), closedKids = kids(box);
      // the keys in another order (another message structure): elements move, none is made again
      const moved = draw(box, state, [row("f t", field("t", "c")), row("b s", branch("s", false, 2))]);
      // what else is in the box (the structure, an error drawn as html) goes; nothing kept: all made
      const box2 = h("div", {}, h("div", { "data-k": "note" }, "No message yet."));
      const fresh = draw(box2, { kept: new Map() }, [row("f t", field("t", "c"))]);
      // a block that cannot be changed in place (another element): a new one, the old one out
      const box3 = h("div"), s3 = { kept: new Map() };
      draw(box3, s3, [row("x", h("div", { "data-k": "x" }, "1"))]);
      const swapped = draw(box3, s3, [row("x", h("p", { "data-k": "x" }, "2"))]);
      return { closed, closedKids, same: box.childNodes[0] === t, moved, kids: kids(box), fresh, freshKids: kids(box2),
               swapped, swappedKids: box3.childNodes.map(n => n.nodeName) };
    })()""")
    assert got["closed"] == {"made": 0, "patched": 1, "removed": 2, "moved": 0} and got["closedKids"] == ["s", "t"]
    assert got["moved"] == {"made": 0, "patched": 0, "removed": 0, "moved": 1} and got["kids"] == ["t", "s"] and got["same"] is True
    assert got["fresh"] == {"made": 1, "patched": 0, "removed": 1, "moved": 0} and got["freshKids"] == ["t"]
    assert got["swapped"] == {"made": 1, "patched": 0, "removed": 1, "moved": 0} and got["swappedKids"] == ["P"]


@needs_jsc
def test_morph_makes_a_node_as_its_model_without_replacing_it() -> None:
    got = _panel("""(() => {
      const el = h("div", { class: "f", title: "a", "data-x": "1" }, h("span", {}, "k"), h("b", {}, "v"));
      LOG.length = 0;
      const ok = m.morph(el, h("div", { class: "f on", title: "a", style: "x" }, h("span", {}, "k"), h("i", {}, "w"), "tail"));
      const log = [...LOG];
      return { ok, log, html: html(el), other: m.morph(h("div"), h("span")), text: m.morph(new N(3, "#text", "a"), new N(3, "#text", "b")) };
    })()""")
    assert got["ok"] is True and got["other"] is False and got["text"] is True
    assert got["html"] == '<div class="f on" title="a" style="x"><span>k</span><i>w</i>tail</div>'
    assert ["unattr", "data-x"] in got["log"] and ["attr", "class", "f on"] in got["log"] and ["attr", "style", "x"] in got["log"]
    assert ["attr", "title", "a"] not in got["log"]  # an attribute the same: not written
    assert ["replace", "B", "I"] in got["log"]


@needs_jsc
def test_the_block_at_the_top_keeps_its_place() -> None:
    got = _panel("""(() => {
      // blocks 20 px high from y=0; the box's top edge at y=50 (the panel scrolled by 50): the third block (40..60) is seen first
      const keys = ["info", "w one", "f a", "f b", "f c"], tops = keys.map((_, i) => i * 20);
      const anchor = m.anchorTake(keys, i => tops[i], i => tops[i] + 20, 50);
      // after the draw a warning line more above: every block 20 px lower
      const lower = new Map(keys.map((k, i) => [k, tops[i] + 20]));
      const shift = m.anchorShift(anchor, k => lower.has(k) ? lower.get(k) : null, 50);
      // the block at the top gone (its row closed): the next one seen keeps its place
      const gone = new Map([["info", 0], ["f b", 40], ["f c", 60]]);
      const next = m.anchorShift(anchor, k => gone.has(k) ? gone.get(k) : null, 50);
      // a warning line less above: 20 px up
      const up = m.anchorShift(anchor, k => lower.has(k) ? lower.get(k) - 40 : null, 50);
      return { anchor, shift, next, up, none: m.anchorShift(anchor, () => null, 50), max: m.anchorTake(keys, i => tops[i], i => tops[i] + 20, 0, 2).length,
               edge: m.anchorTake(keys, i => tops[i], i => tops[i] + 20, 60)[0] };
    })()""")
    assert got["anchor"][0] == {"key": "f a", "offset": -10}  # 10 px of it above the edge
    assert [a["key"] for a in got["anchor"]] == ["f a", "f b", "f c"]
    assert got["shift"] == 20 and got["up"] == -20
    assert got["next"] == -20  # f b was 10 px below the edge, now 10 px above it: 20 px back
    assert got["none"] == 0 and got["max"] == 2
    assert got["edge"] == {"key": "f b", "offset": 0}  # a block that ends at the edge is not seen


def test_the_message_panel_is_drawn_in_place() -> None:
    draw = PAGE[PAGE.index("function drawMessageNow() {"):PAGE.index("function branchHas(")]
    assert "$(\"msg\").innerHTML" not in draw and "msgPut(blocks, !F.scroll && (P.drawnFor === n || (S.live && S.follow)));" in draw
    assert draw.index("msgPut(") < draw.index("findDraw();")
    put = PAGE[PAGE.index("  function msgPut(blocks, keepPlace) {"):PAGE.index("  function branchHas(")]
    assert "panelReconcile(box, P.kept, blocks, b => parsed.get(b.key), (el, b) => morph(el, parsed.get(b.key)))" in put
    assert "anchorTake(" in put and "anchorShift(" in put and "box.scrollTop += shift;" in put
    # every other write of the panel goes through msgHtml, which forgets the kept elements
    assert PAGE.count('$("msg").innerHTML') == 1 and 'function msgHtml(html) { P.kept = new Map();' in PAGE
    tree = PAGE[PAGE.index("  function tree(value, path, depth, prev, warned, add) {"):PAGE.index("  /* ---------------- actions")]
    assert "add(`b ${p}`, `<div class=\"f${findMark(p)}\"" in tree and "add(`f ${p}`, `<div class=\"f ${bad ? \"bad\"" in tree


# D-55, the warning lines: the warnings of the message are one line, always there ----------------

WARNINGS = '[{field: "samples[0].value", message: "11 is above max 10"}, {field: "samples[1].value", message: "12 is above max 10"}]'


@needs_jsc
def test_the_warnings_are_one_line_with_none_one_or_many() -> None:
    got = _panel(f"""(() => {{
      const two = {WARNINGS};
      return {{ none: m.warningsLine([], false), missing: m.warningsLine(undefined, true), one: m.warningsLine(two.slice(0, 1), false),
               closed: m.warningsLine(two, false), open: m.warningsLine(two, true),
               cut: m.warningsLine([{{field: "a<b", message: "x \\"y\\" & z"}}], false), noMenu: m.NO_MENU }};
    }})()""")
    no_menu = 'data-vscode-context="{&quot;preventDefaultContextMenuItems&quot;:true}"'
    assert got["noMenu"] == '{"preventDefaultContextMenuItems":true}'
    assert got["none"] == got["missing"] == (f'<button class="wline none" data-a="warnings" {no_menu} aria-disabled="true"'
                                             ' title="This message has no warnings"><span class="n">No warnings</span></button>')
    assert got["closed"] == (f'<button class="wline w" data-a="warnings" {no_menu} aria-expanded="false" title="Show the 2 warnings of this message">'
                             '<span class="n">⚠ 2 warnings ▸</span><span class="lb">samples[0].value: 11 is above max 10</span></button>')
    assert got["open"] == (f'<button class="wline w" data-a="warnings" {no_menu} aria-expanded="true" title="Hide the 2 warnings">'
                           '<span class="n">⚠ 2 warnings ⌄</span></button>')  # the list below says the rest
    assert '<span class="n">⚠ 1 warning ▸</span>' in got["one"]
    assert '<span class="lb">a&lt;b: x &quot;y&quot; &amp; z</span>' in got["cut"]
    assert "data-path" not in got["closed"] and "webviewSection" not in got["closed"]  # not the menu of a field


@needs_jsc
def test_the_warnings_line_is_changed_in_place_from_message_to_message() -> None:
    # The line of a message with 2 warnings, then with none, then with 2 again: the same element (a
    # focused line keeps its focus), only its text and attributes change.
    got = _panel(f"""(() => {{
      const two = {WARNINGS}, box = h("div"), state = {{ kept: new Map() }};
      const parse = s => {{  // the button's html as fake nodes (attributes in order, two spans at most)
        const [, attrs, inner] = s.match(/^<button ([^>]*)>(.*)<\\/button>$/);
        const el = h("button"); for (const [, k, v] of attrs.matchAll(/([\\w-]+)="([^"]*)"/g)) el.attrs.set(k, v);
        for (const [, cls, text] of inner.matchAll(/<span class="(\\w+)">([^<]*)<\\/span>/g)) {{ const c = h("span", {{ class: cls }}, text); el.childNodes.push(c); c.parentNode = el; }}
        return el;
      }};
      const line = w => row("warnings", parse(m.warningsLine(w, false))), first = row("f a", field("a", "1"));
      draw(box, state, [line(two), first]);
      const el = box.childNodes[0];
      const none = draw(box, state, [line([]), first]), noneHtml = html(el), noneSame = box.childNodes[0] === el;
      const back = draw(box, state, [line(two), first]);
      return {{ none, noneHtml, noneSame, back, backSame: box.childNodes[0] === el, kids: box.childNodes.length }};
    }})()""")
    assert got["none"] == {"made": 0, "patched": 1, "removed": 0, "moved": 0} and got["noneSame"] is True
    assert 'class="wline none"' in got["noneHtml"] and "aria-expanded" not in got["noneHtml"] and "No warnings" in got["noneHtml"]
    assert got["back"] == {"made": 0, "patched": 1, "removed": 0, "moved": 0} and got["backSame"] is True and got["kids"] == 2


def test_the_page_draws_the_warnings_line() -> None:
    draw = PAGE[PAGE.index("function drawMessageNow() {"):PAGE.index("function branchHas(")]
    assert 'add("warnings", warningsLine(r.warnings, S.warnOpen));' in draw
    assert ("if (S.warnOpen) (r.warnings || []).forEach(w => { add(`w ${w.field} ${w.message}`, "
            "`<div class=\"alert w\">⚠ ${esc(w.field)}: ${esc(w.message)}</div>`); });") in draw
    assert draw.index('add("info"') < draw.index('add("warnings"') < draw.index('if (r.error) add("error"')
    assert "warnOpen: saved.warnOpen === true," in PAGE  # closed by default; kept in the tab's state
    click = PAGE[PAGE.index('else if (act === "warnings") {'):PAGE.index('else if (act === "follow")')]
    assert 'if (a.getAttribute("aria-disabled") === "true") return;' in click
    assert "S.warnOpen = !S.warnOpen; vscode.setState({ ...(vscode.getState() || {}), warnOpen: S.warnOpen }); drawMessage();" in click
    css = (VSCODE / "media" / "session.css").read_text(encoding="utf-8")
    line = css[css.index(".wline {"):css.index(".wline .lb")]
    assert "height: 22px; box-sizing: border-box;" in line and "white-space: nowrap;" in line  # one line, as high in each case
    assert ".wline.w { color: var(--warn);" in css and ".wline .lb { min-width: 0; overflow: hidden; text-overflow: ellipsis;" in css
