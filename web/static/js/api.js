// Thin fetch wrapper for the JSON API. Aborts the previous request with the
// same `key`, so fast typing never lets an old response overwrite a newer one.

const inflight = new Map();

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

/** Fetch `url` and return its JSON body. With a `key`, a request still in
 *  flight under the same key is aborted first. A failed request throws an
 *  ApiError carrying the server's `detail` text and the status (0 when the
 *  server did not answer); an aborted one rethrows the AbortError. A 401
 *  outside /api/auth/ also fires "md:unauthorized". */
async function request(url, options = {}, key) {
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
    throw new ApiError("The server did not answer. Check that the web container is running.", 0);
  } finally {
    if (key && inflight.get(key)?.signal === options.signal) inflight.delete(key);
  }
  if (!res.ok) {
    let detail = `Request failed (${res.status}).`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* not JSON */ }
    // A 401 outside the auth endpoints means the session is gone: auth.js
    // listens and brings the login screen back. Login/me handle their own 401.
    if (res.status === 401 && !url.startsWith("/api/auth/")) notifyUnauthorized();
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

/** Tell auth.js the session is no longer valid (fired by any 401 from the API). */
export function notifyUnauthorized() {
  window.dispatchEvent(new CustomEvent("md:unauthorized"));
}

export const api = {
  get: (path, params, key) => request(`/api/${path}${query(params)}`, {}, key),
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
  del: (path, body = {}, key) => request(`/api/${path}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }, key),
};

/** True for the error of a request that a newer one with the same key aborted; callers skip those instead of showing them. */
export const isAbort =(err) => err && err.name === "AbortError";
