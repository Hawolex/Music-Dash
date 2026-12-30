// Cover Flow: browse the library's album sleeves in a 3D carousel, like the
// iPod. The centre sleeve faces you; the rest fan back in perspective. Wheel,
// drag, arrow keys or the scrubber move through them; the centre sleeve opens
// its album. Only a window of sleeves around the centre is in the DOM, so it
// stays smooth across a whole library. Works in both themes. A genre row under
// the order buttons narrows the wall to one genre (the most common ones as
// buttons, the rest in a list), in whichever order is picked, and a button at
// its end hides the Various Artists compilations.

import { api } from "../api.js";
import { albumItems, attachMenu } from "../contextmenu.js";
import { coverUrl, emptyLibrary, errorBox, h, mount } from "../dom.js";
import { num, plural } from "../format.js";
import { isActive, onCleanup, replaceParams, route } from "../router.js";
import { albumTracks } from "../tiles.js";

const SORTS = [["artist", "By artist"], ["title", "By album"], ["recent", "Recent"]];
const GENRE_BUTTONS = 10;   // the most common genres shown as buttons; the rest go in a list
const WINDOW = 9;    // sleeves kept in the DOM on each side of the centre
const ANGLE = 60;    // how far the side sleeves rotate (degrees)
const WHEEL_STEP = 50;   // wheel delta (px) that counts as one move
const WHEEL_GAP = 45;    // least time (ms) between two wheel moves
const ZOOM = 0.09;       // the centre sleeve is this much larger (9 %)
const SETTLE_MS = 140;   // quiet time after the last move before the centre sleeve is presented

/** The album page link for one album row. */
const albumHref = (a) => `#/album/${encodeURIComponent(a.artist)}/${encodeURIComponent(a.dir)}`;

