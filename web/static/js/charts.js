// Small HTML/CSS charts for the stats page, following the dataviz rules:
// thin marks with 4px rounded data-ends, hairline grid, text in text colours,
// selective direct labels, hover/focus tooltips, and a table view for each.

import { h } from "./dom.js";

// ---------------------------------------------------------------- tooltip

let tip;
/** The one tooltip element all charts share; created and added to the page on first use. */
function tooltip() {
  if (!tip) {
    tip = h("div.chart-tip", { role: "tooltip", hidden: true });
    document.body.append(tip);
  }
  return tip;
}

/** Attach a tooltip (title line + value line) to a mark. */
function withTip(el, title, value) {
  el.tabIndex = 0;
  // A label on a plain span is ignored by screen readers; as an image it is read out.
  if (!el.hasAttribute("role")) el.setAttribute("role", "img");
  el.setAttribute("aria-label", `${title}: ${value}`);
  // Fill the tooltip and place it centred above the point (x, y), kept inside the window.
  const show = (x, y) => {
    const t = tooltip();
    t.replaceChildren(h("strong", title), h("span", value));
    t.hidden = false;
    const r = t.getBoundingClientRect();
    const left = Math.min(Math.max(8, x - r.width / 2), window.innerWidth - r.width - 8);
    t.style.transform = `translate(${left}px, ${Math.max(8, y - r.height - 12)}px)`;
  };
  const hide = () => { tooltip().hidden = true; };
  el.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
  el.addEventListener("pointerleave", hide);
  el.addEventListener("focus", () => { const r = el.getBoundingClientRect(); show(r.left + r.width / 2, r.top); });
  el.addEventListener("blur", hide);
  return el;
}

/** A clean tick step (1, 2, 2.5 or 5 x 10^n) giving about four intervals up to `v`. */
function niceStep(v) {
  if (v <= 0) return 1;
  const raw = v / 4;
  const pow = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].find((s) => s * pow >= raw) * pow;
}

const compact = new Intl.NumberFormat("en-GB", { notation: "compact", maximumFractionDigits: 1 });
const full = new Intl.NumberFormat("en-GB");
const tick = (v, max) => (max >= 10000 ? compact.format(v) : full.format(v));

// ---------------------------------------------------------------- figure frame

/**
 * Wrap a chart with a title, an optional note, and a "Table" toggle that
 * swaps the plot for an accessible data table.
 */
export function figure({ title, note, chart, table, wide = false, legend = null }) {
  const body = h("div.figure-body", chart);
  const toggle = h("button.figure-toggle", { type: "button", "aria-pressed": "false" }, "Table");
  toggle.addEventListener("click", () => {
    const showTable = toggle.getAttribute("aria-pressed") !== "true";
    toggle.setAttribute("aria-pressed", String(showTable));
    body.replaceChildren(showTable ? dataTable(table) : chart);
  });
  return h(`figure.figure${wide ? ".is-wide" : ""}`,
    h("figcaption.figure-head",
      h("div", h("h3.figure-title", title), note ? h("p.figure-note", note) : null),
      toggle,
    ),
    legend,
    body,
  );
}

/** The table view of a chart: `columns` are the header cells and `rows` the
 *  cells of each row; every column but the first is right-aligned. */
function dataTable({ columns, rows }) {
  return h("div.figure-table-wrap",
    h("table.figure-table",
      h("thead", h("tr", columns.map((c, i) => h(`th${i ? ".r" : ""}`, c)))),
      h("tbody", rows.map((r) => h("tr", r.map((v, i) => h(`td${i ? ".r.num" : ""}`, v))))),
    ),
  );
}

// ---------------------------------------------------------------- horizontal bars

/**
 * Ranked horizontal bars. items: [{ label, value, href?, display? }]
 * The value is printed at the bar tip; one series, so no legend.
 * `row(li, item)` may dress each row (a right-click menu, say) and returns it.
 */
export function barList(items, { format = full.format, tipLabel = "", row = null } = {}) {
  const max = Math.max(...items.map((d) => d.value), 1);
  return h("ol.barlist",
    items.map((d) => {
      const pct = (d.value / max) * 100;
      const bar = withTip(h("span.barlist-bar", { style: { width: `calc((100% - 72px) * ${Math.max(pct, 0.6) / 100})` } }),
        d.label, `${format(d.value)}${tipLabel ? ` ${tipLabel}` : ""}`);
      const li = h("li.barlist-row",
        d.href ? h("a.barlist-label", { href: d.href }, d.label) : h("span.barlist-label", d.label),
        h("span.barlist-track", bar, h("span.barlist-value.num", d.display ?? format(d.value))),
      );
      return row ? row(li, d) : li;
    }),
  );
}

// ---------------------------------------------------------------- columns

/**
 * Vertical columns on a shared baseline with a hairline grid.
 * items: [{ label, value }]. Labels the tallest column only; the rest via tooltip/table.
 */
export function columns(items, { format = full.format, unit = "tracks" } = {}) {
  const step = niceStep(Math.max(...items.map((d) => d.value), 1));
  const max = Math.ceil(Math.max(...items.map((d) => d.value), 1) / step) * step;
  const ticks = Array.from({ length: Math.round(max / step) + 1 }, (_, i) => i * step);
  const peak = Math.max(...items.map((d) => d.value));

  return h("div.columns",
    h("div.columns-grid", { "aria-hidden": "true" },
      ticks.slice().reverse().map((t) => h("div.columns-tick", h("span.num", tick(t, max))))),
    h("div.columns-plot", { style: { gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))` } },
      items.map((d) => {
        const col = withTip(h("span.column-bar", { style: { height: `${(d.value / max) * 100}%` } }),
          d.label, `${format(d.value)} ${unit}`);
        return h("div.column",
          h("div.column-stack",
            d.value === peak && d.value > 0 ? h("span.column-value.num", { style: { bottom: `${(d.value / max) * 100}%` } }, compact.format(d.value)) : null,
            col),
          h("span.column-label", d.label),
        );
      }),
    ),
  );
}

// ---------------------------------------------------------------- segmented bar

/**
 * One whole split into parts (tall segmented bar). items: [{ label, value, color, ink }]
 * `ink` is the label colour inside the block (white or near-black by fill luminance).
 * Shares are printed inside a block only when there is room; the legend names the parts.
 */
export function segmented(items, { format = full.format, legend: showLegend = true } = {}) {
  const total = items.reduce((s, d) => s + d.value, 0) || 1;
  const bar = h("div.segbar",
    items.filter((d) => d.value > 0).map((d) => {
      const share = d.value / total;
      const pct = share * 100;
      const label = pct >= 9 ? `${pct >= 10 ? Math.round(pct) : pct.toFixed(1)}%` : "";
      return withTip(h("span.segbar-part", { style: { flexGrow: String(share), background: d.color, color: d.ink || "#13222a" } }, label ? h("span", label) : null),
        d.label, `${format(d.value)} (${pct.toFixed(1)}%)`);
    }),
  );
  const legend = h("ul.legend",
    items.map((d) => h("li", h("span.swatch", { style: { background: d.color } }), d.label)));
  return h("div.segmented-figure", bar, showLegend ? legend : null);
}
