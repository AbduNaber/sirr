// @ts-check
/* SIRR's own icons (D-38 point 13): flat coloured SVGs in media/icons/,
   16×16, for SIRR's things in the trees, on the tabs and as the languages' file icons. Buttons
   stay codicons. A tree row names an own icon as "sirr-NAME" (any other name is a codicon).
   An icon whose colour is too pale on a light theme has a darker "NAME-light.svg". Colour is
   never the only sign: the state is in the row's text too ("listening", "▷ sending"). */
"use strict";

/** The own icons: name → whether it has a "-light" variant. */
const ICONS = Object.freeze({
  protocol: false,     // a protocol (Protocols)
  ksy: false,          // a .ksy schema (Kaitai Struct)
  hexpat: false,       // a .hexpat (ImHex Pattern)
  rules: true,         // a rules file (*.rules.ini)
  "saved-run": false,  // a saved run (Monitor)
  "port-idle": false,  // a line of a saved run that does not listen
  "port-live": false,  // a port that listens
  recording: false,    // a session recorded now (Recordings, the live tab)
  session: false,      // a recorded session (Recordings, Recent, an ended tab)
  sending: true,       // a send that runs (Send, the send form)
  "saved-send": true,  // a saved send (Send)
  "send-idle": false,  // a send line or form that does not send now (Send)
  "run-folder": false, // the folder of a run's sessions (Recordings)
  "not-saved": false,  // the group of runs or sends that no saved file holds (Monitor, Send)
});

const PREFIX = "sirr-";

/** The own icon's name of a tree row's icon ("sirr-port-live" → "port-live"), or null for a codicon. Pure. */
function ownIcon(icon) {
  if (typeof icon !== "string" || !icon.startsWith(PREFIX)) return null;
  const name = icon.slice(PREFIX.length);
  return Object.prototype.hasOwnProperty.call(ICONS, name) ? name : null;
}

/** The files of an own icon, relative to the extension's folder: { light, dark }. Pure. */
function iconFiles(name) {
  if (!Object.prototype.hasOwnProperty.call(ICONS, name)) throw new Error(`no SIRR icon ${name}`);
  return { light: `media/icons/${ICONS[name] ? `${name}-light` : name}.svg`, dark: `media/icons/${name}.svg` };
}

/** { light, dark } Uris of an own icon under `root` (the extension's Uri), for iconPath. */
function iconUris(vscode, root, name) {
  const files = iconFiles(name);
  return { light: vscode.Uri.joinPath(root, ...files.light.split("/")), dark: vscode.Uri.joinPath(root, ...files.dark.split("/")) };
}

/** D-44: SIRR's own icons in place of codicons (media/icons/ui/NAME.svg, named as the codicon they
    replace), for buttons, menu items, Quick Picks and tree rows: name → whether it has a "-light" file.
    Only a status bar message keeps a codicon (VS Code takes nothing else there). */
const UI_ICONS = Object.freeze({
  "add": true,
  "broadcast": false,
  "checklist": true,
  "circle-slash": true,
  "close": true,
  "cloud-upload": true,
  "collapse-all": true,
  "copy": true,
  "debug-stop": false,
  "edit": true,
  "error": false,
  "export": true,
  "expand-all": true,
  "eye": true,
  "file-binary": true,
  "file-code": true,
  "folder-opened": true,
  "graph": true,
  "history": true,
  "link-external": true,
  "list-unordered": true,
  "new-file": true,
  "notebook": true,
  "open-preview": true,
  "output": true,
  "play": false,
  "refresh": true,
  "save": false,
  "send": true,
  "split-horizontal": true,
  "stop-circle": false,
  "symbol-array": true,
  "symbol-class": false,
  "symbol-enum": true,
  "symbol-enum-member": true,
  "symbol-field": true,
  "symbol-misc": true,
  "symbol-namespace": true,
  "symbol-null": true,
  "symbol-property": true,
  "symbol-structure": false,
  "symbol-variable": true,
  "sync": true,
  "terminal": true,
  "tools": true,
  "trash": false,
  "warning": true,
  "window": true,
});

/** The files of a UI icon, relative to the extension's folder: { light, dark }; null when there is none. Pure. */
function uiIconFiles(name) {
  if (!Object.prototype.hasOwnProperty.call(UI_ICONS, name)) return null;
  return { light: `media/icons/ui/${UI_ICONS[name] ? `${name}-light` : name}.svg`, dark: `media/icons/ui/${name}.svg` };
}

/** { light, dark } Uris of a UI icon under `root`, for iconPath; null when there is none. */
function uiIconUris(vscode, root, name) {
  const files = uiIconFiles(name);
  if (!files) return null;
  return { light: vscode.Uri.joinPath(root, ...files.light.split("/")), dark: vscode.Uri.joinPath(root, ...files.dark.split("/")) };
}

module.exports = { ICONS, PREFIX, ownIcon, iconFiles, iconUris, UI_ICONS, uiIconFiles, uiIconUris };
