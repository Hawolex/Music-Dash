// Thin fetch wrapper for the JSON API. Aborts the previous request with the
// same `key`, so fast typing never lets an old response overwrite a newer one.

const inflight = new Map();

// Going Back or Forward shows a page at once: the answers of these browse
// requests are kept for a short while and handed out again during a return
// visit (router.js turns that on). Any change sent to the server (POST, PATCH,
// DELETE, or forgetKept() after an upload) forgets them all and moves `changes`
// on, so an answer to a request that started before the change is not kept.
const KEEP = /^(artists|artist|artist\/tracks|album|albums|search|playlists|playlist\/[^/]+|stats|genres)$/;
const KEEP_MS = 120_000;
const KEEP_MAX = 40;
const kept = new Map();    // url -> { at, data }
let changes = 0;
let returning = false;
// A page fetched early (prefetch: the pointer rests on its link) is used when it
// is opened within EARLY_MS, return visit or not. Kept apart (at most EARLY_MAX),
// so prefetching never pushes out what Back needs.
const EARLY_MS = 15_000;
const EARLY_MAX = 10;
const early = new Map();   // url -> { at, data }
const pending = new Map(); // url -> the request a prefetch started

/** Router: serve kept browse answers (true) during a Back/Forward visit, or stop (false). */
export function setReturnVisit(on) {
  returning = on;
}

/** Forget every kept answer (after a change made here: any non-GET request, an upload). */
export function forgetKept() {
  changes++;
  kept.clear();
  early.clear();
  pending.clear();
}

/** GET `path`: a kept answer during a return visit, else a fresh one (kept when `path` is a browse request). */
async function getJson(path, params, key) {
  const url = `/api/${path}${query(params)}`;
  if (!KEEP.test(path)) return request(url, {}, key);
  const hit = kept.get(url);
  const soon = early.get(url);
  if ((returning && hit && Date.now() - hit.at < KEEP_MS) || (soon && Date.now() - soon.at < EARLY_MS)) {
    if (key) inflight.get(key)?.abort();
    return structuredClone((returning && hit ? hit : soon).data);
  }
  if (pending.has(url)) {
    if (key) inflight.get(key)?.abort();
    const got = await pending.get(url).catch(() => null);
    if (got) return structuredClone(got);
  }
  const startedAt = changes;
  const data = await request(url, {}, key);
  if (startedAt === changes) put(kept, KEEP_MAX, url, data);
  return data;
}

/** Store a copy of `data` for `url` in `map` (its oldest entry goes past `max`). */
function put(map, max, url, data) {
  map.delete(url);
  map.set(url, { at: Date.now(), data: structuredClone(data) });
  if (map.size > max) map.delete(map.keys().next().value);
}

/** Load a browse page's answer ahead of time (prefetch.js), unless it is kept and
 *  fresh or already on its way. Failures are ignored, and a lost session does not
 *  bring up the login screen: the page itself asks again when it is opened. */
export function prefetch(path, params) {
  const url = `/api/${path}${query(params)}`;
  const soon = early.get(url);
  if (!KEEP.test(path) || pending.has(url) || (soon && Date.now() - soon.at < EARLY_MS)) return;
  const startedAt = changes;
  const req = request(url, { quiet: true }).then((data) => {
    if (startedAt !== changes) return null;   // a change came first: not worth keeping
    put(early, EARLY_MAX, url, data);
    return data;
  });
  pending.set(url, req);
  req.catch(() => {}).finally(() => { if (pending.get(url) === req) pending.delete(url); });
}

export class ApiError extends Error {
  /** `status` is the HTTP status of the failed response, or 0 when the server did not answer at all. */
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/** Turn an object into a "?a=1&b=2" query string. Undefined, null, "" and
 *  false values are left out; returns "" when nothing is left. */
function query(params = {}) {
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    usp.set(k, v === true ? "true" : String(v));
  }
  const s = usp.toString();
  return s ? `?${s}` : "";
}

// Shown when Music Dash cannot be reached: no answer at all, or a proxy's 502-504.
const NO_ANSWER = "Music Dash did not answer. Check your connection, then try again.";

/** Fetch `url` and return its JSON body. With a `key`, a request still in
 *  flight under the same key is aborted first. A failed request throws an
 *  ApiError carrying the server's `detail` text and the status (0 when the
 *  server did not answer); an aborted one rethrows the AbortError. A 401
 *  outside /api/auth/ also fires "md:unauthorized". */
async function request(url, { quiet = false, ...options } = {}, key) {
  if (options.method && options.method !== "GET") forgetKept();
  if (key) {
    inflight.get(key)?.abort();
    const ctrl = new AbortController();
    inflight.set(key, ctrl);
    options.signal = ctrl.signal;
  }
  let res;
  try {
    res = await fetch(url, options);
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw new ApiError(NO_ANSWER, 0);
  } finally {
    if (key && inflight.get(key)?.signal === options.signal) inflight.delete(key);
  }
  if (!res.ok) {
    // 502-504 come from a proxy in front of Music Dash when it is down or restarting.
    let detail = res.status >= 502 && res.status <= 504 ? NO_ANSWER : `Something went wrong (${res.status}). Try again.`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* not JSON */ }
    // A 401 outside the auth endpoints means the session is gone: auth.js
    // listens and brings the login screen back. Login/me handle their own 401.
    if (res.status === 401 && !quiet && !url.startsWith("/api/auth/")) notifyUnauthorized();
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

/** Tell auth.js the session is no longer valid (fired by any 401 from the API). */
export function notifyUnauthorized() {
  window.dispatchEvent(new CustomEvent("md:unauthorized"));
}

export const api = {
  get: getJson,
  post: (path, body, key) => request(`/api/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }, key),
  patch: (path, body, key) => request(`/api/${path}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }, key),
  put: (path, body, key) => request(`/api/${path}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }, key),
  del: (path, body = {}, key) => request(`/api/${path}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }, key),
};

/** True for the error of a request that a newer one with the same key aborted; callers skip those instead of showing them. */
export const isAbort =(err) => err && err.name === "AbortError";
