// A spectrum of the playing audio, for the "Now playing" page. The audio
// element is wired to a Web Audio analyser the first time the visualizer is
// opened (that has to follow a click, which is how browsers allow sound
// through a new audio graph) and stays wired for as long as the page lives.

let ctx = null;
let analyser = null;

/** True where the browser can analyse the playing audio. */
export const supported = () => !!(window.AudioContext || window.webkitAudioContext);

/** The analyser the audio element plays through: created on the first call
 *  (from a click), reused afterwards. Null where the browser has no Web Audio. */
function analyserNode() {
  if (analyser) { ctx.resume?.(); return analyser; }
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) return null;
  ctx = new AudioCtx();
  const source = ctx.createMediaElementSource(document.getElementById("audio"));
  analyser = ctx.createAnalyser();
  analyser.fftSize = 256;
  analyser.smoothingTimeConstant = 0.82;
  source.connect(analyser);
  analyser.connect(ctx.destination);
  ctx.resume?.();
  return analyser;
}

/** Draw the spectrum on `canvas` until the returned function is called: bars
 *  from the theme's accent colour, mirrored faintly below the middle line.
 *  Returns a function that stops the drawing, or null without Web Audio. */
export function drawSpectrum(canvas) {
  const node = analyserNode();
  if (!node) return null;
  const bins = new Uint8Array(node.frequencyBinCount);
  const g = canvas.getContext("2d");
  const BARS = 56;
  let frame = 0;
  /** Paint one frame and ask for the next. */
  function paint() {
    frame = requestAnimationFrame(paint);
    const ratio = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, hgt = canvas.clientHeight;
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(hgt * ratio)) {
      canvas.width = Math.round(w * ratio); canvas.height = Math.round(hgt * ratio);
    }
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, w, hgt);
    node.getByteFrequencyData(bins);
    const style = getComputedStyle(canvas);
    const accent = style.getPropertyValue("--accent").trim() || "#f2b544";
    const glow = style.getPropertyValue("--violet").trim() || accent;
    const mid = hgt * 0.62, gap = 4, bw = Math.max(2, (w - gap * (BARS - 1)) / BARS);
    const paintBars = g.createLinearGradient(0, mid, 0, 0);
    paintBars.addColorStop(0, glow); paintBars.addColorStop(0.55, accent); paintBars.addColorStop(1, accent);
    for (let i = 0; i < BARS; i++) {
      // The upper bins are nearly empty for music: use the lower three quarters.
      const v = bins[Math.floor((i / BARS) * bins.length * 0.75)] / 255;
      const bh = Math.max(3, v * v * mid * 0.96);
      const x = i * (bw + gap);
      g.fillStyle = paintBars;
      g.beginPath(); g.roundRect(x, mid - bh, bw, bh, Math.min(4, bw / 2)); g.fill();
      g.globalAlpha = 0.22;
      g.beginPath(); g.roundRect(x, mid + 4, bw, bh * 0.45, Math.min(4, bw / 2)); g.fill();
      g.globalAlpha = 1;
    }
  }
  paint();
  return () => cancelAnimationFrame(frame);
}
