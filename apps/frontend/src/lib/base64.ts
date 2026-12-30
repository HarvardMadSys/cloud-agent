// Bytes travel in JSON as base64, both ways.

/** `String.fromCharCode(...bytes)` throws on a multi-megabyte file: engines cap argument counts. */
export function toBase64(bytes: Uint8Array): string {
  const CHUNK = 0x8000;
  let binary = '';
  for (let at = 0; at < bytes.length; at += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(at, at + CHUNK));
  }
  return btoa(binary);
}

export function fromBase64(encoded: string) {
  return Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
}
