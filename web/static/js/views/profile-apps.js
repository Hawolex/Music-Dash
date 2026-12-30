// Profile page, "Music apps" panel: a Subsonic/OpenSubsonic app password for
// phone players such as Substreamer. Apps sign in only with this dedicated
// password, generated here and shown once; the web password never works there.
// The Subsonic API itself is served under /rest (see app/subsonic/).
// Apps that still sign in with an earlier app password are listed here, with a
// way to clear the list once they have the new one.

import { api } from "../api.js";
import { h, icon, mount, toast } from "../dom.js";
import { ago } from "../format.js";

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
      navigator.clipboard ? h("button.btn.btn-ghost.btn-small", { type: "button", "aria-label": `Copy ${label.toLowerCase()}`, title: `Copy ${label.toLowerCase()}`, onclick: () => copy(value, label) }, icon("copy")) : null));
}

/** The warning about apps that still use an old app password (`apps` from the
 *  status), with a "Done" button that clears it; null when there are none. */
function oldApps(apps, onDone) {
  if (!apps?.length) return null;
  const done = h("button.btn.btn-ghost.btn-small", { type: "button" }, icon("check"), "Done");
  done.onclick = async () => {
    done.disabled = true;
    try {
      await api.del("account/old-apps");
      onDone();
    } catch (err) {
      toast(err.message);
      done.disabled = false;
    }
  };
  return h("div.app-old", { role: "status" },
    h("p.app-old-title", icon("warning-circle"), h("span", apps.length > 1 ? "These apps use an old app password" : "This app uses an old app password")),
    h("ul.app-old-list", apps.map((a) => h("li", h("b", a.client), h("span.ipod-muted", ` · last tried ${ago(a.last_at)}`)))),
    h("p.ipod-muted", apps.length > 1
      ? "They cannot sign in, but they do not lock you out either. Enter your app password in them (generate a new one if you do not have it), then press Done."
      : "It cannot sign in, but it does not lock you out either. Enter your app password in it (generate a new one if you do not have it), then press Done."),
    done);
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

  // Paint the resting state from the status {available, set, stale}: a Generate
  // (or Regenerate + Remove) button when app passwords are on, else a note that
  // apps cannot sign in here. `stale`: the stored one no longer works here.
  const paint = (st) => {
    const genBtn = h("button.btn.btn-primary.btn-small", { type: "button" },
      icon("key"), st.set || st.stale ? "Generate a new one" : "Generate app password");
    genBtn.onclick = () => generate(genBtn);
    const rows = [credRow("Server", serverUrl), credRow("Username", me.name)];

    if (!st.available) {
      mount(body, h("p.ipod-muted", "App passwords are not available on this server, so music apps cannot sign in."));
      return;
    }
    mount(body,
      st.apps_on === false ? h("p.ipod-muted", icon("warning-circle"), h("span", "Music apps are switched off on this server, so they cannot sign in. An admin can switch them on in Server settings.")) : null,
      oldApps(st.old_apps, () => paint({ ...st, old_apps: [] })),
      ...rows,
      st.set ? h("p.ipod-muted", icon("check-circle"), h("span", "An app password is set. Generate a new one if you lost it (the old one stops working).")) : null,
      st.stale ? h("p.ipod-muted", icon("warning-circle"), h("span", "Your app password no longer works here. Make a new one and enter it in your apps.")) : null,
      h("div.app-actions",
        genBtn,
        st.set || st.stale ? h("button.btn.btn-ghost.btn-small", { type: "button", onclick: (e) => remove(e.currentTarget) }, icon("trash"), "Remove") : null));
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
