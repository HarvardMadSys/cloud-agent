'use client';

import type { PDFDocumentProxy, PDFPageProxy } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SCROLL_AREA_BOTH, SCROLL_FOCUS } from '@/components/ui/ScrollArea';

const ZOOMS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4];
/** Around a page, on each side. */
const MARGIN = 12;
/** The widest a page is at 100%, however wide the pane. */
const FULL_WIDTH = 900;
/** Phones refuse a larger canvas. */
const MAX_CANVAS_PIXELS = 16_000_000;
/** Pages given a place at once. A file can claim millions, so the rest come as the reader nears. */
const PAGE_STEP = 100;

interface PageSize {
  width: number;
  height: number;
}

interface Opened {
  /** Another for each document opened. */
  id: number;
  pdf: PDFDocumentProxy;
  first: PageSize;
  close: () => void;
}

/**
 * The document while it is open, null while the first one opens, or that it could not be. The last
 * one stays until the next is there, so a file that is read again does not lose the reader's place.
 */
function usePdf(read: () => Promise<Uint8Array>): Opened | 'failed' | null {
  const [state, setState] = useState<Opened | 'failed' | null>(null);
  const opened = useRef(0);
  useEffect(() => {
    let left = false;
    let close = () => {};
    const open = async () => {
      const [{ openPdf }, data] = await Promise.all([import('./pdfLibrary'), read()]);
      if (left) return;
      const task = openPdf(data);
      close = () => void task.destroy().catch(() => {});
      const pdf = await task.promise;
      const { width, height } = (await pdf.getPage(1)).getViewport({ scale: 1 });
      if (left) return;
      opened.current += 1;
      setState({ id: opened.current, pdf, first: { width, height }, close });
      // The effect below closes it from here on.
      close = () => {};
    };
    open().catch(() => {
      close();
      if (!left) setState('failed');
    });
    return () => {
      left = true;
      close();
    };
  }, [read]);
  useEffect(() => (state && state !== 'failed' ? state.close : undefined), [state]);
  return state;
}

/** Whether the element is within a screen of what `root` shows. */
function useNear(element: RefObject<HTMLElement>, root: RefObject<HTMLElement>): boolean {
  const [near, setNear] = useState(false);
  useEffect(() => {
    if (!element.current || typeof IntersectionObserver === 'undefined') {
      setNear(true);
      return undefined;
    }
    const observer = new IntersectionObserver(
      (entries) => setNear(entries[entries.length - 1].isIntersecting),
      { root: root.current, rootMargin: '100% 0px' },
    );
    observer.observe(element.current);
    return () => observer.disconnect();
  }, [element, root]);
  return near;
}

/** One page, drawn while it is near the view and forgotten again: a canvas holds megabytes. */
function Page({
  pdf,
  number,
  first,
  width,
  scroller,
}: {
  pdf: PDFDocumentProxy;
  number: number;
  first: PageSize;
  width: number;
  scroller: RefObject<HTMLElement>;
}) {
  const t = useT();
  const place = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const near = useNear(place, scroller);
  const [page, setPage] = useState<PDFPageProxy | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!near || page) return undefined;
    let left = false;
    pdf.getPage(number).then(
      (loaded) => !left && setPage(loaded),
      () => !left && setFailed(true),
    );
    return () => {
      left = true;
    };
  }, [near, number, page, pdf]);

  // Pages may differ in size; one not read yet is taken to be like the first.
  const size = page ? page.getViewport({ scale: 1 }) : first;
  const height = (width * size.height) / size.width;

  useEffect(() => {
    const target = canvas.current;
    if (!near || !page || !target) return undefined;
    const sharp = Math.min(
      window.devicePixelRatio || 1,
      Math.sqrt(MAX_CANVAS_PIXELS / (width * height)),
    );
    const viewport = page.getViewport({ scale: (width / size.width) * sharp });
    target.width = Math.max(1, Math.floor(viewport.width));
    target.height = Math.max(1, Math.floor(viewport.height));
    let left = false;
    const drawing = page.render({ canvas: target, viewport });
    drawing.promise.catch(() => !left && setFailed(true));
    return () => {
      left = true;
      drawing.cancel();
      target.width = 0;
      page.cleanup();
    };
  }, [near, page, width, height, size.width]);

  return (
    <div
      ref={place}
      data-pdf-page={number}
      style={{ width, height }}
      className="mx-auto bg-white shadow-sm ring-1 ring-border dark:bg-white"
    >
      {failed ? (
        <p className="h-full bg-surface p-4 text-center text-[12px] text-secondary">
          {t('filePdf.pageFailed', { number })}
        </p>
      ) : near ? (
        <canvas
          // A canvas is drawn on once: a new size gets a new one.
          key={width}
          ref={canvas}
          role="img"
          aria-label={t('filePdf.page', { number })}
          className="block h-full w-full"
        />
      ) : null}
    </div>
  );
}

