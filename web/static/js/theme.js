// The look of the site: "Future" (the default), and "Original" in its dark and
// light rooms. The choice is kept in this browser (localStorage). app.js wires
// the theme menu; the setup screen (setup.js) offers the same list. index.html
// starts with data-theme="future", so the first paint is already in the default.

const THEME_KEY = "crate.theme";
const root = document.documentElement;

/** The looks to choose from, in the order they are offered. */
export const THEMES = [
  { id: "future", label: "Future" },
  { id: "dark", label: "Original, dark" },
  { id: "light", label: "Original, light" },
];

/** The theme of a browser that has not picked one. */
export const DEFAULT_THEME = "future";

// The browser's bar colour (phones, installed app) for each theme: its ground.
const BAR_COLOURS = { future: "#0a0d24", dark: "#1a2327", light: "#e3e9e8" };

/** Give the browser bar the colour of theme `id`. */
function paintBar(id) {
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", BAR_COLOURS[id] || BAR_COLOURS.future);
}

/** Put the saved theme (else the default) on the page; called once, before anything is drawn. */
export function applySavedTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  root.dataset.theme = THEMES.some((t) => t.id === saved) ? saved : DEFAULT_THEME;
  paintBar(root.dataset.theme);
}

/** The theme in use. */
export const currentTheme = () => root.dataset.theme || DEFAULT_THEME;

/** Switch to theme `id` and remember it in this browser. */
export function setTheme(id) {
  root.dataset.theme = id;
  localStorage.setItem(THEME_KEY, id);
  paintBar(id);
}
