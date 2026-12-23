'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

/** How long typing pauses before a search is sent. */
export const SEARCH_SETTLE_MS = 250;

/**
 * The text of a search box and its setter, over the `words` searched for. What is typed goes to
 * `onWords` once typing pauses, without the spaces around it; an emptied box does at once. Words
 * that change another way, as with Back or a Clear button, fill the box.
 */
export function useSearchText(
  words: string,
  onWords: (words: string) => void,
): [string, (text: string) => void] {
  const [text, setText] = useState(words);
  const latest = useRef(onWords);
  useEffect(() => {
    latest.current = onWords;
  });
  /** The last words sent from here: their arrival must not undo a key pressed since. */
  const sent = useRef(words);
  const send = useCallback((next: string) => {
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
    const timer = setTimeout(() => send(typed), SEARCH_SETTLE_MS);
    return () => clearTimeout(timer);
  }, [text, words, send]);
  const type = useCallback(
    (next: string) => {
      setText(next);
      if (next.trim() === '') send('');
    },
    [send],
  );
  return [text, type];
}
