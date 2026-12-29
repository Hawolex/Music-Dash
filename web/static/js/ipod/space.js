// Space on the iPod. The File System Access API cannot ask a drive for its size
// or free space, so the used space is the sum of every file on the drive. The
// capacity is what the owner set for that iPod (kept on the server with it,
// devices.js), else it is worked out from its model, else guessed from the used
// space: the smallest common iPod size that fits.

import { rootHandle } from "./device.js";
import { askText } from "../dialog.js";
import { setSize } from "./devices.js";

const SIZES_GB = [1, 2, 4, 8, 16, 30, 32, 60, 64, 80, 120, 160];
const HIDDEN_BYTES = 48e6;   // missing before the computer sees the drive (measured on an 8 GB nano 3)
const FAT_SHARE = 0.002;     // the two FAT32 tables: 8 bytes for every 4 kB cluster

/** The bytes that can be used on an iPod sold as `gb` GB (1 GB = 1e9 bytes): a
 *  fixed part and a share of the size are lost. Gives 7.936 GB for an 8 GB nano
 *  (as measured) and 27.84 GB as iTunes counts for a 30 GB iPod (as reported). */
export const usableBytes = (gb) => Math.round(gb * 1e9 * (1 - FAT_SHARE) - HIDDEN_BYTES);

/** Total bytes of all files on the drive (walks every folder; a few seconds on a full iPod). */
export async function usedBytes(dir = rootHandle()) {
  if (!dir) return 0;
  let total = 0;
  for await (const entry of dir.values()) {
    try {
      total += entry.kind === "file" ? (await entry.getFile()).size : await usedBytes(entry);
    } catch { /* unreadable entry (system folder): skip */ }
  }
  return total;
}

/** The capacity in bytes of `dev` (an iPod from devices.js, or null): the size
 *  set for it, else from its model when what is on it fits, else a guess. */
export function capacity(used, dev = null) {
  if (dev?.size_bytes) return { bytes: dev.size_bytes, guessed: false };
  const fits = (gb) => usableBytes(gb) > used * 1.02;
  const gb = dev?.capacity_gb && fits(dev.capacity_gb) ? dev.capacity_gb
    : SIZES_GB.find(fits) || SIZES_GB[SIZES_GB.length - 1];
  return { bytes: usableBytes(gb), guessed: true };
}

/** What was typed as a size, in usable bytes: "512" or "7,5" is GB as sold, a
 *  number of nine digits or more is the exact bytes ("7 936 233 472"). NaN
 *  when it is neither. */
export function parseSize(text) {
  const digits = text.replace(/\D/g, "");
  if (digits.length >= 9) return Number(digits);
  const typed = usableBytes(Number(text.replace(/gb/i, "").trim().replace(",", ".")));
  return typed >= 1e6 ? typed : NaN;
}

/** Ask for the size of an iPod of mine and save it with that iPod. Resolves
 *  with the updated device, or null when cancelled; rejects when what was
 *  typed is no size. An empty answer goes back to the model's size. */
export async function askSize(dev) {
  const typed = await askText({
    title: `Size of ${dev.name}`,
    text: "In GB as sold (8, 160, or 512 for a modded one), or the exact number of bytes your computer shows for the drive. Leave it empty to use the model's size.",
    value: dev.size_bytes ? String(dev.size_bytes) : "",
    placeholder: dev.capacity_gb ? `${dev.capacity_gb}` : "GB",
  });
  if (typed === null) return null;
  const size = typed ? parseSize(typed) : null;
  if (Number.isNaN(size)) throw new Error("That is not a size. Type GB, for example 160.");
  return setSize(dev.guid, size);
}
