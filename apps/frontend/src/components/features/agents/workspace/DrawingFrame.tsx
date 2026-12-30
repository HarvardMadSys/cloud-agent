'use client';

import { useEffect, useMemo, useRef } from 'react';

/** Where the drawing lies in its frame: in the middle, over all of it, or as in a text. */
const LAYOUTS = {
  fit: 'position:absolute;inset:0;margin:auto;max-width:100%;max-height:100%',
  fill: 'position:absolute;width:100%;height:100%',
  flow: 'display:block;max-width:100%;height:auto',
};

/** All that the frame needs: its own style and the drawing. */
const POLICY = "default-src 'none'; img-src data:; style-src 'unsafe-inline'";

const sourceOf = (url: string) => decodeURIComponent(url.slice(url.indexOf(',') + 1));

/** An `<img>` refuses the same ones, but nobody hears that from inside the frame. */
function isDrawing(source: string): boolean {
  const root = new DOMParser().parseFromString(source, 'image/svg+xml').documentElement;
  return root.localName === 'svg' && root.namespaceURI === 'http://www.w3.org/2000/svg';
}

/** An empty drawing of the same size, which costs nothing to lay out. */
export function emptyDrawing(url: string): string {
  const root = /<svg\b[^<>]*>/i.exec(sourceOf(url))?.[0] ?? '';
  const size = root.match(/\s(?:width|height|viewBox)\s*=\s*(?:"[^"]*"|'[^']*')/g) ?? [];
  const source = `<svg xmlns="http://www.w3.org/2000/svg"${size.join('')}/>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(source)}`;
}

/**
 * An SVG, by its `svgDataUrl`, as a picture in a sandboxed frame. Chromium draws such a frame in
 * another process, so the page answers while a costly drawing is drawn. The frame runs no script,
 * and takes neither the pointer nor the focus from the page. The drawing lies on white.
 */
export function DrawingFrame({
  url,
  name,
  layout,
  onError,
  className,
}: {
  url: string;
  name: string;
  layout: keyof typeof LAYOUTS;
  /** Called when `url` holds no drawing. */
  onError?: () => void;
  className: string;
}) {
  const failed = useRef(onError);
  failed.current = onError;
  useEffect(() => {
    if (!isDrawing(sourceOf(url))) failed.current?.();
  }, [url]);
  const page = useMemo(
    () =>
      `<!doctype html><meta http-equiv="Content-Security-Policy" content="${POLICY}">` +
      '<style>body{margin:0;overflow:hidden}' +
      `img{${LAYOUTS[layout]};object-fit:contain;background:white;border-radius:4px}</style>` +
      `<img alt="" src="${url}">`,
    [layout, url],
  );
  return (
    <iframe
      sandbox=""
      role="img"
      title={name}
      tabIndex={-1}
      srcDoc={page}
      // A frame of another colour scheme than its page's gets a ground of its own.
      className={`pointer-events-none [color-scheme:light] ${className}`}
    />
  );
}
