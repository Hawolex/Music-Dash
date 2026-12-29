// Samples a representative colour from a cover image so a page (or the
// player) can take on the tint of the record it shows.

const cache = new Map();

/**
 * Resolve to an "r g b" string for the image at `url`, favouring saturated
 * mid-tones over the average (which tends towards mud).
 */
export function sampleColor(url) {
  if (cache.has(url)) return cache.get(url);
  const promise = new Promise((resolve) => {
    const img = new Image();
    img.decoding = "async";
    img.onload = () => {
      try {
        const size = 24;
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = size;
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(img, 0, 0, size, size);
        const data = ctx.getImageData(0, 0, size, size).data;
        let best = null, bestScore = -1, sum = [0, 0, 0];
        for (let i = 0; i < data.length; i += 4) {
          const r = data[i], g = data[i + 1], b = data[i + 2];
          sum[0] += r; sum[1] += g; sum[2] += b;
          const max = Math.max(r, g, b), min = Math.min(r, g, b);
          const light = (max + min) / 510;
          const sat = max === min ? 0 : (max - min) / (255 - Math.abs(max + min - 255));
          const score = sat * (1 - Math.abs(light - 0.5) * 1.6);
          if (score > bestScore) { bestScore = score; best = [r, g, b]; }
        }
        const n = data.length / 4;
        const avg = sum.map((v) => v / n);
        // Blend the most vivid pixel with the average so it stays representative.
        const pick = bestScore > 0.25 ? best.map((v, i) => v * 0.7 + avg[i] * 0.3) : avg;
        resolve(pick.map((v) => Math.round(v)).join(" "));
      } catch {
        resolve(null);
      }
    };
    img.onerror = () => resolve(null);
    img.src = url;
  });
  cache.set(url, promise);
  return promise;
}

/** Apply the sampled colour of `url` to `--ambient` on `el`. */
export async function tint(el, url, prop = "--ambient") {
  const rgb = await sampleColor(url);
  if (rgb) el.style.setProperty(prop, rgb);
}
