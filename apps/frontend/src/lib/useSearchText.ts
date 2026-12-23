'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

/** How long typing pauses before a search is sent. */
export const SEARCH_SETTLE_MS = 250;
/**
 * The pause while an input method composes, so that half a Chinese word is not searched for. It is
 * not held until the end: Korean, and any language on Android, composes until the next word begins.
 */
export const COMPOSING_SETTLE_MS = 1_000;

/**
 * The text of a search box, its setter for `SearchField`, and a call that searches now, as for
 * Enter; over the `words` searched for. What is typed goes to `onWords` once typing pauses, without
 * the spaces around it; an emptied box does at once. Words that change another way, as with Back or
 * a Clear button, fill the box.
 */
export function useSearchText(
  words: string,
  onWords: (words: string) => void,
): [string, (text: string, composing?: boolean) => void, () => void] {
  const [text, setText] = useState(words);
  const [composing, setComposing] = useState(false);
  const latest = useRef(onWords);
  useEffect(() => {
    latest.current = onWords;
  });
  /**
   * The words last sent or received. Those sent from here do not undo a key pressed since when they
   * arrive, and are not sent twice.
   */
  const sent = useRef(words);
  const send = useCallback((next: string) => {
    if (next === sent.current) return;
    sent.current = next;
    latest.current(next);
  }, []);
  useEffect(() => {
    if (words === sent.current) return;
    sent.current = words;
    setText(words);
  }, [words]);
  useEffect(() => {
    const typed = text.trim();
    if (typed === words) return undefined;
    const pause = composing ? COMPOSING_SETTLE_MS : SEARCH_SETTLE_MS;
    const timer = setTimeout(() => send(typed), pause);
    return () => clearTimeout(timer);
  }, [text, composing, words, send]);
  const type = useCallback(
    (next: string, unfinished = false) => {
      setText(next);
      setComposing(unfinished);
      if (!unfinished && next.trim() === '') send('');
    },
    [send],
  );
  // Enter may only accept what the input method offers.
  const searchNow = useCallback(() => {
    if (!composing) send(text.trim());
  }, [composing, text, send]);
  return [text, type, searchNow];
}