/** The pane's inner width when it was last seen, or 0 before that. */
function useWidth(element: RefObject<HTMLElement>): number {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const node = element.current;
    if (!node) return undefined;
    // A hidden pane has no width; its pages keep theirs, and the reader's place.
    const measure = () => node.clientWidth && setWidth(node.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [element]);
  return width;
}

function Pages({ name, opened: { id, pdf, first } }: { name: string; opened: Opened }) {
  const t = useT();
  const scroller = useRef<HTMLDivElement>(null);
  const available = useWidth(scroller);
  const [zoom, setZoom] = useState(1);
  const [current, setCurrent] = useState(1);
  const [placed, setPlaced] = useState(PAGE_STEP);
  const width = Math.floor(Math.min(Math.max(available - 2 * MARGIN, 120), FULL_WIDTH) * zoom);

  // The part being read stays in view as the pages change size.
  const drawnWidth = useRef(width);
  useLayoutEffect(() => {
    const node = scroller.current;
    if (node && drawnWidth.current !== width) {
      const by = width / drawnWidth.current;
      node.scrollTo({ top: node.scrollTop * by, left: node.scrollLeft * by });
    }
    drawnWidth.current = width;
  }, [width]);

  function follow() {
    const node = scroller.current;
    if (!node) return;
    const line = node.getBoundingClientRect().top + node.clientHeight / 2;
    const pages = [...node.querySelectorAll<HTMLElement>('[data-pdf-page]')];
    // The pages are in order, so the search is by halves: a book has hundreds.
    let [low, high] = [0, pages.length - 1];
    while (low < high) {
      const middle = (low + high) >> 1;
      if (pages[middle].getBoundingClientRect().bottom < line) low = middle + 1;
      else high = middle;
    }
    setCurrent(low + 1);
    if (low + PAGE_STEP / 4 > placed) setPlaced(placed + PAGE_STEP);
  }

  const at = ZOOMS.indexOf(zoom);
  const step = (by: 1 | -1, label: string, sign: string) => (
    <Button
      look="ghost"
      size="compact"
      aria-label={label}
      disabled={!ZOOMS[at + by]}
      onClick={() => setZoom(ZOOMS[at + by])}
      className="min-w-8"
    >
      {sign}
    </Button>
  );
  return (
    <>
      <div className="flex shrink-0 items-center gap-1 border-b border-border px-4 py-1 text-[12px] text-secondary">
        <span className="tabular-nums">
          {t('filePdf.position', { number: Math.min(current, pdf.numPages), count: pdf.numPages })}
        </span>
        <span role="group" aria-label={t('filePdf.zoom')} className="ml-auto flex items-center">
          {step(-1, t('filePdf.zoomOut'), '−')}
          <span aria-live="polite" className="min-w-12 text-center tabular-nums">
            {Math.round(zoom * 100)}%
          </span>
          {step(1, t('filePdf.zoomIn'), '+')}
        </span>
      </div>
      <div
        ref={scroller}
        // The gutter keeps the width when a scrollbar comes or goes: the pages would change size
        // with it, and could bring it back and send it away without end.
        role="region"
        aria-label={t('filePdf.pages', { name })}
        tabIndex={0}
        onScroll={follow}
        className={`min-h-0 flex-1 bg-surface-muted [scrollbar-gutter:stable] ${SCROLL_AREA_BOTH} ${SCROLL_FOCUS}`}
      >
        {available ? (
          <div className="w-fit min-w-full space-y-3" style={{ padding: MARGIN }}>
            {Array.from({ length: Math.min(pdf.numPages, placed) }, (_, index) => (
              <Page
                key={`${id}:${index}`}
                pdf={pdf}
                number={index + 1}
                first={first}
                width={width}
                scroller={scroller}
              />
            ))}
          </div>
        ) : null}
      </div>
    </>
  );
}

/** A PDF's pages, one under another. `read` gives its bytes; a new `read` is another version. */
export function WorkspacePdf({ name, read }: { name: string; read: () => Promise<Uint8Array> }) {
  const t = useT();
  const opened = usePdf(read);
  if (opened === 'failed')
    return <p className="px-6 py-16 text-center text-sm text-secondary">{t('filePdf.failed')}</p>;
  if (!opened)
    return <LoadingLine className="p-4 text-sm">{t('workspaceFiles.loadingFile')}</LoadingLine>;
  return <Pages name={name} opened={opened} />;
}
