// SQL console: write a SELECT, run it with Ctrl+Enter, read the grid.
// The server runs it as the read-only role with a timeout and row cap.

import { api } from "../api.js";
import { h, icon, mount, toast } from "../dom.js";
import { num } from "../format.js";
import { isActive, route } from "../router.js";

const SCHEMA = [
  ["tracks", "one row per audio file", [
    "path", "folder_artist", "album_dir", "filename", "ext", "artist", "albumartist", "album", "title",
    "tracknumber", "discnumber", "date", "genre", "origalbum", "origalbumartist", "primary_artist",
    "norm_artist", "norm_title", "length_s", "bitrate_kbps", "sample_rate", "bits_per_sample",
    "channels", "size_bytes", "mtime", "loaded_at", "genres",
  ]],
  ["duplicates", "view", ["norm_artist", "norm_title", "copies", "paths"]],
  ["artists", "view", ["folder_artist", "tracks", "albums", "gb"]],
  ["index_status", "indexer state", ["state", "scanning", "files_found", "files_todo", "files_done", "last_sync_at"]],
];
const STORE = "crate.sql";

// The result as CSV text: a header line with the column names, then one line
// per row.
function toCsv(columns, rows) {
  // One field: null is empty, objects are JSON; a string that a spreadsheet
  // would read as a formula gets a leading apostrophe; fields with a quote,
  // comma or newline are quoted, with quotes doubled.
  const esc = (v) => {
    let s = v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);
    // A leading = + - @ would run as a formula when the file is opened in a spreadsheet.
    if (typeof v === "string" && /^[=+\-@\t\r]/.test(s)) s = `'${s}`;
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
}

// The text of a result cell: JSON for objects and arrays, the value as a
// string otherwise. Null (SQL NULL) stays null, so the grid can mark it.
function cellText(v) {
  if (v === null || v === undefined) return null;
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

route("sql", async (view, { token }) => {
  const editor = h("textarea.sql-editor", {
    spellcheck: "false", autocomplete: "off", autocapitalize: "off",
    "aria-label": "SQL query", rows: 9,
  });
  editor.value = localStorage.getItem(STORE) || "SELECT folder_artist, count(*) AS tracks\nFROM tracks\nGROUP BY 1\nORDER BY tracks DESC\nLIMIT 20";

  const runBtn = h("button.btn.btn-primary", { type: "button" }, icon("play", "fill"), "Run query");
  const csvBtn = h("button.btn.btn-ghost.btn-small", { type: "button", disabled: true }, icon("download-simple"), "Download CSV");
  const status = h("p.sql-status", { "aria-live": "polite" }, "Read-only. Ctrl+Enter runs the query.");
  const output = h("div.sql-output");
  const examples = h("ul.example-list");

  let last = null;

  mount(view, h("section.sql-page",
    h("header.page-head",
      h("h1.page-title", "SQL console"),
      h("p.page-sub", "Query the catalogue directly. Writes are refused, queries stop after 5 seconds and return at most 1,000 rows."),
    ),
    h("div.sql-layout",
      h("div.sql-main",
        h("div.editor-shell", editor,
          h("div.editor-bar", status, h("div.editor-actions", csvBtn, runBtn))),
        output,
      ),
      h("aside.sql-aside",
        h("h2.aside-title", "Examples"),
        examples,
        h("h2.aside-title", "Schema"),
        h("div.schema", SCHEMA.map(([name, kind, cols]) => h("details.schema-item", { open: name === "tracks" },
          h("summary", h("code", name), h("span.t-muted", ` ${kind}`)),
          h("ul.schema-cols", cols.map((c) => h("li", h("button.col-insert", {
            type: "button", title: `Insert ${c}`,
            onclick: () => insertAtCursor(c),
          }, c)))),
        ))),
      ),
    ),
  ));

  // Put `text` in the editor at the cursor (replacing a selection), leave the
  // cursor after it and focus the editor.
  function insertAtCursor(text) {
    const { selectionStart: a, selectionEnd: b, value } = editor;
    editor.value = value.slice(0, a) + text + value.slice(b);
    editor.selectionStart = editor.selectionEnd = a + text.length;
    editor.focus();
  }

  // Run the query in the editor: remember it in localStorage, send it, and
  // show the grid with the row count and time. A query the server refused
  // (`ok` false) shows its SQL error instead; a failed request shows that.
  // The last good result is kept for "Download CSV".
  async function run() {
    const query = editor.value.trim();
    if (!query) { editor.focus(); return; }
    localStorage.setItem(STORE, editor.value);
    runBtn.disabled = true;
    status.textContent = "Running…";
    output.classList.add("is-refreshing");
    try {
      const res = await api.post("sql", { query }, "sql");
      if (!isActive(token)) return;
      if (!res.ok) {
        last = null;
        csvBtn.disabled = true;
        status.textContent = `Refused after ${res.elapsed_ms} ms`;
        mount(output, h("div.error-box", { role: "alert" }, icon("prohibit"),
          h("div", h("p.sql-error", res.error), res.sqlstate ? h("p.t-muted", `SQLSTATE ${res.sqlstate}`) : null)));
        return;
      }
      last = res;
      csvBtn.disabled = !res.columns.length;
      status.textContent = `${num(res.row_count)} ${res.row_count === 1 ? "row" : "rows"} in ${res.elapsed_ms} ms${res.truncated ? `, stopped at ${num(res.max_rows)}` : ""}`;
      if (!res.columns.length) { mount(output, h("p.t-muted", "The statement returned no rows.")); return; }
      mount(output, h("div.grid-wrap",
        h("table.result-grid",
          h("thead", h("tr", h("th.rownum", "#"), res.columns.map((c) => h("th", c)))),
          h("tbody", res.rows.map((r, i) => h("tr",
            h("td.rownum", String(i + 1)),
            r.map((v) => {
              const text = cellText(v);
              return text === null
                ? h("td.is-null", "null")
                : h(`td${typeof v === "number" ? ".is-num" : ""}`, { title: text.length > 60 ? text : null }, text);
            })))),
        )));
    } catch (err) {
      if (!isActive(token)) return;
      status.textContent = "Not run";
      mount(output, h("div.error-box", { role: "alert" }, icon("warning-circle"), h("p", err.message)));
    } finally {
      runBtn.disabled = false;
      output.classList.remove("is-refreshing");
    }
  }

  runBtn.addEventListener("click", run);
  editor.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); run(); }
    if (e.key === "Tab" && !e.shiftKey) { e.preventDefault(); insertAtCursor("  "); }
  });
  csvBtn.addEventListener("click", () => {
    if (!last) return;
    const blob = new Blob([toCsv(last.columns, last.rows)], { type: "text/csv" });
    const a = h("a", { href: URL.createObjectURL(blob), download: "crate-query.csv" });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast("CSV downloaded");
  });

  try {
    const list = await api.get("sql/examples");
    if (!isActive(token)) return;
    mount(examples, list.map((ex) => h("li", h("button.example", {
      type: "button",
      onclick: () => { editor.value = ex.sql; run(); },
    }, icon("play"), ex.title))));
  } catch { /* examples are optional */ }
});
