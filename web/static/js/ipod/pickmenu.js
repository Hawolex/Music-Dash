// A small menu under a button: pick one of a few items. Resolves with the
// picked item's value, or undefined when dismissed (a press elsewhere, Escape,
// the page scrolling, the window resizing or the route changing).
// Items: { value, label, note?, icon?, checked? } (checked shows a tick).
// With `onPick` the menu can stay up while several items are ticked on and off.

import { h, icon } from "../dom.js";

const WIDTH = 260;
const GAP = 4;    // between the anchor and the menu
const EDGE = 8;   // closest the menu gets to the edge of the screen

// The menu that is open now (only one at a time): its anchor and how to dismiss it.
let current = null;

/** Where the menu goes, in viewport pixels: under the anchor, or over it when
 *  `above` is asked for or the menu would run past the bottom and there is
 *  more room over the anchor. Always kept inside the screen. */
function place(r, height, above) {
  const under = window.innerHeight - r.bottom - GAP - EDGE;
  const over = r.top - GAP - EDGE;
  const up = above || (height > under && over > under);
  const top = up ? r.top - GAP - height : r.bottom + GAP;
  return {
    top: Math.max(EDGE, Math.min(top, window.innerHeight - EDGE - height)),
    left: Math.max(EDGE, Math.min(r.left, window.innerWidth - WIDTH - EDGE)),
  };
}

/** Show the menu under `anchor` (over it with `above`), with an optional title
 *  line. Arrow keys, Home and End move between the items. Returns a promise of
 *  the picked item's value, or undefined when the menu was dismissed. A menu
 *  that is already open closes first; asked for by the same anchor again (a
 *  second click on its button), that is all that happens.
 *
 *  `onPick(value)` (optional, may be async) runs on every pick. When it returns
 *  the list of values that are ticked now, the menu stays open and shows those
 *  ticks; when it returns nothing, the menu closes as usual. */
export function pickMenu(anchor, items, { title = null, above = false, onPick = null } = {}) {
  const again = current?.anchor === anchor;
  current?.dismiss();
  if (again) return Promise.resolve(undefined);
  return new Promise((resolve) => {
    const menu = h("div.pick-menu", { role: "menu" },
      title ? h("div.pick-menu-title", title) : null,
      items.map((it) => h("button.pick-menu-item", {
        type: "button", role: it.checked === undefined ? "menuitem" : "menuitemcheckbox",
        "aria-checked": it.checked === undefined ? null : String(!!it.checked),
        onclick: () => pick(it.value),
      }, it.icon ? icon(it.icon) : null, h("span", it.label), it.note ? h("span.ipod-muted", it.note) : null)));
    document.body.append(menu);
    const { top, left } = place(anchor.getBoundingClientRect(), menu.offsetHeight, above);
    Object.assign(menu.style, { top: `${top + window.scrollY}px`, left: `${left + window.scrollX}px` });

    const buttons = [...menu.querySelectorAll("button")];
    // Move the focus `step` items on, wrapping round at both ends. With the
    // focus outside the menu, down starts at the first item and up at the last.
    const move = (step) => {
      const at = buttons.indexOf(document.activeElement);
      const next = at < 0 ? (step > 0 ? 0 : buttons.length - 1) : (at + step + buttons.length) % buttons.length;
      buttons[next]?.focus();
    };
    const keys = {
      ArrowDown: () => move(1),
      ArrowUp: () => move(-1),
      Home: () => buttons[0]?.focus(),
      End: () => buttons.at(-1)?.focus(),
      Escape: () => { done(undefined); anchor.focus?.(); },
      Tab: () => done(undefined),
    };
    // Any press outside closes it (a right-click or a touch too, not only a click).
    // A press on the anchor is left to the anchor: its click asks for the menu again.
    const onDown = (ev) => { if (!menu.contains(ev.target) && !anchor.contains(ev.target)) done(undefined); };
    // Run the menu's own keys (capture phase, before the page's shortcuts). Tab
    // closes the menu and then moves on as usual; the other keys are kept from
    // the page behind, so Escape closes the menu and nothing else.
    const onKey = (ev) => {
      const act = keys[ev.key];
      if (!act) return;
      if (ev.key !== "Tab") { ev.preventDefault(); ev.stopPropagation(); }
      act();
    };
    // The page moved under the menu (a scroll inside the menu itself does not count).
    const onScroll = (ev) => { if (!menu.contains(ev.target)) done(undefined); };
    const dismiss = () => done(undefined);
    // Listeners after the click that opened the menu has finished bubbling.
    const timer = setTimeout(() => {
      document.addEventListener("pointerdown", onDown, true);
      document.addEventListener("keydown", onKey, true);
      document.addEventListener("scroll", onScroll, true);
      window.addEventListener("resize", dismiss);
      window.addEventListener("hashchange", dismiss);
    }, 0);
    let picking = false;
    // An item was chosen: close with its value, or (onPick gave the ticks) stay
    // open and show them. One pick at a time: a click during a slow onPick is dropped.
    async function pick(value) {
      if (picking) return;
      picking = true;
      let ticked = null;
      try { ticked = onPick ? await onPick(value) : null; } finally { picking = false; }
      if (!Array.isArray(ticked)) return done(value);
      buttons.forEach((b, i) => {
        if (b.hasAttribute("aria-checked")) b.setAttribute("aria-checked", String(ticked.includes(items[i].value)));
      });
    }
    // Close the menu, drop its listeners and resolve with `value` (undefined: dismissed).
    function done(value) {
      clearTimeout(timer);
      document.removeEventListener("pointerdown", onDown, true);
      document.removeEventListener("keydown", onKey, true);
      document.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("hashchange", dismiss);
      if (current?.dismiss === dismiss) current = null;
      menu.remove();
      resolve(value);
    }
    current = { anchor, dismiss };
    buttons[0]?.focus();
  });
}
