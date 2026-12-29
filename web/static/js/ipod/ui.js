// Small presentational pieces of the iPod page: the "browser can't do this"
// notice, the eject reminder and the progress block.

import { h, icon } from "../dom.js";
import { bytes, num, plural } from "../format.js";

/**
 * Shown when window.showDirectoryPicker is missing. Chrome only exposes the
 * File System Access API in secure contexts (https:// or http://localhost);
 * Music Dash is normally opened over plain http on a LAN address.
 */
export function unsupportedNotice() {
  const origin = location.origin;
  const secure = window.isSecureContext;
  // A <details> so the explanation can be folded away once read; open at first,
  // and the browser remembers when it was folded.
  const FOLDED_KEY = "md.ipod.noticeFolded";
  const el = h("details.ipod-notice", { role: "note", open: localStorage.getItem(FOLDED_KEY) !== "1" || null,
    ontoggle: (ev) => localStorage.setItem(FOLDED_KEY, ev.target.open ? "0" : "1") },
    h("summary.ipod-notice-head",
      icon("warning-circle"),
      h("h2.ipod-notice-title", "This browser cannot write to the iPod from here"),
      icon("caret-down")),
    h("div.ipod-notice-body",
      h("p", "iPod sync uses the File System Access API. It exists only in Chrome and Edge on a computer, " +
        "and only on pages opened over https:// or http://localhost."),
      secure
        ? h("p", "Open Music Dash in Chrome or Edge on a Windows, macOS or Linux computer.")
        : h("p", `This page is opened over plain http (${origin}), so Chrome hides the API. To allow it for this server:`),
      secure ? null : h("ol.ipod-steps",
        h("li", "In Chrome open ", h("code.ipod-code", "chrome://flags/#unsafely-treat-insecure-origin-as-secure"),
          " (in Edge: ", h("code.ipod-code", "edge://flags/#unsafely-treat-insecure-origin-as-secure"), ")."),
        h("li", "Set it to Enabled and type ", h("code.ipod-code", origin), " in its text box."),
        h("li", "Press Relaunch, then come back to this page."),
      ),
      h("p.ipod-muted", "Songs can still be queued with \"Add to iPod\"; the queue is kept on the server and synced from a computer that can."),
    ),
  );
  return el;
}

/** The reminder shown after a sync: eject the iPod before unplugging it. */
export function ejectNote() {
  return h("p.ipod-eject", icon("eject", "fill"),
    h("span", h("strong", "Eject before unplugging"), " (Safely Remove Hardware in the taskbar, or Eject on the drive in Explorer), " +
      "so the song list is written out completely."));
}

const PHASES = {
  reading: "Reading the iPod's song list…",
  planning: "Checking which songs are already on the iPod…",
  podcasts: "Checking podcasts…",
  backup: "Backing up the iTunesDB…",
  removing: "Removing tracks first, to free space…",
  writing: "Writing the new song list…",
  cleanup: "Deleting removed songs…",
  artwork: "Adding cover art…",
  done: "Done.",
};

/** Progress block: el.update(progress) repaints it. */
export function progressBlock() {
  const bar = h("progress.ipod-progress-bar", { max: 1, value: 0 });
  const text = h("p.ipod-progress-text");
  const el = h("div.ipod-progress", { hidden: true, "aria-live": "polite" }, bar, text);
  el.update = (p) => {
    el.hidden = false;
    if (p.phase === "copy") {
      bar.max = p.total;
      bar.value = p.n - 1;
      text.textContent = `${p.convert ? "Converting and copying" : "Copying"} ${num(p.n)} of ${num(p.total)}: ${p.name}` +
        (p.bytes ? ` (${bytes(p.bytes)} so far)` : "");
    } else {
      if (p.phase === "done" || p.phase === "writing" || p.phase === "cleanup") { bar.max = 1; bar.value = p.phase === "done" ? 1 : 0.98; }
      else bar.removeAttribute("value"); // indeterminate while reading
      text.textContent = PHASES[p.phase] || "";
      if (p.phase === "artwork" && p.images) text.textContent += ` ${plural(p.images, "cover")} so far`;
    }
  };
  el.reset = () => { el.hidden = true; bar.max = 1; bar.value = 0; text.textContent = ""; };
  return el;
}
