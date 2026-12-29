// Shuffle and repeat as buttons. The queue panel has had both as actions; the
// Future theme shows them in the player bar and on the start page as well.

import { h, icon, mount, toast } from "./dom.js";
import { cycleRepeat, onQueueChange, queueState, shuffleUpcoming } from "./player.js";

const REPEAT_LABEL = { off: "Repeat off", all: "Repeat all", one: "Repeat one" };

/** Shuffle what comes after the playing song, and say so; with fewer than two
 *  songs waiting there is nothing to shuffle. */
function shuffleNow() {
  const { items, index } = queueState();
  if (items.length - index - 1 < 2) { toast("Nothing to shuffle: fewer than two songs are up next"); return; }
  shuffleUpcoming();
  toast("Shuffled what is up next");
}

/** Show the repeat mode on a button: the icon ("once" for one song), pressed
 *  while a mode is on, and the mode as its label. */
function paintRepeat(btn) {
  const { repeat } = queueState();
  mount(btn, icon(repeat === "one" ? "repeat-once" : "repeat"));
  btn.setAttribute("aria-pressed", String(repeat !== "off"));
  btn.setAttribute("aria-label", REPEAT_LABEL[repeat]);
  btn.title = `${REPEAT_LABEL[repeat]} (click to change)`;
}

/** Wire the two buttons of the player bar; the repeat button follows the mode
 *  wherever it is changed. */
export function bindModeButtons(shuffleBtn, repeatBtn) {
  shuffleBtn.addEventListener("click", shuffleNow);
  repeatBtn.addEventListener("click", () => toast(REPEAT_LABEL[cycleRepeat()]));
  onQueueChange(() => paintRepeat(repeatBtn));
  paintRepeat(repeatBtn);
}

/** A fresh [shuffle, repeat] pair of buttons showing the current mode, for a
 *  view that repaints itself when the queue changes (the start page). */
export function modeButtons() {
  const shuffle = h("button.icon-btn", { type: "button", "aria-label": "Shuffle what is up next", title: "Shuffle what is up next", onclick: shuffleNow }, icon("shuffle"));
  const repeat = h("button.icon-btn", { type: "button", onclick: () => toast(REPEAT_LABEL[cycleRepeat()]) });
  paintRepeat(repeat);
  return [shuffle, repeat];
}
