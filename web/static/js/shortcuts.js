// The keyboard shortcuts box: "?" anywhere (not while typing) lists every key
// the site answers to. The keys themselves live where they act (player.js,
// app.js, coverflow.js, tracktable.js, the SQL console).

import { customBox } from "./dialog.js";
import { h } from "./dom.js";

const KEYS = [
  ["Anywhere", [
    [["/"], "Search"],
    [["Space"], "Play or pause"],
    [["Shift", "→"], "Next song"],
    [["Shift", "←"], "Previous song"],
    [["Esc"], "Close a menu or box"],
    [["?"], "This list"],
  ]],
  ["Song lists", [
    [["Double-click"], "Play the song"],
    [["↑", "↓"], "Previous or next song (Tab into the list first)"],
    [["Menu"], "The song's menu, for the song with the focus"],
    [["Right-click"], "The song's menu"],
    [["Ctrl", "click"], "Pick more songs"],
    [["Shift", "click"], "Pick a run of songs"],
  ]],
  ["Cover Flow", [
    [["←", "→"], "Previous or next album"],
    [["Page Up", "Page Down"], "Ten albums back or on"],
    [["Enter"], "Open the album"],
  ]],
  ["SQL console", [
    [["Ctrl", "Enter"], "Run the query"],
  ]],
];

/** Show the list of keyboard shortcuts. */
export function showShortcuts() {
  return customBox({
    title: "Keyboard shortcuts",
    cancelLabel: "Close",
    build: () => ({
      body: h("div.keys", KEYS.map(([group, rows]) => h("section",
        h("h3.keys-title", group),
        h("dl.keys-list", rows.map(([keys, what]) => [
          h("dt", keys.map((k) => h("kbd", k))),
          h("dd", what),
        ]))))),
    }),
  });
}

let open = false;
// "?" opens the list, once at a time; not while typing in a field.
document.addEventListener("keydown", async (e) => {
  if (e.key !== "?" || e.ctrlKey || e.metaKey || e.altKey || open) return;
  if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
  e.preventDefault();
  open = true;
  try { await showShortcuts(); } finally { open = false; }
});
