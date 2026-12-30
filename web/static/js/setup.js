// The setup screen on a new server, shown before anything else.
//
// mode "account": nobody can log in yet. Step 1 makes the first admin (name,
// password, e-mail) through POST /api/auth/setup, which also logs this browser
// in; the server only accepts it in the first 15 minutes after the web
// container started (setup.py). Then the same steps as mode "steps":
//   Internet — which lookups may send names to other services (saved at once),
//   Library  — the scan's progress and what .env switches on (read only),
//   Look     — the theme for this browser.
// Finish marks the setup done (POST /api/settings/setup-done).
//
// mode "steps": the admin's password came from MD_ADMIN_PASSWORD, so the
// account step is skipped. Like the login screen, this is an overlay above the
// shell, not a route.

import { api } from "./api.js";
import { h, icon, mount, withReveal } from "./dom.js";
import { num } from "./format.js";
import { startWave } from "./loginwave.js";
import { THEMES, currentTheme, setTheme } from "./theme.js";

const GUIDE = "https://github.com/Hawolex/Music-Dash/blob/main/docs/install.md";
const STEP_NAMES = ["Your account", "Internet", "Your library", "Look"];

/**
 * Show the setup screen. Resolves with the logged-in user once Finish is
 * pressed (for mode "account" the user made in step 1; for "steps" `me`), or
 * with null when someone else finished step 1 first: then the caller shows the login.
 */
export function showSetup({ mode, secondsLeft = 0, me = null }) {
  return new Promise((resolve) => {
    const steps = mode === "account" ? [account, internet, library, look] : [internet, library, look];
    const names = mode === "account" ? STEP_NAMES : STEP_NAMES.slice(1);
    let index = 0;
    let user = me;
    let stopTimers = () => {};

    const counter = h("p.setup-count");
    const body = h("div.setup-body");
    const card = h("div.login-card.setup-card",
      h("div.login-brand",
        h("picture.brand-mark", { "aria-hidden": "true" },
          h("source", { srcset: "/static/img/logo-mark-still.svg", media: "(prefers-reduced-motion: reduce)" }),
          h("img", { src: "/static/img/logo-mark.svg", alt: "", width: "18", height: "30" })),
        h("span.brand-word", { id: "setup-title" }, "Music Dash")),
      counter, body);
    const overlay = h("div.login", { role: "dialog", "aria-modal": "true", "aria-labelledby": "setup-title" }, card);
    document.body.append(overlay);
    const stopWave = startWave(overlay);   // the same moving sound wave as the login screen
    document.body.classList.add("is-locked");
    for (const el of document.body.children) if (el !== overlay) el.inert = true;

    /** Take the overlay away and give the page back. */
    const close = () => {
      stopTimers();
      stopWave();
      overlay.remove();
      document.body.classList.remove("is-locked");
      for (const el of document.body.children) el.inert = false;
    };
    /** Draw step `i`, after stopping the timers of the step before. */
    const show = (i) => {
      stopTimers();
      stopTimers = () => {};
      index = i;
      mount(counter, `Step ${i + 1} of ${steps.length} · ${names[i]}`);
      steps[i]({ body, next, back: i > (mode === "account" ? 1 : 0) ? () => show(index - 1) : null,
        last: i === steps.length - 1, secondsLeft, setUser: (u) => { user = u; },
        alreadyDone: () => { close(); resolve(null); },
        onStop: (fn) => { stopTimers = fn; } });
      body.querySelector("input, button.btn-primary")?.focus();
    };
    /** Go on to the next step, or finish after the last one. */
    async function next() {
      if (index < steps.length - 1) return show(index + 1);
      try { await api.post("settings/setup-done", {}); } catch { /* shown again next login; nothing lost */ }
      close();
      resolve(user);
    }
    show(0);
  });
}

// ---------------------------------------------------------------- pieces

/** A labelled text field. */
const field = (label, input, hint) => h("label.field", h("span", label), input, hint ? h("small.setup-hint", hint) : null);

/** The error line under a form; `say(message)` shows it, `say(null)` hides it. */
function errorLine() {
  const el = h("p.login-error", { role: "alert", hidden: true });
  el.say = (message) => {
    el.hidden = !message;
    mount(el, message ? [icon("warning-circle"), h("span", message)] : []);
  };
  return el;
}

