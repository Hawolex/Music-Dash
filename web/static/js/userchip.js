// The account row: avatar, name and an "admin" tag.
//
// Two places mount it (app.js): the rail foot on desktop, where clicking opens
// a small menu with "Your profile", "Keyboard shortcuts" and "Log out"; and the phones' More sheet
// (`variant: "sheet"`), where the row is a link to the profile page with a
// separate log-out button, because a pop-up menu inside a bottom sheet would
// fall off the screen.

import { avatar } from "./avatar.js";
import { currentUser, logout, onUserChange } from "./auth.js";
import { h, icon, mount } from "./dom.js";
import { pickMenu } from "./ipod/pickmenu.js";
import { showShortcuts } from "./shortcuts.js";

/** Open the small menu above the rail chip and act on the choice: go to the
 *  profile page, list the keyboard shortcuts, or log out. */
async function openMenu(btn, u) {
  const picked = await pickMenu(btn, [
    { value: "profile", label: "Your profile", icon: "user-circle" },
    { value: "keys", label: "Keyboard shortcuts", icon: "keyboard" },
    { value: "logout", label: "Log out", icon: "sign-out" },
  ], { title: u.name, above: !btn.closest(".topbar") });   // the rail's chip sits at the bottom, the top bar's at the top
  if (picked === "profile") location.hash = "#/profile";
  else if (picked === "keys") showShortcuts();
  else if (picked === "logout") logout();
}

const nameAndRole = (u) => h("span.user-chip-text",
  h("span.user-chip-name", u.name),
  u.is_admin ? h("span.user-chip-role", "admin") : null);

/** The desktop chip: one button (avatar, name, admin tag) that opens the menu. */
function railChip(u) {
  return h("button.user-chip-btn", {
    type: "button", "aria-haspopup": "menu", "aria-label": `${u.name}: profile and log out`,
    onclick: (ev) => openMenu(ev.currentTarget, u),
  }, avatar(u.name, "sm"), nameAndRole(u), icon("caret-up-down"));
}

/** The row in the phones' More sheet: a link to the profile page and a separate log-out button. */
function sheetRow(u) {
  return [
    h("a.user-chip-btn", { href: "#/profile", "data-nav": "profile" },
      avatar(u.name, "sm"), nameAndRole(u), h("span.user-chip-hint", "Your profile"), icon("caret-right")),
    h("button.icon-btn.user-chip-logout", { type: "button", "aria-label": "Log out", title: "Log out", onclick: logout },
      icon("sign-out")),
  ];
}

/** Keep `el` (a #user-chip container) in step with the logged-in user. */
export function bindUserChip(el, { variant = "rail" } = {}) {
  if (!el) return;
  // Show the row for user u; hide and empty the container when nobody is logged in.
  const paint = (u) => {
    if (!u) { el.hidden = true; el.replaceChildren(); return; }
    el.hidden = false;
    mount(el, variant === "sheet" ? sheetRow(u) : railChip(u));
  };
  onUserChange(paint);
  paint(currentUser());
}
