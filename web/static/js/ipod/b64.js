// Base64 for large binary blobs (an iTunesDB is several megabytes).
// String.fromCharCode(...bytes) overflows the call stack on big arrays, so the
// conversion runs in fixed-size chunks.

const CHUNK = 0x8000;

/** ArrayBuffer or typed array -> base64 string. */
export function toBase64(data) {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  let binary = "";
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
  }
  return btoa(binary);
}

/** base64 string -> Uint8Array. */
export function fromBase64(text) {
  const binary = atob(text);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}
