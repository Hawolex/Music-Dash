// Tiny DOM helpers. All text goes through textContent, never innerHTML,
// so tags in file names or titles can never become markup.

/**
 * Create an element: h("a.link", { href: "#" }, "text", childNode).
 * The tag string may carry classes after dots. Attribute keys starting
 * with "on" become event listeners; `dataset` and `style` objects are merged.
 */
export function h(tag, attrs = {}, ...children) {
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name || "div");
  if (classes.length) el.className = classes.join(" ");
  // Only a plain { ... } object is an attribute map; anything else is the first child.
  const isAttrs = attrs && typeof attrs === "object" && Object.getPrototypeOf(attrs) === Object.prototype;
  if (attrs && !isAttrs) {
    children.unshift(attrs);
    attrs = {};
  }
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) {
      // Handlers are functions only: a string never becomes an inline handler.
      if (typeof value === "function") el.addEventListener(key.slice(2), value);
    } else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key === "style" && typeof value === "object") Object.assign(el.style, value);
    else if (key === "class") el.className += (el.className ? " " : "") + value;
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, value);
  }
  append(el, children);
  return el;
}

/** Append children to `el`: nested arrays are flattened, null, undefined and
 *  false are skipped, and anything that is not a Node becomes a text node. */
function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

/** Phosphor icon element. weight: "light" | "fill". */
export function icon(name, weight = "light") {
  return h(`i.ph-${weight}.ph-${name}`, { "aria-hidden": "true" });
}

/**
 * Wrap a password input with an eye button that shows or hides what is typed,
 * so a password the browser filled in (or suggested) can be checked before it
 * is saved. Returns the wrapper; keep using `input` itself for its value.
 */
export function withReveal(input) {
  const btn = h("button.pw-reveal", { type: "button" });
  /** Show the button for the current state of the field. */
  const paint = () => {
    const hidden = input.type === "password";
    btn.setAttribute("aria-label", hidden ? "Show password" : "Hide password");
    btn.title = hidden ? "Show password" : "Hide password";
    btn.replaceChildren(icon(hidden ? "eye" : "eye-slash"));
  };
  btn.addEventListener("click", (ev) => {
    ev.preventDefault();
    input.type = input.type === "password" ? "text" : "password";
    paint();
    input.focus();
  });
  paint();
  return h("span.pw-field", input, btn);
}

/** Replace all children of `el`. */
export function mount(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

// The browser keeps covers (and checks them in the background), so after this
// user changes one ("Find cover", an upload) every cover URL gets a new `c`:
// the changed picture shows everywhere at once instead of one visit later.
const COVER_VERSION_KEY = "md.coverv";
let coverVersion = localStorage.getItem(COVER_VERSION_KEY) || "2";

/** A cover was changed here: give every cover URL from now on a new version. */
export function bumpCoverVersion() {
  coverVersion = `2.${Date.now().toString(36)}`;
  try { localStorage.setItem(COVER_VERSION_KEY, coverVersion); } catch { /* private mode: this tab only */ }
}

/** Build a cover URL for an album folder, a track file or an artist folder. */
export function coverUrl({ dir, track, artist }, size = 320) {
  const params = new URLSearchParams({ size: String(size), c: coverVersion });
  if (artist) params.set("artist", artist);
  else if (track) params.set("track", track);
  else if (dir) params.set("dir", dir);
  return `/api/cover?${params}`;
}

/** A sleeve-shaped cover that fades in once loaded. With no picture (404) the
 *  sleeve shows a music note instead of the browser's broken-image sign; a later
 *  load (Find covers changes the src) still shows the picture. */
export function cover(source, { size = 320, round = false, alt = "", eager = false } = {}) {
  const img = h("img", {
    src: coverUrl(source, size),
    alt,
    loading: eager ? "eager" : "lazy",
    decoding: "async",
    width: size, height: size,
  });
  const box = h(`div.cover${round ? ".cover-round" : ""}`, img);
  img.addEventListener("load", () => { img.classList.add("is-loaded"); box.classList.remove("is-missing"); });
  img.addEventListener("error", () => {
    box.classList.add("is-missing");
    if (!box.querySelector(".cover-missing")) box.append(h("span.cover-missing", icon("music-notes")));
  });
  return box;
}

/**
 * The first of `texts` that fits on one line in `input`, in the input's own
 * font, for a placeholder that shortens on a narrow screen instead of being
 * cut off; the last one when none fits. Call it once the input is on the page.
 */
export function longestFitting(input, texts) {
  const ctx = document.createElement("canvas").getContext("2d");
  const cs = getComputedStyle(input);
  ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  // The display face is condensed (font-stretch in %); canvas only takes the keywords.
  const pct = parseFloat(cs.fontStretch) || 100;
  ctx.fontStretch = [[56, "ultra-condensed"], [69, "extra-condensed"], [81, "condensed"], [94, "semi-condensed"]].find(([top]) => pct < top)?.[1] || "normal";
  const room = input.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  return texts.find((t) => ctx.measureText(t).width <= room) || texts[texts.length - 1];
}

/** Debounce a function by `ms` milliseconds. */
export function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

let toastTimer;
/** Short confirmation message above the player. */
export function toast(message, ms = 2200) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.classList.remove("has-action");
  el.classList.add("is-visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("is-visible"), ms);
}

/** A toast with one button (such as "Undo"); the button hides the toast and runs `fn`. */
export function toastAction(message, label, fn, ms = 6000) {
  const el = document.getElementById("toast");
  mount(el, message, h("button.toast-btn", { type: "button", onclick: () => { el.classList.remove("is-visible"); fn(); } }, label));
  el.classList.add("is-visible", "has-action");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("is-visible"), ms);
}

// Answers that come out the same however often they are asked (bad request,
// not allowed, not found, gone, too large, wrong type, invalid): no "Try again".
const FINAL = new Set([400, 403, 404, 410, 413, 415, 422]);

/** Inline error block with a "Try again" button. `error` is the text, or an
 *  error (api.js ApiError): its message is shown, and when its status says
 *  trying again cannot help, the button is left out. */
export function errorBox(error, retry) {
  const message = typeof error === "string" ? error : error?.message || "Something went wrong.";
  const again = retry && !FINAL.has(error?.status);
  return h("div.error-box", { role: "alert" },
    icon("warning-circle"),
    h("div",
      h("p", message),
      again ? h("button.text-link", { type: "button", onclick: retry, style: { marginTop: "6px" } }, "Try again") : null,
    ),
  );
}

/** Empty state: what happened and what to do next. */
export function emptyState(iconName, title, text, action) {
  return h("div.empty", icon(iconName), h("h3", title), text ? h("p", text) : null, action || null);
}

/** Empty state of a library without a single track (a new install, or a music
 *  folder the indexer cannot read): says what to check. Shown where a page
 *  would otherwise say "nothing matches" or list zeros. */
export function emptyLibrary() {
  return emptyState("vinyl-record", "No music yet",
    "No audio file has been found in the music folder. Check MUSIC_DIR and PUID/PGID in .env (docs/install.md says how). " +
    "Music copied into the folder shows up here by itself.");
}

/** Fill an <ol>/<ul>: rows (an array of <li>) as they are, a single note
 *  (loading, empty, error) inside an <li>, so the list holds only list items. */
export function fillList(list, content) {
  mount(list, Array.isArray(content) ? content : h("li.list-note", content));
}

/** A block of n placeholder rows to show while a list is loading; hidden from screen readers. */
export function skeletonRows(n = 8) {
  return h("div", { "aria-hidden": "true" }, Array.from({ length: n }, () => h("div.skeleton.skeleton-row")));
}
