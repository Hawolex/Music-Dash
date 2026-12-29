// File helpers on top of the File System Access API for nested iPod paths.
// Paths are arrays of names relative to a directory handle. The iPod is a FAT
// volume, so names are matched case-insensitively when the exact name misses.

const isMissing = (err) => err && (err.name === "NotFoundError" || err.name === "TypeMismatchError");

/** Find a child entry by name (exact first, then case-insensitive). Null if absent. */
export async function child(dir, name, kind, { create = false } = {}) {
  const get = kind === "directory"
    ? (n, o) => dir.getDirectoryHandle(n, o)
    : (n, o) => dir.getFileHandle(n, o);
  try {
    return await get(name);
  } catch (err) {
    if (!isMissing(err)) throw err;
  }
  const lower = name.toLowerCase();
  for await (const [entryName, entry] of dir.entries()) {
    if (entry.kind === kind && entryName.toLowerCase() === lower) return entry;
  }
  return create ? get(name, { create: true }) : null;
}

/** Walk to a directory. Returns null if a part is missing and create is false. */
export async function dirAt(base, parts, { create = false } = {}) {
  let dir = base;
  for (const part of parts) {
    dir = await child(dir, part, "directory", { create });
    if (!dir) return null;
  }
  return dir;
}

/** Split a path into its parent directory handle and the file name. */
async function parentOf(base, parts, create) {
  const dir = await dirAt(base, parts.slice(0, -1), { create });
  return { dir, name: parts[parts.length - 1] };
}

/** File contents as an ArrayBuffer, or null when the file does not exist. */
export async function readFile(base, parts) {
  const { dir, name } = await parentOf(base, parts, false);
  if (!dir) return null;
  const fh = await child(dir, name, "file");
  if (!fh) return null;
  return (await fh.getFile()).arrayBuffer();
}

/** { size, lastModified } of a file (ms since the epoch), or null when it is not there. */
export async function statFile(base, parts) {
  const { dir, name } = await parentOf(base, parts, false);
  if (!dir) return null;
  const fh = await child(dir, name, "file");
  if (!fh) return null;
  const f = await fh.getFile();
  return { size: f.size, lastModified: f.lastModified };
}

/** Replace a file's contents (creating it and its folders when needed). */
export async function writeFile(base, parts, data) {
  const { dir, name } = await parentOf(base, parts, true);
  const fh = await child(dir, name, "file", { create: true });
  const out = await fh.createWritable({ keepExistingData: false });
  try {
    await out.write(data);
    await out.close();
  } catch (err) {
    await out.abort().catch(() => {});
    throw err;
  }
}

/** Delete a file. Returns false when it was not there. */
export async function removeFile(base, parts) {
  const { dir, name } = await parentOf(base, parts, false);
  if (!dir) return false;
  const fh = await child(dir, name, "file");
  if (!fh) return false;
  await dir.removeEntry(fh.name);
  return true;
}

/** True when a file exists (case-insensitive). */
export async function fileExists(base, parts) {
  const { dir, name } = await parentOf(base, parts, false);
  return !!(dir && await child(dir, name, "file"));
}
