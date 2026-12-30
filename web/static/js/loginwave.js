// The moving background of the login screen: a sound wave drawn in thin lines
// of the accent colour. The lines make a band, wide where the "music" is loud
// and narrow where it is quiet; beats travel slowly along it from left to
// right, and the pointer makes the wave louder where it is. Drawn on a canvas
// behind the card of the login and setup screens, at most 30 times a second,
// and only while that screen is up. With "reduce motion" one still frame is drawn.

const LINES = 26;              // thin lines in the band
const STEP = 8;                // horizontal distance between points, px
const FRAME_MS = 1000 / 30;
const BEATS = 4;               // loud places moving along the wave at once

/**
 * Draw the wave on a new canvas inside `host` (put first, behind the rest).
 * Returns a function that stops it and removes the canvas.
 */
export function startWave(host) {
  const canvas = document.createElement("canvas");
  canvas.className = "login-wave";
  canvas.setAttribute("aria-hidden", "true");
  host.prepend(canvas);
  const ctx = canvas.getContext("2d");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let width = 0, height = 0, stroke = null, glow = false;
  let midAt = 0.5;              // the band's height on the screen (0 top .. 1 bottom)
  let frame = 0, last = 0;
  const pointer = { tx: 0.5, ty: -1, x: 0.5, y: -1 };   // as fractions of the screen; y < 0: no pointer

  // Fit the canvas to the screen and read the accent colour (themes differ).
  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    width = host.clientWidth || innerWidth;
    height = host.clientHeight || innerHeight;
    // Wide screens: straight through the middle, either side of the card. A
    // phone's card fills the middle, so the band goes under it there.
    midAt = width < 640 ? 0.82 : 0.5;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const css = getComputedStyle(document.documentElement);
    const accent = css.getPropertyValue("--accent").trim() || "#f9c31f";
    glow = css.getPropertyValue("color-scheme").trim() !== "light";
    stroke = ctx.createLinearGradient(0, 0, width, 0);
    stroke.addColorStop(0, "transparent");
    stroke.addColorStop(0.12, accent);
    stroke.addColorStop(0.88, accent);
    stroke.addColorStop(1, "transparent");
  }

  // How loud the wave is at x (0..1 across the screen) at `time` seconds: a
  // quiet floor, the beats passing by, and the pointer.
  function loudness(x, time) {
    let level = 0.16;
    for (let k = 0; k < BEATS; k++) {
      const run = time * 0.045 + k / BEATS;
      const pass = Math.floor(run);
      const at = (run - pass) * 1.4 - 0.2;
      // Each pass of a beat has its own strength, and it throbs a little.
      const strength = (0.35 + 0.5 * Math.sin(pass * 2.3 + k * 1.7) ** 2) * (0.82 + 0.18 * Math.sin(time * 2.2 + k));
      const d = x - at;
      level += strength * Math.exp(-(d * d) / 0.009);
    }
    if (pointer.y >= 0) {
      const near = Math.exp(-((pointer.y - midAt) ** 2) / 0.08);   // louder the nearer the band
      const d = x - pointer.x;
      level += 0.55 * near * Math.exp(-(d * d) / 0.006);
    }
    return level;
  }

  // One frame at `time` seconds.
  function draw(time) {
    ctx.clearRect(0, 0, width, height);
    ctx.lineWidth = 1;
    ctx.globalCompositeOperation = glow ? "lighter" : "source-over";
    ctx.globalAlpha = glow ? 0.2 : 0.22;
    ctx.strokeStyle = stroke;
    const mid = height * midAt;
    const tall = Math.min(height * (width < 640 ? 0.12 : 0.24), 240);
    const levels = [];
    for (let x = -STEP; x <= width + STEP; x += STEP) levels.push(loudness(x / width, time));
    for (let j = 0; j < LINES; j++) {
      const v = (j / (LINES - 1)) * 2 - 1;   // -1 (bottom edge of the band) .. 1 (top)
      ctx.beginPath();
      let i = 0;
      for (let x = -STEP; x <= width + STEP; x += STEP, i++) {
        const u = x / width;
        // The band's edge follows the loudness; each line shimmers on its own.
        const shimmer = 0.86 + 0.14 * Math.sin(u * 23 + time * 1.3 + j * 0.45);
        const ripple = Math.sin(u * 9 + time * 0.7 + j * 0.13) * tall * 0.035;
        const y = mid - v * levels[i] * tall * shimmer + ripple;
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }
  }

  // The animation loop; the pointer is eased so the wave swells smoothly.
  function tick(now) {
    frame = requestAnimationFrame(tick);
    if (now - last < FRAME_MS) return;
    last = now;
    pointer.x += (pointer.tx - pointer.x) * 0.08;
    pointer.y = pointer.ty < 0 ? -1 : pointer.y < 0 ? pointer.ty : pointer.y + (pointer.ty - pointer.y) * 0.08;
    draw(now / 1000);
  }

  // Follow the pointer over the login screen.
  const onMove = (ev) => { pointer.tx = ev.clientX / width; pointer.ty = ev.clientY / height; };
  const onLeave = () => { pointer.ty = -1; };
  const onResize = () => { resize(); if (still) draw(40); };

  resize();
  if (still) draw(40);
  else {
    frame = requestAnimationFrame(tick);
    host.addEventListener("pointermove", onMove);
    host.addEventListener("pointerleave", onLeave);
  }
  window.addEventListener("resize", onResize);
  // A new theme (the setup screen's Look step) has another accent: draw with it.
  const themeWatch = new MutationObserver(onResize);
  themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  return () => {
    cancelAnimationFrame(frame);
    window.removeEventListener("resize", onResize);
    themeWatch.disconnect();
    host.removeEventListener("pointermove", onMove);
    host.removeEventListener("pointerleave", onLeave);
    canvas.remove();
  };
}
