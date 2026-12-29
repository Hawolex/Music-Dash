// "Which iPod is this?": the picture picker for an iPod that does not say
// which model it is. iPods from the classic and the third nano on keep neither
// their model number nor their serial number in a file, so the model is found
// in steps here:
//
//   1. the kind (type and generation): read from the iPod over USB when the
//      browser can (usb.js), else chosen from pictures of every model;
//   2. the colour, chosen from pictures;
//   3. the size, when that colour was sold in more than one (skipped when the
//      size of the drive is known and settles it).
//
// At any step the serial number (engraved on the back of the iPod) or the
// model number can be typed instead; the server finds the model from it.

import { customBox } from "../dialog.js";
import { h, icon, mount } from "../dom.js";
import * as devices from "./devices.js";
import * as usb from "./usb.js";

/** A model picture from the server's list, no larger than maxW x maxH; the
 *  general device icon when the model has no drawing. */
function picture(image, maxW, maxH) {
  if (!image) return h("span.model-tile-none", icon("device-mobile-speaker"));
  const scale = Math.min(1.5, maxW / image.width, maxH / image.height);
  return h("img", { src: `/static/img/ipods/${image.name}.png`, alt: "", decoding: "async",
    width: Math.round(image.width * scale), height: Math.round(image.height * scale) });
}

/** A button with a picture over a caption: one choice in a grid. `sub` is a
 *  second, smaller line of the caption ("3rd generation"). */
function tileButton(image, caption, onclick, sub = "") {
  return h("button.model-tile", { type: "button", onclick }, h("span.model-tile-art", picture(image, 84, 92)),
    h("span.model-tile-name", caption, sub ? h("span.model-tile-sub", sub) : null));
}

/** The tile of one kind of iPod: "Nano" over "3rd generation". */
function kindTile(t, onclick) {
  return tileButton(t.image, t.type.replace(/^iPod /, ""), onclick, t.generation ? `${devices.ordinal(t.generation)} generation` : "");
}

/**
 * Ask which model the iPod `d` (a device from devices.known) is and save the
 * answer. `sizeGb` is the size of its drive in GB as sold, when that is known.
 * Resolves to the saved device, or to null when the box was closed without a
 * choice (the USB step may still have saved the generation by then).
 */
export async function chooseModel(d, { sizeGb = null } = {}) {
  // Only iPods with a drive: a Touch has none, so it is never the one connected here.
  const tiles = (await devices.models()).tiles.filter((t) => t.disk_mode);
  return customBox({ title: `Which iPod is ${d.name}?`, wide: true, build: (close) => {
    const pane = h("div.model-picker");
    const note = h("p.dialog-note", { role: "status" });
    let product = d.usb_product || null;

    /** Run a save and close the box with the saved device; an error (no such model) is shown in the box. */
    async function save(send) {
      note.textContent = "";
      try {
        close(await send());
      } catch (err) {
        note.textContent = err.message;
      }
    }

    /** The field for a serial or model number, with its button; `top` when it
     *  stands over the pictures and not under them. */
    function typedRow(top = false) {
      const input = h("input.input.dialog-input", { type: "text", placeholder: "Serial number or model number", "aria-label": "Serial number or model number",
        autocomplete: "off", spellcheck: "false", maxlength: 40 });
      const lookUp = () => { if (input.value.trim()) save(() => devices.lookUpModel(d.guid, input.value)); };
      input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); lookUp(); } });
      return h(`div.model-typed${top ? ".is-top" : ""}`,
        h("p.dialog-note", top ? "Type its serial number (engraved on the back of the iPod, and shown in iTunes) or its model number (Settings, About), or choose it below."
          : "Or type its serial number (engraved on the back of the iPod, and shown in iTunes) or its model number (Settings, About)."),
        h("div.dialog-row", input, h("button.btn.btn-ghost", { type: "button", onclick: lookUp }, "Look up")));
    }

    /** The button that reads the kind from the iPod over USB; null when the
     *  browser cannot, or when the kind was read that way already. */
    function usbButton() {
      if (!usb.supported() || product) return null;
      return h("button.btn.btn-primary", { type: "button", onclick: async () => {
        note.textContent = "";
        try {
          const found = await usb.request();
          if (!found) return;
          if (found.guid !== d.guid) { note.textContent = `That is another iPod (GUID ending ${found.guid.slice(-4)}), not ${d.name}.`; return; }
          product = found.product;
          await devices.setUsbProduct(d.guid, product);
          showKinds();
        } catch (err) {
          note.textContent = err.message;
        }
      } }, icon("usb"), "Read it from the iPod over USB");
    }

    /** Step 1: every kind of iPod, or only the kinds its USB id stands for.
     *  One kind left goes straight on to its colours. */
    function showKinds(all = false) {
      const narrowed = !all && product ? tiles.filter((t) => t.usb_products.includes(product)) : [];
      if (narrowed.length === 1) { showColours(narrowed[0]); return; }
      const reader = usbButton();
      mount(pane,
        narrowed.length ? h("p.dialog-text", "Over USB the iPod says it is one of these. Which one?")
          : reader ? h("div.model-usb-row", reader, h("p.dialog-note", "Plug the iPod in, press the button and choose \"iPod\" in the browser's list.")) : null,
        narrowed.length ? null : typedRow(true),
        h("div.model-grid", (narrowed.length ? narrowed : tiles).map((t) => kindTile(t, () => showColours(t)))),
        narrowed.length ? h("button.model-link", { type: "button", onclick: () => showKinds(true) }, "Show every model") : null,
        narrowed.length ? typedRow() : null);
    }

    /** The line over steps 2 and 3: which kind was chosen, the question, and the way back. */
    function head(tile, question) {
      return h("div.model-head",
        h("p.model-question", h("strong", devices.kindTitle(tile.type, tile.generation)), ` ${question}`),
        h("button.model-link", { type: "button", onclick: () => showKinds(true) }, "Another model"));
    }

    /** Step 2: the colours of one kind, each with its picture. */
    function showColours(tile) {
      const colours = [...new Set(tile.models.map((m) => m.color))];
      if (colours.length === 1) { showSizes(tile, colours[0]); return; }
      mount(pane, head(tile, "Which colour is it?"),
        h("div.model-grid", colours.map((colour) => tileButton(tile.models.find((m) => m.color === colour).image, colour || "Other", () => showSizes(tile, colour)))),
        typedRow());
    }

    /** Step 3: the sizes one colour was sold in. Saves at once when there is
     *  one, or when the size of the drive is known and picks one. */
    function showSizes(tile, colour) {
      const sizes = tile.models.filter((m) => m.color === colour);
      const fits = sizes.filter((m) => m.capacity_gb === sizeGb);
      const only = sizes.length === 1 ? sizes[0] : fits.length === 1 ? fits[0] : null;
      if (only) { save(() => devices.pickModel(d.guid, only.order_number)); return; }
      mount(pane, head(tile, colour ? `${colour}. Which size is it?` : "Which size is it?"),
        h("div.model-sizes", sizes.map((m) => h("button.btn.btn-ghost", { type: "button",
          onclick: () => save(() => devices.pickModel(d.guid, m.order_number)) }, devices.sizeText(m.capacity_gb)))),
        typedRow());
    }

    // Start where the knowledge ends: at the colours when the kind is known.
    const own = d.generation_key ? tiles.find((t) => t.keys.includes(d.generation_key)) : null;
    if (own) showColours(own); else showKinds();
    return { body: h("div.dialog-stack", pane, note) };
  } });
}
