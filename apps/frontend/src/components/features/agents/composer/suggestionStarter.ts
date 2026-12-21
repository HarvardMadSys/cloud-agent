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
 * `draft` with `starter` on a line of its own at its end. A draft that already
 * ends with those words is kept as it is, so a chip pressed twice adds them once.
 */
export function withStarter(draft: string, starter: string): string {
  const kept = draft.trimEnd();
  if (!kept) return starter;
  if (kept.endsWith(starter.trimEnd())) return draft;
  return `${kept}\n${starter}`;
}

/**
 * Puts a home suggestion's opening words in the task box. Once they are drawn,
 * the caret goes after them and the box scrolls to its end, so under a long
 * draft the new line is in view rather than below the box's edge.
 *
 * Call it after `useAutoGrow` for the same box: the box takes its new height
 * first, and then scrolls.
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
