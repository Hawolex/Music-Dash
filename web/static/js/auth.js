// Session state and the login screen.
//
// The session is an HttpOnly cookie, so nothing is stored here but the user
// object the server returned. On startup `gate()` asks /api/auth/me: a 401
// shows the login overlay, anything else boots the app. Any later 401 from the
// API (api.js fires "md:unauthorized") brings the overlay back without a
// reload; a successful login then re-renders the current route.
//
// The overlay is not a route: it sits above the shell whatever the hash is.

import { api } from "./api.js";
import { h, icon, mount, withReveal } from "./dom.js";
import { showSetup } from "./setup.js";
import { startWave } from "./loginwave.js";

let user = null;              // USER from the API, or null while logged out
let lastUserId = null;        // who was logged in before the session was lost
let lastUserName = "";        // prefilled in the name field after a lost session
let config = { oidc: false, provider: "single sign-on", oidc_name: "Log in with single sign-on" };
const listeners = new Set();
let hooks = { onReady: () => {}, onRelogin: () => {} };
let booted = false;           // the app shell has been started once
let overlay = null;           // the login element while it is shown

// ---------------------------------------------------------------- state

/** The logged-in user, or null. */
export const currentUser = () => user;
/** True when someone is logged in and that user is an admin. */
export const isAdmin =() => !!(user && user.is_admin);

/** Subscribe to user changes (login, logout, profile edits). Returns an unsubscribe function. */
export function onUserChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Replace the user object (after a password change or a rename) and tell subscribers. */
export function setUser(next) {
  user = next;
  if (next) { lastUserId = next.id; lastUserName = next.name; }
  listeners.forEach((fn) => { try { fn(user); } catch { /* a listener must not break the others */ } });
}

// ---------------------------------------------------------------- gate

/**
 * Check the session and either boot the app (`onReady`, once) or show the
 * login screen. After every later login `onRelogin` runs instead.
 */
export async function gate({ onReady, onRelogin }) {
  hooks = { onReady, onRelogin };
  window.addEventListener("md:unauthorized", sessionLost);
  api.get("auth/config").then((c) => { config = { ...config, ...c }; paintSso(); }).catch(() => {});

  const fromHash = readHashError();
  // Setup state and session asked for at once: one round trip before the app starts, not two.
  const setupAsked = api.get("auth/setup").catch(() => ({ mode: "none" }));
  const meAsked = api.get("auth/me").then(({ user }) => ({ me: user }), (err) => ({ err }));
  // A new server: nobody can log in yet, so the setup screen comes first.
  const setup = await setupAsked;
  if (setup.mode === "account") {
    const made = await showSetup({ mode: "account", secondsLeft: setup.seconds_left });
    if (made) return enter(made);
    return showLogin("The admin account has already been made. Log in with it.");
  }
  try {
    const { me, err } = await meAsked;
    if (err) throw err;
    await finishSetup(me);
    enter(me);
  } catch (err) {
    showLogin(fromHash || (err.status === 401 ? null : err.message));
  }
}

/** An admin who has not finished the setup steps yet (password from .env) gets them now. */
async function finishSetup(me) {
  if (!me.setup_pending) return;
  hideLogin();
  await showSetup({ mode: "steps", me });
  me.setup_pending = false;
}

/** A login succeeded: hide the overlay and (re)start the app. */
function enter(me) {
  const switched = lastUserId !== null && lastUserId !== me.id;
  setUser(me);
  hideLogin();
  if (!booted) {
    booted = true;
    hooks.onReady();
  } else if (switched) {
    // Another person logged in: every cache in this tab (playlists, stars,
    // devices) belongs to the previous one, so start the tab over.
    location.reload();
  } else {
    hooks.onRelogin();
  }
}

/** Any API call got a 401: the session expired or was revoked. */
function sessionLost() {
  if (overlay) return;
  // Nothing of the previous session keeps running behind the login screen.
  document.getElementById("audio")?.pause();
  window.documentPictureInPicture?.window?.close();
  setUser(null);
  showLogin("Your session ended. Log in again to continue.");
}

/** End the session on the server and start the page over, so nothing of this
 *  user (playing music, the pop-out player, lists held in memory) stays behind
 *  the login screen for the next person. */
export async function logout() {
  try { await api.post("auth/logout", {}); } catch { /* the cookie may already be gone */ }
  location.reload();
}

// ---------------------------------------------------------------- hash errors

/** What the single sign-on provider is called here (MD_OIDC_NAME on the server, else the issuer's host). */
export const ssoName = () => config.provider;

/** Message for each known error code of an SSO round trip, naming the provider. */
const hashErrors = () => ({
  "no-account": `No Music Dash account matches your ${ssoName()} login. Ask an admin to create one.`,
  "denied": `The ${ssoName()} login was cancelled.`,
  "access_denied": `The ${ssoName()} login was cancelled.`,
  "state": `The ${ssoName()} login took too long or was opened in another tab. Try again.`,
});

