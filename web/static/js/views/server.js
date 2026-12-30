// Server settings (#/server, admins): everything an admin may change in the app.
//
// On top a switch board: every on/off setting as a tile (Access, Library,
// Internet). A tile saves at once when it is flipped (PATCH /api/settings with that
// one key) and flips back with a message when the server refuses. Switching on
// something that changes files in the music folder is confirmed first.
// Below, the values (iPod, Podcasts, Storage, SQL console) are changed together
// and saved with one button. A setting that .env fixes is shown locked ("Set in
// .env"). The settings themselves are web/app/settings.py.

import { api } from "../api.js";
import { confirmBox } from "../dialog.js";
import { h, icon, mount, toast } from "../dom.js";
import { isActive, route } from "../router.js";

/** The switch board's groups, in order; and the groups of values below it. */
const BOARD = ["Access", "Library", "Internet"];
const VALUES = ["iPod", "Podcasts", "Storage", "SQL console"];

/** One icon per switch (a switch not listed gets the sliders). */
const ICONS = {
  apps_api: "device-mobile-speaker",
  allow_delete: "trash",
  allow_sort: "folders",
  "online.lyrics": "article",
  "online.covers": "image",
  "online.podcast_search": "magnifying-glass",
  "online.updates": "arrow-circle-up",
};

/** Switches that change files in the music folder: they need it writable, and switching one on is confirmed. */
const CHANGES_FILES = {
  allow_delete: "Admins can then delete the extra copies of songs on the Duplicates page. Deleted files are gone from your music folder.",
  allow_sort: "Admins can then move albums into Artist/Album folders and import downloads, CD rips and uploads into your music folder.",
};

/** Switching these off is confirmed too: people lose something at once. */
const OFF_WARNS = {
  apps_api: "Every music app (Substreamer, Symfonium and others) stops working for everyone on this server until it is switched on again. The web player keeps working.",
};

route("server", async (view, { token }) => {
  const version = h("span.server-version");
  const board = h("div.switch-board", h("p.ipod-muted", "Loading…"));
  const values = h("div.server-body");
  mount(view, h("section.server-page",
    h("header.page-head", h("h1.page-title", "Server settings", version),
      h("p.page-sub", "For everyone on this server. A value set in the .env file wins and is locked here.")),
    board,
    h("section.ipod-panel", h("h2.section-title", icon("sliders-horizontal"), "Values"), values)));

  let r;
  try {
    r = await api.get("settings");
  } catch (err) {
    mount(board, h("p.ipod-muted", err.status === 403 ? "Only an admin can change the server settings." : err.message));
    values.closest("section").hidden = true;
    return;
  }
  if (!isActive(token)) return;
  if (r.version) version.textContent = `v.${r.version}`;
  paintBoard(board, r.settings, r.library);
  paintValues(values, r.settings);
});

/** The switch board: one tile per on/off setting, by group. */
function paintBoard(board, all, library) {
  const readOnly = library && !library.music_writable;
  const groups = BOARD.map((group) => {
    const tiles = Object.entries(all).filter(([, s]) => s.group === group && s.kind === "bool")
      .map(([key, s]) => tile(key, s, readOnly && key in CHANGES_FILES, all));
    return tiles.length ? h("section.switch-group", { "aria-label": group },
      h("h2.switch-group-title", group), h("div.switch-tiles", tiles)) : null;
  });
  mount(board, groups);
}

/**
 * One switch tile: icon, name, what it does, and the switch. The whole tile is the
 * label, so a click anywhere flips it. `blocked`: the music folder is read-only.
 */
function tile(key, s, blocked, all) {
  const disabled = s.locked || blocked;
  const box = h("input.switch-input", { type: "checkbox", checked: !!s.value, disabled: disabled || null, "aria-describedby": `help-${key}` });
  const note = s.locked ? h("span.server-locked", icon("lock"), "Set in .env")
    : blocked ? h("span.server-locked", icon("lock"), "Music folder is read-only") : null;
  const el = h("label.switch-tile", { "data-on": String(!!s.value), "aria-disabled": disabled ? "true" : null },
    h("span.switch-tile-icon", icon(ICONS[key] || "sliders-horizontal")),
    h("span.switch-tile-text",
      h("span.switch-tile-name", s.label),
      h("small.switch-tile-help", { id: `help-${key}` }, s.help),
      note),
    h("span.switch", box, h("span.switch-track", { "aria-hidden": "true" })));

  box.addEventListener("change", async () => {
    const on = box.checked;
    const ask = on ? CHANGES_FILES[key] : OFF_WARNS[key];
    if (ask && !await confirmBox({ title: `Switch ${on ? "on" : "off"} "${s.label}"?`, text: ask, okLabel: on ? "Switch on" : "Switch off" })) {
      box.checked = !on;
      return;
    }
    box.disabled = true;
    try {
      const res = await api.patch("settings", { [key]: on });
      Object.assign(all, res.settings);
      el.dataset.on = String(on);
      toast(`${s.label}: ${on ? "on" : "off"}`);
    } catch (err) {
      box.checked = !on;
      toast(`Not saved: ${err.message}`);
    } finally {
      box.disabled = false;
    }
  });
  return el;
}

/** The values below the board, by group, saved together with one button. */
function paintValues(body, all) {
  const inputs = {};
  const err = h("p.form-error", { role: "alert", hidden: true });
  const save = h("button.btn.btn-primary.btn-small", { type: "button" }, icon("check"), "Save");

  const groups = VALUES.map((group) => {
    const rows = Object.entries(all).filter(([, s]) => s.group === group && s.kind !== "bool").map(([key, s]) => {
      const input = control(s);
      if (!s.locked) inputs[key] = { input, s };
      return h("div.server-row",
        h("div.server-label", h("span", s.label), h("small.setup-hint", s.help)),
        h("div.server-value", input, s.locked ? h("span.server-locked", icon("lock"), "Set in .env") : null));
    });
    return rows.length ? h("fieldset.server-group", h("legend", group), rows) : null;
  });

  save.onclick = async () => {
    const changed = {};
    for (const [key, { input, s }] of Object.entries(inputs)) {
      const value = read(input, s);
      if (value !== s.value) changed[key] = value;
    }
    if (!Object.keys(changed).length) return toast("Nothing changed");
    save.disabled = true;
    try {
      const r = await api.patch("settings", changed);
      toast("Settings saved");
      paintValues(body, r.settings);
    } catch (e) {
      save.disabled = false;
      err.hidden = false;
      mount(err, icon("warning-circle"), h("span", e.message));
    }
  };

  mount(body, groups, err, h("div.app-actions", save));
}

/** The input for one value: a list of choices or a number field (disabled when .env fixes it). */
function control(s) {
  const disabled = s.locked || null;
  if (s.choices && s.choices.length) {
    return h("select.select", { disabled, "aria-label": s.label },
      s.choices.map((c) => h("option", { value: c, selected: c === s.value || null }, c)));
  }
  return h("input.input.server-number", {
    type: "number", value: String(s.value), min: s.min ?? null, max: s.max ?? null,
    step: s.kind === "float" ? "0.5" : "1", disabled, "aria-label": s.label,
  });
}

/** The value an input holds now, in the setting's kind. */
function read(input, s) {
  if (s.kind === "int") return Number.parseInt(input.value, 10);
  if (s.kind === "float") return Number.parseFloat(input.value);
  return input.value;
}
