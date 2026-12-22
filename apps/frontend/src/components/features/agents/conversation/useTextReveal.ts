// How much of a reply still being written is on screen. The host sends it in pieces, at most five
// a second (`ReplyPreview`), and a piece drawn at once moves the transcript up by several lines.
// Its words are drawn over the time the next piece takes to come instead, a few at a time.
//
// Only what the page draws waits. The conversation's data, and so what Copy takes, holds all of
// the text. The complete message is drawn at once, and so is every piece with reduced motion, on a
// hidden page, and where a long text arrives together, such as after a reconnect.

import { startTransition, useEffect, useRef, useState } from 'react';

import { motionAllowed } from '@/lib/motion';

/** The gap between two pieces until two have been seen, and the least and most it is taken for. */
const USUAL_GAP_MS = 250;
const LEAST_GAP_MS = 100;
const MOST_GAP_MS = 400;
/** The least time between two steps, every other frame at 60 a second, and the most. */
const STEP_MS = 30;
const MOST_STEP_MS = 120;
/** The time between two frames until it has been seen, and the least it is taken for. */
const USUAL_FRAME_MS = 33;
const LEAST_FRAME_MS = 16;
/** A frame that takes this many times the usual says that the page has too much to do. */
const LATE = 1.5;
/** How far the newest gap moves the estimate. */
const GAP_WEIGHT = 0.3;
/** Longer than this is not a piece of an answer being written. */
const MOST_CHARS = 2000;
/** The longest word that is kept whole. */
const LONGEST_WORD = 24;

function clamp(value: number, least: number, most: number): number {
  return Math.min(most, Math.max(least, value));
}

/** The last place at or before `end` that splits no word. */
function wordEnd(text: string, end: number): number {
  if (end >= text.length) return text.length;
  for (let at = end; at > 0 && end - at < LONGEST_WORD; at -= 1) {
    if (/\s/.test(text[at]) || /\s/.test(text[at - 1])) return at;
    // Chinese and Japanese put no space between words, so any character ends one.
    if (/[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]/.test(text[at - 1])) return at;
  }
  const low = text.charCodeAt(end);
  return low >= 0xdc00 && low <= 0xdfff ? end - 1 : end; // Not inside a surrogate pair.
}

function drawnOverTime(previous: string, text: string): boolean {
  return (
    text.length - previous.length <= MOST_CHARS &&
    text.startsWith(previous) &&
    document.visibilityState !== 'hidden' &&
    motionAllowed(document.documentElement)
  );
}

/** How many of `text`'s characters to draw now, while it is `streaming`; all of it otherwise. */
export function useTextReveal(text: string, streaming: boolean): number {
  // `from` is what was drawn when the newest piece came.
  const [drawn, setDrawn] = useState({ text, from: text.length, shown: text.length });
  let { from, shown } = drawn;
  if (drawn.text !== text) {
    if (!streaming || !drawnOverTime(drawn.text, text)) shown = text.length;
    from = shown;
    setDrawn({ text, from, shown });
  }
  const pace = useRef({
    arrivedAt: Number.NaN,
    gap: USUAL_GAP_MS,
    step: STEP_MS,
    usual: USUAL_FRAME_MS,
  });

  useEffect(() => {
    if (!streaming) return undefined;
    const start = performance.now();
    const seen = start - pace.current.arrivedAt;
    let { gap, step, usual } = pace.current;
    if (seen >= 0) gap += GAP_WEIGHT * (clamp(seen, LEAST_GAP_MS, MOST_GAP_MS) - gap);
    pace.current = { arrivedAt: start, gap, step, usual };
    if (from >= text.length) return undefined;

    let last = from;
    let lastAt = start;
    let frameAt = Number.NaN; // Only the second frame tells how long one takes.
    let frame = requestAnimationFrame(function draw(now) {
      const passed = now - frameAt;
      // A frame after one that drew nothing shows how often the screen is drawn, which is 30 times
      // a second in some low power modes. One long frame raises the measure by half at most.
      if (frameAt > lastAt) usual = clamp(passed, LEAST_FRAME_MS, usual * LATE);
      // Where frames come late, steps are fewer and draw more each, to leave the page its time.
      step = clamp(step * (passed > usual * LATE ? 2 : 0.95), STEP_MS, MOST_STEP_MS);
      frameAt = now;
      const part = clamp((now - start) / gap, 0, 1);
      const next = wordEnd(text, from + Math.floor((text.length - from) * part));
      if (next > last && (part === 1 || now - lastAt >= step)) {
        last = next;
        lastAt = now;
        // Not urgent, like the commit that brought the piece, so neither interrupts the other.
        startTransition(() =>
          setDrawn((current) => (current.text === text ? { ...current, shown: next } : current)),
        );
      }
      if (part < 1) frame = requestAnimationFrame(draw);
    });
    return () => {
      cancelAnimationFrame(frame);
      Object.assign(pace.current, { step, usual });
    };
  }, [from, streaming, text]);

  return streaming ? shown : text.length;
}
