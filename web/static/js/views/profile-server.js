// Profile → Server (admins): a short panel that leads to Server settings
// (#/server, views/server.js), where the settings themselves are.
//
// Also the "Show the tour again" button, for every user.

import { api } from "../api.js";
import { h, icon } from "../dom.js";
import { startTour } from "../tour.js";

/** The Server panel for an admin: where the server settings are now. */
export function serverSection() {
  return h("section.ipod-panel",
    h("h2.section-title", icon("sliders-horizontal"), "Server"),
    h("p.ipod-muted", "Switches and values for everyone on this server: music apps, deleting and sorting, the internet, iPod copies and more."),
    h("div.app-actions", h("a.btn.btn-ghost.btn-small", { href: "#/server" }, icon("sliders-horizontal"), "Server settings")));
}

/** A small panel with the "Show the tour again" button (every user). */
export function tourSection() {
  return h("section.ipod-panel.tour-again",
    h("p.ipod-muted", "New here, or want a reminder of where things are?"),
    h("button.btn.btn-ghost.btn-small", { type: "button", onclick: async () => {
      try { await api.post("auth/tour", { done: false }); } catch { /* the tour still runs */ }
      location.hash = "#/home";
      setTimeout(startTour, 400);
    } }, icon("compass"), "Show the tour again"));
}
