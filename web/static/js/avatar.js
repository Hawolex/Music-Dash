// Letter avatars for users: the first letter of the name on a disc whose hue
// is derived from the name, so one person always gets the same colour in the
// rail chip, the profile hero and the admin user table.

import { h } from "./dom.js";

/** Stable hue (0-359) from a name; same name, same colour, in every browser. */
export function hueOf(name) {
  let hash = 0;
  for (const ch of String(name || "")) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
  return hash % 360;
}

/**
 * A round avatar element. `size`: "sm" (rail chip, tables) or "lg" (profile hero).
 * The colour goes in as a CSS variable so the stylesheet decides saturation and
 * lightness per theme.
 */
export function avatar(name, size = "sm") {
  const letter = (String(name || "?").trim()[0] || "?").toUpperCase();
  // A string, not an object: custom properties cannot be set through Object.assign(el.style, ...).
  return h(`span.avatar.avatar-${size}`, { "aria-hidden": "true", style: `--hue: ${hueOf(name)}` }, letter);
}
