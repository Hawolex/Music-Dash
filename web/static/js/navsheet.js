// The "More" sheet on phones: the fifth tab of the bottom bar opens a panel
// with the pages that do not fit as tabs, the account row and the theme switch.
// Closes on a tap outside, Escape, a navigation, or when the window grows into
// the desktop layout (where the rail shows everything and the sheet is never used).

const DESKTOP = "(min-width: 861px)";

/** Wire `sheet` (#nav-sheet) to its opener `btn` (#nav-more). */
export function bindNavSheet(sheet, btn) {
  if (!sheet || !btn) return;
  let lastFocus = null;

  // Show the sheet, remember what had the focus and move the focus into the sheet.
  const open = () => {
    lastFocus = document.activeElement;
    sheet.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    document.addEventListener("keydown", onKey);
    // Focus the current page's link when there is one, otherwise the first.
    (sheet.querySelector("[aria-current]") || sheet.querySelector("a, button"))?.focus();
  };
  // Hide the sheet and give the focus back to what had it before the sheet opened.
  const close = () => {
    if (sheet.hidden) return;
    sheet.hidden = true;
    btn.setAttribute("aria-expanded", "false");
    document.removeEventListener("keydown", onKey);
    if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
  };
  const onKey = (ev) => { if (ev.key === "Escape") close(); };

  btn.addEventListener("click", () => (sheet.hidden ? open() : close()));
  sheet.addEventListener("click", (ev) => {
    // The scrim, or anything inside the panel that leads somewhere (links, the theme switch).
    if (ev.target.closest("[data-sheet-close], a[href]")) close();
  });
  window.addEventListener("hashchange", close);
  matchMedia(DESKTOP).addEventListener("change", (mq) => { if (mq.matches) close(); });
}
