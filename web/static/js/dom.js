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

/** Replace all children of `el`. */
export function mount(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

/** Build a cover URL for an album folder, a track file or an artist folder. */
export function coverUrl({ dir, track, artist }, size = 320) {
  // "c" busts browser caches from before covers were revalidated (ETag + no-cache).
  const params = new URLSearchParams({ size: String(size), c: "2" });
  if (artist) params.set("artist", artist);
  else if (track) params.set("track", track);
  else if (dir) params.set("dir", dir);
  return `/api/cover?${params}`;
}

/** A sleeve-shaped cover that fades in once loaded. */
export function cover(source, { size = 320, round = false, alt = "", eager = false } = {}) {
  const img = h("img", {
    src: coverUrl(source, size),
    alt,
    loading: eager ? "eager" : "lazy",
    decoding: "async",
    width: size, height: size,
  });
  const done = () => img.classList.add("is-loaded");
  img.addEventListener("load", done, { once: true });
  img.addEventListener("error", done, { once: true });
  return h(`div.cover${round ? ".cover-round" : ""}`, img);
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

/** Inline error block with a retry button. */
export function errorBox(message, retry) {
  return h("div.error-box", { role: "alert" },
    icon("warning-circle"),
    h("div",
      h("p", message),
      retry ? h("button.text-link", { type: "button", onclick: retry, style: { marginTop: "6px" } }, "Try again") : null,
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

/** A block of n placeholder rows to show while a list is loading; hidden from screen readers. */
export function skeletonRows(n = 8) {
  return h("div", { "aria-hidden": "true" }, Array.from({ length: n }, () => h("div.skeleton.skeleton-row")));
}