/** The row of buttons at the bottom of a step. */
const actions = (back, primary) => h("div.setup-actions",
  back ? h("button.btn.btn-ghost", { type: "button", onclick: back }, icon("arrow-left"), "Back") : h("span"),
  primary);

/** "14:32" for a number of seconds. */
const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

// ---------------------------------------------------------------- steps

/** Step: the first admin's name, password (twice) and e-mail, with the time left to do it. */
function account({ body, next, secondsLeft, setUser, alreadyDone, onStop }) {
  const name = h("input.input", { type: "text", value: "admin", autocomplete: "username", autocapitalize: "off", spellcheck: "false" });
  const pass = h("input.input", { type: "password", autocomplete: "new-password" });
  const again = h("input.input", { type: "password", autocomplete: "new-password" });
  const email = h("input.input", { type: "email", autocomplete: "email", placeholder: "Optional" });
  const err = errorLine();
  const submit = h("button.btn.btn-primary.login-submit", { type: "submit" }, "Create account");
  const timer = h("p.setup-timer");
  const form = h("form.login-form", { novalidate: true, onsubmit: send },
    field("Name", name), field("Password", withReveal(pass), "At least 10 characters."), field("Password again", withReveal(again)),
    field("E-mail", email, "Only needed for single sign-on. You can add it later."), err, submit);

  let left = secondsLeft;
  /** Once a second: show the time left, or close the form when it has run out. */
  const tick = () => {
    if (left > 0) { mount(timer, icon("clock"), h("span", `Setup closes in ${clock(left)}`)); left -= 1; return; }
    closed();
  };
  /** The window has closed: lock the form and say how to open it again. */
  const closed = () => {
    clearInterval(handle);
    for (const el of form.elements) el.disabled = true;
    timer.classList.add("is-closed");
    mount(timer, icon("lock"), h("span", "Setup is closed for safety. On the server, run ",
      h("code", "docker compose restart web"), " and reload this page."));
  };
  const handle = setInterval(tick, 1000);
  onStop(() => clearInterval(handle));
  tick();

  mount(body,
    h("p.login-sub", "Welcome! Make the account you will manage Music Dash with."),
    timer, form,
    h("p.setup-hint", "Upgraded from an older Music Dash and expected your account here? Don't make a new one: " +
      "your old data was not found. ", h("a", { href: `${GUIDE}#upgrading-from-v0291226`, target: "_blank", rel: "noopener" }, "See what to do"), "."));

  /** Check the two passwords match, then make the account; a 403 means the window closed meanwhile. */
  async function send(ev) {
    ev.preventDefault();
    if (pass.value.length < 10) return err.say("Use at least 10 characters for the password.");
    if (pass.value !== again.value) return err.say("The two passwords are not the same.");
    err.say(null);
    submit.disabled = true;
    try {
      const r = await api.post("auth/setup", { name: name.value.trim(), password: pass.value, email: email.value.trim() || null });
      setUser(r.user);
      next();
    } catch (e) {
      submit.disabled = false;
      if (e.status === 403) return closed();
      if (e.status === 409 && /already done/.test(e.message)) return alreadyDone();
      err.say(e.message);
    }
  }
}

/** Step: one switch per internet lookup, each saying what leaves the server. Saved on Next. */
function internet({ body, next, back }) {
  const items = [
    ["online.lyrics", "Lyrics", "Finds the words to the song that is playing at LRCLIB. Sends the artist, title, album and length."],
    ["online.covers", "Covers and artist pictures", "Looks covers up at Deezer, iTunes and MusicBrainz when you ask for them, and after sorting or importing. Sends artist and album names."],
    ["online.podcast_search", "Podcast search", "Searches Apple's podcast directory. Sends the words you search for. Adding a podcast by its address works either way."],
    ["online.updates", "New releases", "Asks git.skui.io at start and every 3 hours for the newest release number, and says so when there is a new one. Sends nothing about you or your music."],
  ];
  const inputs = {};
  const err = errorLine();
  const save = h("button.btn.btn-primary", { type: "button", onclick: go }, "Next", icon("arrow-right"));
  mount(body,
    h("p.login-sub", "Music Dash can look things up on the internet. Nothing is sent until you say yes here, and you can change it later in Server settings."),
    h("ul.setup-switches", items.map(([key, label, help]) => {
      inputs[key] = h("input.switch-input", { type: "checkbox", checked: true });
      return h("li",
        h("label.switch", inputs[key], h("span.switch-track", { "aria-hidden": "true" }), h("span.switch-label", label)),
        h("small.setup-hint", help));
    })),
    err,
    actions(back, save));

  /** Save the switches, then go on. */
  async function go() {
    save.disabled = true;
    try {
      await api.patch("settings", Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.checked])));
      next();
    } catch (e) {
      save.disabled = false;
      err.say(e.message);
    }
  }
}

