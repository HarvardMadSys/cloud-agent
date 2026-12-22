'use client';

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent } from 'react';

const KEY_STEP_PX = 16;
const KEY_STEP_COARSE_PX = 64;

// Panes in sibling subtrees share the shell's width, and a ResizeObserver only reports a container
// the pane itself is inside, so every pane announces its own resize and the others re-measure.
export const PANE_RESIZE_EVENT = 'agents:pane-resize';

/** Tell every pane to re-measure. */
export function announcePaneResize(): void {
  window.dispatchEvent(new Event(PANE_RESIZE_EVENT));
}

type PaneSide = 'start' | 'end';

export type ResizablePaneOptions = {
  storageKey: string;
  defaultWidth: number;
  minWidth: number;
  maxWidth: number;
  side: PaneSide;
  /** Cap as a share of the window; the fallback when no container is measured. */
  maxViewportFraction?: number;
  /** Width the pane across the seam must keep; needs `containerRef` attached. */
  siblingMinWidth?: number;
};

type PaneResizerProps = {
  role: 'separator';
  'aria-orientation': 'vertical';
  'aria-valuenow': number;
  'aria-valuemin': number;
  'aria-valuemax': number;
  tabIndex: 0;
  onPointerDown: (event: PointerEvent<HTMLElement>) => void;
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => void;
  onDoubleClick: () => void;
};

export type ResizablePane = {
  width: number;
  dragging: boolean;
  /** Attach to the element holding both panes to size against it instead of the window. */
  containerRef: (node: HTMLElement | null) => void;
  resizerProps: PaneResizerProps;
};

const DEFAULT_VIEWPORT_FRACTION = 0.6;

// How wide the pane can be now, which is also the separator's reported maximum.
function upperBound(options: ResizablePaneOptions, containerWidth: number): number {
  const {
    minWidth,
    maxWidth,
    maxViewportFraction = DEFAULT_VIEWPORT_FRACTION,
    siblingMinWidth = 0,
  } = options;
  // A container that reports 0 has not been laid out or is hidden.
  const outerCap =
    containerWidth > 0
      ? containerWidth - siblingMinWidth
      : typeof window === 'undefined'
        ? maxWidth
        : Math.round(window.innerWidth * maxViewportFraction);
  return Math.max(minWidth, Math.min(maxWidth, outerCap));
}

function clampWidth(next: number, options: ResizablePaneOptions, containerWidth: number): number {
  return Math.min(
    Math.max(Math.round(next), options.minWidth),
    upperBound(options, containerWidth),
  );
}

/**
 * Width state for a drag-resizable pane: pointer drag, keyboard nudges, double-click reset, and a
 * width persisted per browser. The picked width is kept apart from the rendered one, so a window
 * that narrows and widens again ends up back at it. Drag tracking runs on `window`, so a drag that
 * outruns the handle still resizes and still ends.
 */
