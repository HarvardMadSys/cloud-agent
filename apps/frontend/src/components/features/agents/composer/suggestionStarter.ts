'use client';

import {
  useCallback,
  useLayoutEffect,
  useState,
  type Dispatch,
  type RefObject,
  type SetStateAction,
} from 'react';

/**
 * `draft` with `starter` on a line of its own at its end, unless it already ends with those words.
 */
export function withStarter(draft: string, starter: string): string {
  const kept = draft.trimEnd();
  if (!kept) return starter;
  if (kept.endsWith(starter.trimEnd())) return draft;
  return `${kept}\n${starter}`;
}

/**
 * Puts a home suggestion's opening words in the task box, with the caret after them and in view.
 * Call it after `useAutoGrow` for the same box, so the box takes its new height before it scrolls.
 */
export function useStarterInsert(
  box: RefObject<HTMLTextAreaElement | null>,
  setDraft: Dispatch<SetStateAction<string>>,
) {
  // Counts presses, so a press that leaves the draft as it was still moves the caret.
  const [inserted, setInserted] = useState(0);

  useLayoutEffect(() => {
    const element = box.current;
    if (!inserted || !element) return;
    const end = element.value.length;
    element.focus();
    element.setSelectionRange(end, end);
    element.scrollTop = element.scrollHeight;
  }, [box, inserted]);

  return useCallback(
    (starter: string) => {
      setDraft((draft) => withStarter(draft, starter));
      setInserted((count) => count + 1);
    },
    [setDraft],
  );
}