/** "#/login?error=code" after an SSO round trip: the message to show, and a clean hash. */
function readHashError() {
  const m = location.hash.match(/^#\/?login(?:\?(.*))?$/);
  if (!m) return null;
  const code = new URLSearchParams(m[1] || "").get("error");
  history.replaceState(null, "", "#/home");   // after an SSO login: the start page
  if (!code) return null;
  // Only known codes are shown: the text after "error=" could be anything a link says.
  return hashErrors()[code] || `Login with ${ssoName()} failed. Try again.`;
}

// ---------------------------------------------------------------- overlay

let errorEl, ssoEl, nameEl, passEl, submitEl;
let stopWave = null;   // ends the moving background (loginwave.js) when the login screen goes

/** Show the login overlay with an optional error message. It is built on first
 *  use, and the rest of the page is made inert while it is up. The name of the
 *  last user is prefilled and the focus goes to the first empty field. */
function showLogin(message) {
  if (!overlay) {
    overlay = buildLogin();
    document.body.append(overlay);
    stopWave = startWave(overlay);
    document.body.classList.add("is-locked");
    // Everything but the login screen is out of reach (panels and menus are body children too).
    for (const el of document.body.children) if (el !== overlay) el.inert = true;
    paintSso();
  }
  showError(message);
  if (!nameEl.value && lastUserName) nameEl.value = lastUserName;
  passEl.value = "";
  (nameEl.value ? passEl : nameEl).focus();
}

/** Remove the login overlay and lift `inert` from everything showLogin() put out of reach. */
function hideLogin() {
  if (!overlay) return;
  stopWave?.();
  stopWave = null;
  overlay.remove();
  overlay = null;
  document.body.classList.remove("is-locked");
  for (const el of document.body.children) el.inert = false;
}

/** Show `message` in the login form's error line, or hide the line when there is none. */
function showError(message) {
  if (!errorEl) return;
  errorEl.hidden = !message;
  mount(errorEl, message ? [icon("warning-circle"), h("span", message)] : []);
}

/** Show or hide the SSO button according to the server's auth config. */
function paintSso() {
  if (!ssoEl) return;
  ssoEl.hidden = !config.oidc;
  const btn = ssoEl.querySelector("a");
  if (btn) mount(btn, icon("key"), config.oidc_name || `Log in with ${config.provider}`);
}

/** Disable the submit button and label it "Logging in…" while a login request runs. */
function busy(on) {
  submitEl.disabled = on;
  submitEl.textContent = on ? "Logging in…" : "Log in";
}

/** The login form was submitted: both fields must be filled, then they go to
 *  auth/login. Success enters the app; a failure shows the server's message
 *  and selects the password for another try. */
async function submit(ev) {
  ev.preventDefault();
  const name = nameEl.value.trim();
  const password = passEl.value;
  if (!name || !password) {
    showError("Enter your name and password.");
    (name ? passEl : nameEl).focus();
    return;
  }
  busy(true);
  showError(null);
  try {
    const { user: me } = await api.post("auth/login", { name, password });
    passEl.value = "";
    busy(false);
    await finishSetup(me);
    enter(me);
  } catch (err) {
    busy(false);
    showError(err.message);
    passEl.select();
  }
}

/** Build the login overlay (name, password, error line, submit button and the
 *  SSO link that paintSso() reveals) and keep its fields in the module
 *  variables above. Returns the element; showLogin() puts it on the page. */
function buildLogin() {
  nameEl = h("input.input", { type: "text", name: "username", autocomplete: "username", autocapitalize: "off", spellcheck: "false", required: true });
  passEl = h("input.input", { type: "password", name: "password", autocomplete: "current-password", required: true });
  submitEl = h("button.btn.btn-primary.login-submit", { type: "submit" }, "Log in");
  errorEl = h("p.login-error", { role: "alert", hidden: true });
  ssoEl = h("div.login-sso", { hidden: true },
    h("div.login-divider", h("span", "or")),
    h("a.btn.btn-ghost", { href: "/api/auth/oidc/start" }, icon("key"), config.oidc_name));

  return h("div.login", { role: "dialog", "aria-modal": "true", "aria-labelledby": "login-title" },
    h("div.login-card",
      h("div.login-brand",
        h("picture.brand-mark", { "aria-hidden": "true" },
          h("source", { srcset: "/static/img/logo-mark-still.svg", media: "(prefers-reduced-motion: reduce)" }),
          h("img", { src: "/static/img/logo-mark.svg", alt: "", width: "18", height: "30" })),
        h("span.brand-word", { id: "login-title" }, "Music Dash")),
      h("p.login-sub", "Log in to your library."),
      h("form.login-form", { onsubmit: submit, novalidate: true },
        h("label.field", h("span", "Name"), nameEl),
        h("label.field", h("span", "Password"), withReveal(passEl)),
        errorEl,
        submitEl),
      ssoEl),
    h("p.login-foot", "Your session ends when you close the browser."),
  );
}
