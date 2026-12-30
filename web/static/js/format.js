// Formatting helpers for durations, sizes, counts and audio quality.

const nf = new Intl.NumberFormat("en-GB");

/** A whole number with thousands separators ("1,918"); anything that is not a number becomes "0". */
export const num =(n) => nf.format(Math.round(Number(n) || 0));

/** 245.3 -> "4:05", 3725 -> "1:02:05" */
export function clock(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const pad = (v) => String(v).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`;
}

/** Long durations in words: "4 h 12 min", "1,918 hours". */
export function duration(seconds) {
  const s = Number(seconds) || 0;
  if (s >= 100 * 3600) return `${num(s / 3600)} hours`;
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  if (!h) return `${m} min`;
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** Bytes in decimal units, matching the `artists.gb` view. */
export function bytes(b) {
  const v = Number(b) || 0;
  if (v >= 1e12) return `${(v / 1e12).toFixed(2)} TB`;
  if (v >= 1e9) return `${(v / 1e9).toFixed(v >= 1e11 ? 0 : 1)} GB`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e8 ? 0 : 1)} MB`;
  if (v >= 1e3) return `${Math.round(v / 1e3)} kB`;
  return `${v} B`;
}

/** Space on an iPod the way Windows and iTunes count it (1 GB = 1024^3 bytes):
 *  "7.39 GB", "830 MB". For the drive only; the library uses `bytes`. */
export function driveBytes(b) {
  const v = Number(b) || 0;
  return v >= 2 ** 30 ? `${(v / 2 ** 30).toFixed(2)} GB` : `${Math.round(v / 2 ** 20)} MB`;
}

/** Split bytes into a value and unit for large display figures. */
export function bytesParts(b) {
  const [value, unit] = bytes(b).split(" ");
  return { value, unit };
}

/** A playing speed as shown on buttons: 1.5 -> "1.5×". */
export const fmtSpeed = (rate) => `${rate}×`;

/** A sample rate in Hz as "44.1 kHz" or "48 kHz"; "" when there is none. */
export function khz(rate) {
  if (!rate) return "";
  const k = rate / 1000;
  return `${Number.isInteger(k) ? k : k.toFixed(1)} kHz`;
}

/** "16/44.1 · 1,411 kbps" for lossless; "320 kbps · 44.1 kHz" for lossy. */
export function quality(t) {
  const rate = t.sample_rate ? (t.sample_rate / 1000).toString() : "?";
  if (t.lossless) return `${t.bits_per_sample || 16}/${rate} · ${num(t.bitrate_kbps)} kbps`;
  return `${num(t.bitrate_kbps)} kbps · ${rate} kHz`;
}

/** Short label for the player: "FLAC 24/96", "MP3 320". */
export function qualityShort(t) {
  const ext = (t.ext || "").toUpperCase();
  if (t.lossless) return `${ext} ${t.bits_per_sample || 16}/${(t.sample_rate || 0) / 1000}`;
  return `${ext} ${t.bitrate_kbps}`;
}

const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
/** "3 days ago", "yesterday" */
export function ago(iso) {
  if (!iso) return "";
  // File mtimes can sit slightly in the future (timezone of the loader); treat as now.
  const diff = Math.min(0, (new Date(iso).getTime() - Date.now()) / 1000);
  const units = [["year", 31536000], ["month", 2592000], ["week", 604800], ["day", 86400], ["hour", 3600], ["minute", 60]];
  for (const [unit, secs] of units) {
    if (Math.abs(diff) >= secs) return rtf.format(Math.round(diff / secs), unit);
  }
  return "just now";
}

/** decodeURIComponent that gives the text back as it is when it is not valid ("100%"). */
export function safeDecode(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/** "1 song", "3 songs": the count with the right form of the word. */
export function plural(n, one, many = `${one}s`) {
  return `${num(n)}\u00a0${Number(n) === 1 ? one : many}`;   // no line break between number and word
}
