// Profile page, "Music apps" panel: a Subsonic/OpenSubsonic app password for
// phone players such as Substreamer. A single-sign-on user has no web password
// those apps could use, so they generate a dedicated one here (shown once); a
// user who has a password can use that one instead with the app's plain/legacy
// auth. The Subsonic API itself is served under /rest (see app/subsonic/).

import { api } from "../api.js";
import { ssoName } from "../auth.js";
import { h, icon, mount, toast } from "../dom.js";

/** Copy `text` to the clipboard and say so; falls back to a toast on failure. */
function copy(text, what) {
  if (!navigator.clipboard) return;
  navigator.clipboard.writeText(text).then(() => toast(`${what} copied`), () => toast("Could not copy"));
}

/** One labelled, read-only value with a copy button (server URL, user name, password). */
function credRow(label, value) {
  const field = h("input.input", { type: "text", readonly: true, value, "aria-label": label,
    onfocus: (e) => e.target.select() });
  return h("label.field", h("span", label),
    h("div.app-cred", field,
      navigator.clipboard ? h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => copy(value, label) }, icon("copy")) : null));
}

/** The panel element for `me` (a USER object). */
export function appsSection(me) {
  const body = h("div.app-body");
  const serverUrl = location.origin;

  // Draw the just-generated credentials: server, user name and the password,
  // which is shown this once only, with a short how-to for the app.
  const showPassword = (password) => {
    mount(body,
      h("p.app-note", icon("check-circle"),
        h("span", "Your app password (copy it now — it is shown only once):")),
      credRow("Server", serverUrl),
      credRow("Username", me.name),
      credRow("Password", password),
      h("p.ipod-muted", "In Substreamer (or another Subsonic app): add a server, paste these three, and connect."));
  };

  // Generate (or replace) the app password and show it. The button is disabled
  // while the request is in flight so a double click cannot make two.
  const generate = async (btn) => {
    btn.disabled = true;
    try {
      const { password } = await api.post("account/app-password", {});
      showPassword(password);
    } catch (err) {
      toast(err.message);
      btn.disabled = false;
    }
  };

  // Remove the stored app password, then go back to the "none yet" view.
  const remove = async (btn) => {
    btn.disabled = true;
    try {
      await api.del("account/app-password");
      toast("App password removed");
      paint({ available: true, set: false });
    } catch (err) {
      toast(err.message);
      btn.disabled = false;
    }
  };

  // Paint the resting state from the status {available, set}: a Generate (or
  // Regenerate + Remove) button when app passwords are on, else the fallback
  // advice — use your normal password, or ask an admin to set MD_SECRET_KEY.
  const paint = (st) => {
    const genBtn = h("button.btn.btn-primary.btn-small", { type: "button" },
      icon("key"), st.set ? "Generate a new one" : "Generate app password");
    genBtn.onclick = () => generate(genBtn);
    const rows = [credRow("Server", serverUrl), credRow("Username", me.name)];

    if (!st.available) {
      mount(body,
        me.has_password
          ? h("p.ipod-muted", "Sign in to the app with your user name and your normal password, using the app's plain or legacy authentication.")
          : h("p.ipod-muted", `You sign in with ${ssoName()} and have no password, and app passwords are turned off here (an admin can set MD_SECRET_KEY).`));
      return;
    }
    mount(body,
      ...rows,
      st.set ? h("p.ipod-muted", icon("check-circle"), h("span", "An app password is set. Generate a new one if you lost it (the old one stops working).")) : null,
      me.has_password ? h("p.ipod-muted", "Or sign in with your normal password using the app's plain/legacy auth.") : null,
      h("div.app-actions",
        genBtn,
        st.set ? h("button.btn.btn-ghost.btn-small", { type: "button", onclick: (e) => remove(e.currentTarget) }, icon("trash"), "Remove") : null));
  };

  // Load the current status; a failure leaves a short note rather than nothing.
  api.get("account/app-password")
    .then(paint)
    .catch(() => mount(body, h("p.ipod-muted", "Could not load the app-password status.")));

  return h("section.ipod-panel",
    h("h2.section-title", icon("device-mobile-speaker"), "Music apps"),
    h("p.ipod-muted", "Play your library on your phone with a Subsonic app (Substreamer, play:Sub, DSub and others)."),
    body);
}
