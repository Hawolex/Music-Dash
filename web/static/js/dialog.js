// The app's own question boxes, in place of the browser's confirm() and
// prompt(): a modal <dialog> in the app's look. The browser gives the rest:
// the page behind is inert, Tab stays inside, Escape cancels.
//
//   if (await confirmBox({ title: "Delete the playlist?", okLabel: "Delete", danger: true })) ...
//   const name = await askText({ title: "New name", value: p.name });   // null: cancelled
//   const pick = await customBox({ title: "Which one?", build: (close) => ({ body: ... }) });

import { h, withReveal } from "./dom.js";

/** Show a modal box: title, optional text (line breaks are kept), optional
 *  extra content, Cancel and an OK button labelled `okLabel`. `danger` paints
 *  OK red and puts the focus on Cancel, so a stray Enter does no harm.
 *  Resolves with true (OK) or false (Cancel, Escape, a click outside). */
function show({ title, text = "", body = null, okLabel = "OK", danger = false }) {
  return new Promise((resolve) => {
    const cancel = h("button.btn.btn-ghost", { type: "button", autofocus: danger && !body, onclick: () => box.close("") }, "Cancel");
    const ok = h(`button.btn.${danger ? "btn-danger" : "btn-primary"}`, { type: "submit", value: "ok", autofocus: !danger && !body }, okLabel);
    const box = h("dialog.dialog", { "aria-label": title },
      // method=dialog: submitting (the OK button, or Enter in a field) closes the box with "ok".
      h("form.dialog-form", { method: "dialog" },
        h("h2.dialog-title", title),
        text ? h("p.dialog-text", text) : null,
        body,
        h("div.dialog-actions", cancel, ok)));
    // A press on the dimmed page around the box cancels (the dialog element itself is the backdrop's target).
    box.addEventListener("pointerdown", (ev) => { if (ev.target === box) box.close(""); });
    // Keys typed in the box stay in the box: the page's own shortcuts (Escape
    // closes the queue panel and clears a search, Space plays, Delete removes
    // queue rows) must not run behind it. The box's own Escape and Enter are
    // the browser's doing and still work.
    box.addEventListener("keydown", (ev) => ev.stopPropagation());
    box.addEventListener("close", () => { box.remove(); resolve(box.returnValue === "ok"); });
    document.body.append(box);
    box.showModal();
  });
}

/** Ask a yes/no question. Resolves with true when the OK button was chosen.
 *  { title, text?, okLabel = "OK", danger = false }: see show(). */
export function confirmBox(options) {
  return show(options);
}

/** Ask for one line of text. Resolves with the trimmed text, or null when the
 *  box was cancelled. { title, text?, value = "" (filled in and selected),
 *  placeholder?, okLabel = "Save", type = "text" }. With type "password" the
 *  typing is hidden and the text comes back as typed, spaces included. */
export async function askText({ value = "", placeholder = "", okLabel = "Save", type = "text", ...rest }) {
  const input = h("input.input.dialog-input", {
    type, value, placeholder, autofocus: true, "aria-label": rest.title,
    autocomplete: type === "password" ? "new-password" : "off", spellcheck: "false",
  });
  // The browser focuses the field when the box opens; select what is in it, so typing replaces it.
  input.addEventListener("focus", () => input.select(), { once: true });
  const ok = await show({ ...rest, okLabel, body: type === "password" ? withReveal(input) : input });
  if (!ok) return null;
  return type === "password" ? input.value : input.value.trim();
}

/** Show a modal box with content of its own, for a question that needs more
 *  than OK and Cancel. `build(close)` makes the content and returns
 *  { body, actions = [] }: `actions` are buttons put after Cancel, and anything
 *  in the box may call close(value). Resolves with that value, or with null
 *  when the box was cancelled (Cancel, Escape, a press outside). `wide` gives
 *  room for pictures; `cancelLabel` names the Cancel button ("Close" for a box
 *  that only shows something). { title, text?, wide = false, build, cancelLabel }. */
export function customBox({ title, text = "", wide = false, build, cancelLabel = "Cancel" }) {
  return new Promise((resolve) => {
    let result = null;
    const close = (value) => { result = value; box.close(); };
    const { body, actions = [] } = build(close);
    const box = h(`dialog.dialog${wide ? ".dialog-wide" : ""}`, { "aria-label": title },
      h("div.dialog-form",
        h("h2.dialog-title", title),
        text ? h("p.dialog-text", text) : null,
        body,
        h("div.dialog-actions", h("button.btn.btn-ghost", { type: "button", onclick: () => box.close() }, cancelLabel), ...actions)));
    box.addEventListener("pointerdown", (ev) => { if (ev.target === box) box.close(); });
    // As in show(): keys typed in the box do not reach the page's shortcuts.
    box.addEventListener("keydown", (ev) => ev.stopPropagation());
    box.addEventListener("close", () => { box.remove(); resolve(result); });
    document.body.append(box);
    box.showModal();
  });
}