/** Step: how far the first scan has come, and what .env allows (read only, with a link to the guide). */
function library({ body, next, back, onStop }) {
  const scan = h("p.setup-scan", icon("spinner"), h("span", "Looking at your music…"));
  const facts = h("ul.setup-facts");
  mount(body,
    h("p.login-sub", "Music Dash is reading your music folder. You can carry on: songs show up as they are read."),
    scan, facts,
    h("p.setup-hint", "Most of these come from the .env file on the server. ",
      h("a", { href: `${GUIDE}#features-one-by-one`, target: "_blank", rel: "noopener" }, "How to change them"), "."),
    actions(back, h("button.btn.btn-primary", { type: "button", onclick: next }, "Next", icon("arrow-right"))));

  const fact = (ok, text, detail) => h("li", { class: ok ? "is-on" : "is-off" },
    icon(ok ? "check-circle" : "minus-circle"), h("span", text, detail ? h("small.setup-hint", detail) : null));

  api.get("settings").then(({ library: l }) => {
    const items = [
      fact(true, "Music folder found", l.music_writable
        ? "Nothing is changed there until an admin switches on deleting or sorting in Server settings."
        : "Read only: Music Dash never changes your files."),
      l.import_dir ? fact(true, "Downloads folder for importing", l.import_dir) : null,
      l.rips_dir ? fact(true, "CD rips folder for importing", l.rips_dir) : null,
      fact(l.sso, l.sso ? "Single sign-on is on" : "Single sign-on is off"),
      fact(!!l.app_passwords, l.app_passwords ? "Music apps can connect" : "App passwords are not available"),
    ];
    for (const [key, ok] of Object.entries(l.data_writable || {})) {
      if (!ok) {
        items.push(fact(false, `Music Dash cannot save in its ${key} folder`,
          `On the server, in the folder with compose.yml, run: sudo chown -R ${l.uid}:${l.gid} ${l.data_dir}/${key}`));
      }
    }
    mount(facts, items.filter(Boolean));
  }).catch(() => mount(facts, h("li", "Could not read the server settings.")));

  // The scan, every three seconds while this step is open.
  const poll = () => api.get("index-status").then((s) => {
    if (s.scanning && s.files_todo > 0) {
      mount(scan, icon("spinner"), h("span", `Reading your music: ${num(s.files_done || 0)} of ${num(s.files_todo)} files`));
    } else if (s.scanning) {
      mount(scan, icon("spinner"), h("span", `Looking at your music: ${num(s.files_found || 0)} files found`));
    } else if (s.last_sync_at) {
      mount(scan, icon(s.tracks ? "check-circle" : "warning-circle"),
        h("span", s.tracks ? `Your library is ready: ${num(s.tracks)} songs.` : "No music found. Check MUSIC_DIR in .env and that the folder can be read."));
    }
  }).catch(() => {});
  poll();
  const handle = setInterval(poll, 3000);
  onStop(() => clearInterval(handle));
}

/** Step: the theme for this browser, shown live as it is picked. */
function look({ body, next, back }) {
  /** Use theme `id` now and mark its button as chosen. */
  const pick = (id) => {
    setTheme(id);
    for (const b of choices.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.id === id));
  };
  const choices = h("div.setup-themes", { role: "group", "aria-label": "Theme" },
    THEMES.map((t) => h("button.setup-theme", { type: "button", dataset: { id: t.id }, "aria-pressed": String(t.id === currentTheme()), onclick: () => pick(t.id) },
      h("span.setup-swatch", { dataset: { theme: t.id }, "aria-hidden": "true" }), h("span", t.label))));
  mount(body,
    h("p.login-sub", "Pick a look. Everyone chooses their own, and you can change it any time from the theme button."),
    choices,
    actions(back, h("button.btn.btn-primary", { type: "button", onclick: next }, "Finish", icon("check"))));
}
