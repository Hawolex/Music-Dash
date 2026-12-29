// The bar above the page in the Future theme: a search field that works from
// every page (Enter opens the search page with what was typed), next to the
// theme button and the account.

import { href } from "./router.js";

/** Wire the search form of the top bar: submitting it opens "#/search?q=…"
 *  and empties the field, since the search page shows the words itself. */
export function bindTopbar(form, input) {
  if (!form || !input) return;
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = input.value.trim();
    if (!q) return;
    input.value = "";
    input.blur();
    location.hash = href("search", [], new URLSearchParams({ q }));
  });
}
