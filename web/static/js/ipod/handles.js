// Persist the iPod's directory handle in IndexedDB, so the user picks the
// drive once. Handles are structured-cloneable; localStorage cannot hold them.

const DB_NAME = "musicdash";
const STORE = "handles";
const KEY = "ipod";

/** Open the IndexedDB database; the object store is created the first time. */
function open() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

/** Run one request against the store and resolve with its result. */
async function run(mode, fn) {
  const db = await open();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const req = fn(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

/** Remember the iPod's directory handle, in place of any remembered before. */
export const saveHandle =(handle) => run("readwrite", (s) => s.put(handle, KEY));
/** The remembered directory handle; undefined when there is none or IndexedDB fails. */
export const loadHandle =() => run("readonly", (s) => s.get(KEY)).catch(() => undefined);
/** Delete the remembered handle; a failure is ignored. */
export const forgetHandle =() => run("readwrite", (s) => s.delete(KEY)).catch(() => undefined);
