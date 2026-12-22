'use client';

import { useLayoutEffect, useRef, type RefObject } from 'react';

// A message box that is as tall as what it holds: one line when empty (or
// the `minLines` its page asks for), a line more for each line written, up to
// `MAX_LINES`, and then it scrolls. It is never shorter than its placeholder,
// so a placeholder that wraps on a narrow screen shows whole, and the box does
// not shrink at the first key, nor than its CSS `min-height`. The browser's
// resize grip is off (`resize-none`); the height changes over
// `--ui-duration-fast` (`AUTO_GROW_CLASS`), and at once with reduced motion,
// whose rule in `globals.css` turns every transition off.
//
// The height is measured on a hidden copy of the box rather than by setting
// the box itself to `auto` for a moment. That moment shrank the page under a
// conversation's sticky composer, and its scroll position with it.

/** The most lines the box shows before it scrolls. */
export const MAX_LINES = 8;

/** The classes a growing box needs: no grip, and its height eased. */
export const AUTO_GROW_CLASS = 'resize-none transition-[height] duration-fast';

/** What decides how a box wraps its text, copied to the measuring copy. */
const COPIED = [
  'boxSizing',
  'fontFamily',
  'fontSize',
  'fontStyle',
  'fontWeight',
  'letterSpacing',
  'lineHeight',
  'paddingBottom',
  'paddingLeft',
  'paddingRight',
  'paddingTop',
  'tabSize',
  'textIndent',
  'textTransform',
  'whiteSpace',
  'wordBreak',
  'wordSpacing',
  'overflowWrap',
] as const;

let copy: HTMLTextAreaElement | null = null;

/** The height `text` takes in `box`'s width, its padding included. */
function contentHeight(box: HTMLTextAreaElement, style: CSSStyleDeclaration, text: string) {
  if (!copy) {
    copy = document.createElement('textarea');
    copy.setAttribute('aria-hidden', 'true');
    copy.tabIndex = -1;
    copy.rows = 1;
    Object.assign(copy.style, {
      position: 'absolute',
      top: '0',
      left: '-9999px',
      height: '0',
      visibility: 'hidden',
      overflow: 'hidden',
      border: '0',
      pointerEvents: 'none',
    });
  }
  if (!copy.isConnected) document.body.appendChild(copy);
  for (const name of COPIED) copy.style[name] = style[name];
  // The text area inside the borders: what the box's own text wraps in.
  const borders = parseFloat(style.borderLeftWidth) + parseFloat(style.borderRightWidth);
  copy.style.width = `${box.getBoundingClientRect().width - (borders || 0)}px`;
  copy.value = text;
  return copy.scrollHeight;
}

/** Size `box` to its text, and at least to its placeholder and `minLines`. */
export function fitToText(box: HTMLTextAreaElement, minLines = 1) {
  const style = getComputedStyle(box);
  const line = parseFloat(style.lineHeight);
  // No layout to measure, as in a DOM without one: leave the box alone.
  if (!Number.isFinite(line) || box.getBoundingClientRect().width === 0) return;
  const padding = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
  const borders = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth) || 0;
  const cap = parseFloat(style.maxHeight);
  const most = Math.min(
    line * MAX_LINES + padding + borders,
    Number.isFinite(cap) ? cap : Infinity,
  );
  const least = Math.max(line * minLines + padding + borders, parseFloat(style.minHeight) || 0);
  const empty = box.placeholder ? contentHeight(box, style, box.placeholder) : 0;
  const wanted = Math.max(contentHeight(box, style, box.value), empty) + borders;
  // What it is with nothing written, for a page that holds still while it
  // grows (`NewTaskFrame`).
  const rest = `${Math.round(Math.min(Math.max(empty + borders, least), most))}`;
  if (box.dataset.restHeight !== rest) box.dataset.restHeight = rest;
  const height = `${Math.round(Math.min(Math.max(wanted, least), most))}px`;
  const overflow = wanted > most ? 'auto' : 'hidden';
  if (box.style.height !== height) box.style.height = height;
  if (box.style.overflowY !== overflow) box.style.overflowY = overflow;
}

/**
 * Follow what changes how the box's text wraps after it is drawn: a new width
 * or padding, as when the window is resized or a resting composer opens; a web
 * font that loads late; and a new placeholder, as when the language changes.
 */
function watch(box: HTMLTextAreaElement, minLines: number): () => void {
  let watching = true;
  const fit = () => {
    if (watching) fitToText(box, minLines);
  };
  // While the box is still growing to a new line, the browser scrolls that
  // line into view inside it, and the first line jumps up. Nothing in a box
  // that is not full needs scrolling, so it stays at the top.
  const onScroll = () => {
    if (box.style.overflowY === 'hidden' && box.scrollTop) box.scrollTop = 0;
  };
  box.addEventListener('scroll', onScroll);
  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(fit);
  observer?.observe(box);
  const placeholder = typeof MutationObserver === 'undefined' ? null : new MutationObserver(fit);
  placeholder?.observe(box, { attributes: true, attributeFilter: ['placeholder'] });
  if ('fonts' in document) void document.fonts.ready.then(fit);
  return () => {
    watching = false;
    box.removeEventListener('scroll', onScroll);
    observer?.disconnect();
    placeholder?.disconnect();
  };
}

/**
 * Keep `box` as tall as its text, `value`, on each change and while it is on
 * the page, and at least `minLines` tall. A composer can draw its box later,
 * as when a task is unarchived, so the box is looked for again after each
 * render.
 */
export function useAutoGrow(
  box: RefObject<HTMLTextAreaElement | null>,
  value: string,
  minLines = 1,
) {
  const watched = useRef<{ box: HTMLTextAreaElement; lines: number; stop: () => void } | null>(
    null,
  );

  useLayoutEffect(() => {
    const element = box.current;
    if (watched.current?.box === element && watched.current.lines === minLines) return;
    watched.current?.stop();
    watched.current = element
      ? { box: element, lines: minLines, stop: watch(element, minLines) }
      : null;
  });

  useLayoutEffect(
    () => () => {
      watched.current?.stop();
      watched.current = null;
    },
    [],
  );

  useLayoutEffect(() => {
    if (box.current) fitToText(box.current, minLines);
  }, [box, value, minLines]);
}