route("coverflow", async (view, { params, token }) => {
  const state = { sort: params.get("sort") || "artist", genre: params.get("genre") || "", noVa: params.get("nova") === "1", i: Number(params.get("i") || 0) };
  let genres = [];                // [{genre, tracks}] most common first, from /api/facets
  let albums = [];
  let size = 300;                 // sleeve side in px, set from the stage size
  const nodes = new Map();        // album index -> { el, link } kept across layouts
  let dragged = false;            // true just after a drag, so the click is ignored

  const count = h("p.page-sub", "\u00a0");   // a blank line until the count comes: nothing below moves
  const sortGroup = h("div.segmented", { role: "group", "aria-label": "Order the sleeves" });
  const genreRow = h("div.cf-genres", { role: "group", "aria-label": "Genre" });
  const track = h("div.cf-track");
  const stage = h("div.cf-stage", { tabindex: "0", "aria-label": "Cover Flow", "aria-roledescription": "carousel" }, track);
  const capTitle = h("a.cf-cap-title");
  const capArtist = h("span.cf-cap-artist");
  const caption = h("p.cf-caption", capTitle, capArtist);
  const scrub = h("input.cf-scrub", { type: "range", min: "0", max: "0", value: "0", "aria-label": "Jump through the albums" });

  mount(view, h("section.cf-page",
    h("header.page-head",
      h("h1.page-title", "Cover Flow"),
      count,
    ),
    h("div.toolbar.cf-toolbar", sortGroup),
    genreRow,
    stage, caption, scrub,
  ));

  // Keep the sort, and the centred album, in the URL so a reload or shared
  // link lands on the same place (defaults left out).
  function sync() {
    const usp = new URLSearchParams();
    if (state.sort !== "artist") usp.set("sort", state.sort);
    if (state.genre) usp.set("genre", state.genre);
    if (state.noVa) usp.set("nova", "1");
    if (state.i > 0) usp.set("i", String(state.i));
    replaceParams(usp);
  }

  // The 3D transform for a sleeve that sits `offset` places from the centre:
  // the centre one faces front, lifts toward you and is ZOOM larger; the
  // others step aside and rotate away, sinking back as they get further off. `offset` may be
  // fractional while dragging, so the curve is continuous through the centre:
  // inside one place of the middle the sleeve eases from flat-and-forward to
  // the first fanned position, then steps evenly outward beyond that.
  function sleeveTransform(offset) {
    const sign = offset < 0 ? -1 : 1;
    const a = Math.abs(offset);
    let x, z, rot;
    if (a <= 1) {
      x = sign * a * size * 0.54;
      z = 60 + a * (-size * 0.42 - 8 - 60);
      rot = -sign * ANGLE * a;
    } else {
      x = sign * (size * 0.54 + (a - 1) * size * 0.30);
      z = -size * 0.42 - Math.min(a, 6) * 8;
      rot = -sign * ANGLE;
    }
    // The centre sleeve is a little larger, easing back to full size one place out.
    const scale = 1 + ZOOM * Math.max(0, 1 - a);
    return `translate(-50%, -50%) translateX(${x}px) translateZ(${z}px) rotateY(${rot}deg) scale(${scale.toFixed(3)})`;
  }

  // Build one sleeve element (front face plus its reflection) for album `i`.
  // Clicking the centre sleeve opens the album; clicking another centres it.
  function makeSleeve(i) {
    const a = albums[i];
    const src = coverUrl({ dir: `${a.artist}/${a.dir}` }, 420);
    // The faces sit in a wrapper of their own (.cf-pop), so the "presented" bounce
    // can scale them without touching the 3D placement set on the link.
    const link = h("a.cf-cover", { href: albumHref(a), draggable: "false", "aria-label": `${a.album || a.dir} by ${a.artist}` },
      h("span.cf-pop",
        h("img.cf-face", { src, alt: "", draggable: "false" }),
        h("img.cf-reflect", { src, alt: "", "aria-hidden": "true", draggable: "false" })),
    );
    link.addEventListener("click", (ev) => {
      if (dragged) { ev.preventDefault(); return; }
      if (i !== state.i) { ev.preventDefault(); setCurrent(i); }
    });
    // Right-click (or a long press) gives the album menu: play, queue, playlist, iPod.
    attachMenu(link, () => albumItems({ artist: a.artist, dir: a.dir, title: a.album }, () => albumTracks(a.artist, a.dir)),
      { title: a.album || a.dir });
    return { el: link, link };
  }

  // Position every sleeve in the window around the centre, creating and
  // dropping elements as the window moves so the DOM stays small. `center` may
  // be fractional (during a drag) so the sleeves follow the finger smoothly;
  // the window itself is built around the nearest whole album.
  function layout(center = state.i) {
    const mid = Math.round(center);
    const lo = Math.max(0, mid - WINDOW);
    const hi = Math.min(albums.length - 1, mid + WINDOW);
    for (const [i, node] of nodes) {
      if (i < lo || i > hi) { node.el.remove(); nodes.delete(i); }
    }
    for (let i = lo; i <= hi; i++) {
      let node = nodes.get(i);
      if (!node) { node = makeSleeve(i); nodes.set(i, node); track.appendChild(node.el); }
      const offset = i - center;
      node.el.style.transform = sleeveTransform(offset);
      node.el.style.zIndex = String(100 - Math.round(Math.abs(offset)));
      node.el.style.opacity = Math.abs(offset) >= WINDOW - 1 ? "0" : "1";
      node.el.classList.toggle("is-center", Math.round(offset) === 0);
    }
  }

  // Put the centred album's title and artist in the caption and link them.
  function paintCaption() {
    const a = albums[state.i];
    if (!a) return;
    capTitle.textContent = a.album || a.dir;
    capTitle.href = albumHref(a);
    capArtist.textContent = `${a.artist} · ${plural(a.tracks, "track")}`;
  }

  // Centre album `i` (clamped), then repaint the sleeves, caption and scrubber.
  function setCurrent(i) {
    const next = Math.max(0, Math.min(albums.length - 1, i));
    if (next === state.i && nodes.size) return;
    state.i = next;
    scrub.value = String(next);
    layout();
    paintCaption();
    sync();
    presentSoon();
  }

  let settleTimer = 0;
  // Once the moving stops, present the centre sleeve: a short bounce toward you
  // (CSS .cf-presented). Not on every step of a fast scroll: only where it lands.
  function presentSoon() {
    clearTimeout(settleTimer);
    settleTimer = setTimeout(() => {
      const pop = nodes.get(state.i)?.el.querySelector(".cf-pop");
      if (!pop) return;
      pop.classList.remove("cf-presented");
      void pop.offsetWidth;   // restart the animation when the same sleeve is presented again
      pop.classList.add("cf-presented");
    }, SETTLE_MS);
  }
  onCleanup(() => clearTimeout(settleTimer));

  /** Move the centre by `d` places. */
  const move = (d) => setCurrent(state.i + d);

  // Size the sleeves to the stage and lay them out again; called on load and
  // whenever the window resizes.
  function measure() {
    const w = stage.clientWidth || 800;
    const hgt = stage.clientHeight || 500;
    size = Math.round(Math.max(150, Math.min(hgt * 0.6, w * 0.42, 440)));
    stage.style.setProperty("--cf-size", `${size}px`);
    if (albums.length) layout();
  }

  let wheelAcc = 0;
  let wheelAt = 0;          // time of the last wheel move
  // Turn wheel movement (either axis) into moves: one cover per wheel notch,
  // and at most one per event. Turning the other way starts afresh, and what
  // is left over after a move is dropped, so a big notch never leaves a
  // backlog that keeps moving the old way. A short gap between moves keeps a
  // trackpad's coasting from racing through the library.
  function onWheel(ev) {
    ev.preventDefault();
    let d = Math.abs(ev.deltaX) >= Math.abs(ev.deltaY) ? ev.deltaX : ev.deltaY;
    if (ev.deltaMode === 1) d *= 40;          // lines (Firefox) to pixels
    else if (ev.deltaMode === 2) d *= 800;    // pages to pixels
    if (!d) return;
    if (Math.sign(d) !== Math.sign(wheelAcc)) wheelAcc = 0;
    wheelAcc += d;
    if (Math.abs(wheelAcc) < WHEEL_STEP || ev.timeStamp - wheelAt < WHEEL_GAP) return;
    move(Math.sign(wheelAcc));
    wheelAcc = 0;
    wheelAt = ev.timeStamp;
  }

  let dragX = null;
  let dragFrom = 0;
  let dragCenter = 0;
  let dragPointer = null;   // the pointer that went down, captured only once it really drags
  // Drag across the stage to spin through the sleeves; a real drag suppresses
  // the click that would otherwise open an album. While dragging the sleeves
  // follow the finger continuously (no snap), so a touch feels 1:1.
  function onDown(ev) {
    if (ev.button !== 0) return;   // a right-click opens the menu, it does not drag
    dragX = ev.clientX;
    dragFrom = state.i;
    dragCenter = state.i;
    dragged = false;
    dragPointer = ev.pointerId;
    // No pointer capture yet: with the stage capturing, the click of a plain
    // tap would go to the stage instead of the sleeve, and never open the album.
  }
  // Follow the pointer: one sleeve width of travel shifts the stack one place,
  // so the cover stays under the finger. The centre moves by a fraction, so
  // the carousel tracks smoothly instead of jumping a whole album at a time.
  function onMove(ev) {
    if (dragX === null) return;
    const raw = dragFrom + (dragX - ev.clientX) / (size * 0.54);
    dragCenter = Math.max(0, Math.min(albums.length - 1, raw));
    if (!dragged && Math.abs(dragCenter - dragFrom) > 0.08) {
      dragged = true;
      stage.classList.add("cf-dragging");
      stage.setPointerCapture?.(dragPointer);   // keep the drag when the pointer leaves the stage
    }
    if (!dragged) return;
    layout(dragCenter);
    const near = Math.round(dragCenter);
    scrub.value = String(near);
    if (near !== state.i) { state.i = near; paintCaption(); }
  }
  // End a drag: snap to the nearest album (with the easing back on) and keep
  // `dragged` set briefly so the trailing click is ignored.
  function onUp() {
    if (dragX === null) return;
    dragX = null;
    if (!dragged) return;   // a tap: the sleeve's own click opens or centres it
    stage.classList.remove("cf-dragging");
    const target = Math.round(dragCenter);
    state.i = -1;            // force setCurrent to repaint even if unchanged
    setCurrent(target);
    if (dragged) setTimeout(() => { dragged = false; }, 0);
  }

  // Keyboard control while the stage has focus: arrows and Home/End move,
  // Page keys jump ten, Enter opens the centred album.
  function onKey(ev) {
    const jumps = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10, Home: -albums.length, End: albums.length };
    if (ev.key in jumps) { ev.preventDefault(); move(jumps[ev.key]); }
    else if (ev.key === "Enter") { const a = albums[state.i]; if (a) location.hash = albumHref(a); }
  }

  // Draw the sort buttons with the active one pressed; picking another reloads.
  function paintSort() {
    mount(sortGroup, SORTS.map(([v, label]) => h("button", {
      type: "button", "aria-pressed": String(state.sort === v),
      onclick: () => { if (state.sort !== v) { state.sort = v; state.i = 0; paintSort(); load(); } },
    }, label)));
  }

  // Draw the genre row: "All genres", the most common genres as buttons and the
  // rest in a list (a genre picked from the list shows as chosen there).
  // Picking one starts the wall again at its first album.
  function paintGenres() {
    if (!genres.length) { genreRow.hidden = true; return; }
    genreRow.hidden = false;
    const pick = (g) => { if (g !== state.genre) { state.genre = g; state.i = 0; paintGenres(); load(); } };
    const chip = (g, label) => h("button.chip", { type: "button", "aria-pressed": String(state.genre.toLowerCase() === g.toLowerCase()), onclick: () => pick(g) }, label);
    const top = genres.slice(0, GENRE_BUTTONS);
    const rest = genres.slice(GENRE_BUTTONS, 80);
    const inRest = state.genre && !top.some((g) => g.genre.toLowerCase() === state.genre.toLowerCase());
    mount(genreRow, [
      chip("", "All genres"),
      ...top.map((g) => chip(g.genre, g.genre)),
      rest.length ? h("select.select.select-small.cf-genre-more", { "aria-label": "More genres", onchange: (ev) => pick(ev.target.value) },
        h("option", { value: "", selected: !inRest || null }, "More genres…"),
        rest.map((g) => h("option", { value: g.genre, selected: (inRest && g.genre.toLowerCase() === state.genre.toLowerCase()) || null }, g.genre))) : null,
      h("button.chip.cf-no-va", {
        type: "button", "aria-pressed": String(state.noVa), title: "Hide the compilations (Various Artists)",
        onclick: () => { state.noVa = !state.noVa; state.i = 0; paintGenres(); load(); },
      }, "No Various Artists"),
    ]);
  }

  // Fetch the albums for the current sort and build the carousel; shows the
  // empty-library state when there is nothing, or an error with a retry.
  async function load() {
    stage.setAttribute("aria-busy", "true");
    try {
      const data = await api.get("albums", { sort: state.sort, genre: state.genre, no_va: state.noVa ? 1 : "" }, "coverflow");
      if (!isActive(token)) return;
      albums = data.albums || [];
      nodes.forEach((node) => node.el.remove());
      nodes.clear();
      stage.removeAttribute("aria-busy");
      if (!albums.length && !state.genre && !state.noVa) { mount(view, emptyLibrary()); return; }
      count.textContent = state.genre ? `${num(albums.length)} albums in ${state.genre}` : `${num(albums.length)} albums`;
      if (!albums.length) {   // nothing left: only mixes, loose songs or (hidden) compilations
        capTitle.textContent = state.genre ? "No albums in this genre" : "No albums";
        capTitle.removeAttribute("href");
        capArtist.textContent = state.noVa ? "The rest are Various Artists compilations." : "Its songs are in mixes or loose singles.";
        scrub.max = "0";
        sync();
        return;
      }
      state.i = Math.max(0, Math.min(albums.length - 1, state.i));
      scrub.max = String(albums.length - 1);
      scrub.value = String(state.i);
      measure();
      paintCaption();
      sync();
    } catch (err) {
      if (!isActive(token)) return;
      mount(view, errorBox(err, () => load()));
    }
  }

  stage.addEventListener("wheel", onWheel, { passive: false });
  stage.addEventListener("pointerdown", onDown);
  stage.addEventListener("pointermove", onMove);
  stage.addEventListener("pointerup", onUp);
  stage.addEventListener("pointercancel", onUp);
  stage.addEventListener("keydown", onKey);
  scrub.addEventListener("input", () => setCurrent(Number(scrub.value)));
  const onResize = () => measure();
  window.addEventListener("resize", onResize);
  onCleanup(() => window.removeEventListener("resize", onResize));

  paintSort();
  // The genres for the row; Cover Flow works without them.
  api.get("facets").then((f) => { genres = (f?.genres || []).filter((g) => g.genre); paintGenres(); }).catch(() => {});
  await load();
  // Focus for the arrow keys, without the orange ring on arrival; Tab still shows it.
  if (isActive(token)) stage.focus({ preventScroll: true, focusVisible: false });
});
