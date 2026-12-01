// @ts-check
/* The outlines that need no server: a rules file's sections, a .ksy's seq and types. VS Code's
   own Outline and breadcrumbs show them (src/outline.js); SIRR Details has no Outline of its
   own since D-34 rule 7. */
"use strict";

const { ruleSection } = require("../helpers");  // One reading of a section header

/** The outline without the server: a rules file's sections or a .ksy's seq and types. Pure. */
function localOutline(text, fileName) {
  const name = String(fileName).toLowerCase();
  return name.endsWith(".rules.ini") ? rulesOutline(text) : name.endsWith(".ksy") ? ksyOutline(text) : null;
}

/** `[field #label]` sections of a rules file with their keys. Pure. */
function rulesOutline(text) {
  const out = [];
  let current = null;
  text.split(/\r?\n/).forEach((raw, index) => {
    const line = raw.trim();
    const section = ruleSection(line);
    if (section) {
      current = { label: section.path, detail: section.label || "", line: index, icon: "symbol-field", children: [] };
      out.push(current);
    } else if (current && line && !line.startsWith(";") && !line.startsWith("#") && line.includes("=")) {
      const key = line.slice(0, line.indexOf("=")).trim();
      current.children.push({ label: key, detail: line.slice(line.indexOf("=") + 1).trim(), line: index, icon: "symbol-property" });
    }
  });
  return out;
}

/** The `seq` ids and the `types` of a .ksy, from its lines: no YAML parser is needed for an
    outline (ids are `- id: name` lines, types the keys indented under `types:`). Pure. */
function ksyOutline(text) {
  const out = [];
  const lines = text.split(/\r?\n/);
  let section = null, sectionIndent = -1, typeIndent = -1, typeNode = null, seqOwner = null;
  const root = { label: "seq", detail: "", line: 0, icon: "symbol-structure", children: [] };
  lines.forEach((raw, index) => {
    if (!raw.trim() || raw.trim().startsWith("#")) return;
    const indent = raw.search(/\S/), line = raw.trim();
    const key = /^([A-Za-z_][\w-]*):\s*(.*)$/.exec(line);
    if (indent === 0 && key) { section = key[1]; sectionIndent = 0; typeNode = null; if (section === "seq") { root.line = index; seqOwner = root; } return; }
    if (section === "types") {
      if (key && (typeIndent < 0 || indent === typeIndent)) {
        typeIndent = indent;
        typeNode = { label: key[1], detail: "type", line: index, icon: "symbol-class", children: [] };
        seqOwner = typeNode;
        out.push(typeNode);
        return;
      }
      if (key && key[1] === "seq") { seqOwner = typeNode; return; }
    }
    const id = /^-\s*id:\s*(\S+)/.exec(line);
    if (id && seqOwner && (section === "seq" || section === "types")) {
      const type = /\btype:\s*(\S+)/.exec(lines.slice(index + 1, index + 6).join("\n"));
      seqOwner.children.push({ label: id[1], detail: type ? type[1] : "", line: index, icon: "symbol-field" });
    }
  });
  return root.children.length ? [root, ...out] : out;
}

module.exports = { rulesOutline, ksyOutline, localOutline };
