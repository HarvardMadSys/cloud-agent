// Pictures an agent wrote, as `data:` addresses for an `<img>`, an SVG's in a frame of its own
// (`DrawingFrame.tsx`). An `<img>` runs no script and loads nothing an SVG names. A `blob:` address
// would do the same there, but it belongs to this app's origin, where opening the picture in a tab
// of its own would run an SVG's scripts.

import { drawsTooMuch } from './svgReferences';

const BASE64 = /^[A-Za-z0-9+/]+={0,2}$/;

/** Null where `base64` is no such thing. */
export function imageDataUrl(type: string, base64: string): string | null {
  const packed = base64.replace(/\s+/g, '');
  return BASE64.test(packed) ? `data:${type};base64,${packed}` : null;
}

/** Null where drawing `source` would hold the page. */
export function svgDataUrl(source: string): string | null {
  if (drawsTooMuch(source)) return null;
  // Half of a character pair, which JSON can hold, cannot be encoded.
  const text = source.replace(/\p{Surrogate}/gu, '\ufffd');
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`;
}

/**
 * Whether the drawing gives a width of its own; one that does not takes the room there is.
 * The tag's pattern stops at the next `<`, so that a file of nothing but `<svg` is read once.
 */
export function svgHasWidth(source: string): boolean {
  const root = /<svg\b[^<>]*>/i.exec(source)?.[0] ?? '';
  return /\swidth\s*=\s*["']\s*[\d.]+\s*(?:[a-z]+\s*)?["']/i.test(root);
}