export function useResizablePane(options: ResizablePaneOptions): ResizablePane {
  const { storageKey, defaultWidth, minWidth, maxWidth, side } = options;
  const optionsRef = useRef(options);
  optionsRef.current = options;

  const [width, setWidth] = useState(defaultWidth);
  const [reachableMax, setReachableMax] = useState(maxWidth);
  const [drag, setDrag] = useState<{ startX: number; startWidth: number } | null>(null);
  const widthRef = useRef(width);
  const desiredRef = useRef(defaultWidth);
  const announceRef = useRef(false);
  const containerNodeRef = useRef<HTMLElement | null>(null);
  const observerRef = useRef<ResizeObserver | null>(null);

  const settle = useCallback(() => {
    const upper = upperBound(optionsRef.current, containerNodeRef.current?.clientWidth ?? 0);
    const clamped = Math.min(Math.max(desiredRef.current, optionsRef.current.minWidth), upper);
    widthRef.current = clamped;
    setWidth(clamped);
    setReachableMax(upper);
  }, []);

  const applyGesture = useCallback(
    (next: number) => {
      desiredRef.current = clampWidth(
        next,
        optionsRef.current,
        containerNodeRef.current?.clientWidth ?? 0,
      );
      announceRef.current = true;
      settle();
    },
    [settle],
  );

  const containerRef = useCallback(
    (node: HTMLElement | null) => {
      observerRef.current?.disconnect();
      observerRef.current = null;
      containerNodeRef.current = node;
      if (!node || typeof ResizeObserver === 'undefined') return;
      const observer = new ResizeObserver(settle);
      observer.observe(node);
      observerRef.current = observer;
    },
    [settle],
  );

  // Announce once the new width is in the DOM. Only gestures announce: a pane reacting to another's
  // resize must not answer back.
  useEffect(() => {
    if (!announceRef.current) return;
    announceRef.current = false;
    announcePaneResize();
  }, [width]);

  const persist = useCallback(() => {
    const value = String(desiredRef.current);
    try {
      if (window.localStorage.getItem(storageKey) === value) return;
      window.localStorage.setItem(storageKey, value);
    } catch {
      // Blocked storage only loses the remembered width.
    }
  }, [storageKey]);

  // Restore after mount: the server renders `defaultWidth`, so reading storage in the initial state
  // would be a hydration mismatch. Before paint, so the pane never shows at the default width.
  useLayoutEffect(() => {
    let stored: string | null = null;
    try {
      stored = window.localStorage.getItem(storageKey);
    } catch {
      stored = null;
    }
    const parsed = Number(stored);
    if (stored !== null && Number.isFinite(parsed) && parsed > 0) {
      desiredRef.current = Math.min(Math.max(Math.round(parsed), minWidth), maxWidth);
    }
    settle();
  }, [maxWidth, minWidth, settle, storageKey]);

  useEffect(() => {
    window.addEventListener('resize', settle);
    window.addEventListener(PANE_RESIZE_EVENT, settle);
    return () => {
      window.removeEventListener('resize', settle);
      window.removeEventListener(PANE_RESIZE_EVENT, settle);
    };
  }, [settle]);

  useEffect(() => {
    if (!drag) return;
    function onMove(event: globalThis.PointerEvent) {
      const delta = event.clientX - drag!.startX;
      applyGesture(drag!.startWidth + (side === 'start' ? delta : -delta));
    }
    function onEnd() {
      setDrag(null);
      persist();
    }
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onEnd);
    window.addEventListener('pointercancel', onEnd);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onEnd);
      window.removeEventListener('pointercancel', onEnd);
    };
  }, [applyGesture, drag, persist, side]);

  // Dragging across the transcript would otherwise select text and flicker the cursor.
  useEffect(() => {
    if (!drag) return;
    const { body } = document;
    const previousSelect = body.style.userSelect;
    const previousCursor = body.style.cursor;
    body.style.userSelect = 'none';
    body.style.cursor = 'col-resize';
    return () => {
      body.style.userSelect = previousSelect;
      body.style.cursor = previousCursor;
    };
  }, [drag]);

  const onPointerDown = useCallback((event: PointerEvent<HTMLElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    setDrag({ startX: event.clientX, startWidth: widthRef.current });
  }, []);

  const onKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      const grow = side === 'start' ? 1 : -1;
      const step = event.shiftKey ? KEY_STEP_COARSE_PX : KEY_STEP_PX;
      if (event.key === 'ArrowLeft') applyGesture(widthRef.current - step * grow);
      else if (event.key === 'ArrowRight') applyGesture(widthRef.current + step * grow);
      else if (event.key === 'Home') applyGesture(side === 'start' ? minWidth : maxWidth);
      else if (event.key === 'End') applyGesture(side === 'start' ? maxWidth : minWidth);
      else return;
      event.preventDefault();
      persist();
    },
    [applyGesture, maxWidth, minWidth, persist, side],
  );

  const reset = useCallback(() => {
    applyGesture(defaultWidth);
    persist();
  }, [applyGesture, defaultWidth, persist]);

  return {
    width,
    dragging: drag !== null,
    containerRef,
    resizerProps: {
      role: 'separator',
      'aria-orientation': 'vertical',
      'aria-valuenow': width,
      'aria-valuemin': minWidth,
      'aria-valuemax': reachableMax,
      tabIndex: 0,
      onPointerDown,
      onKeyDown,
      onDoubleClick: reset,
    },
  };
}
