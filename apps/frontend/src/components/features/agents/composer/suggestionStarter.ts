'use client';

import {
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type Dispatch,
  type RefObject,
  type SetStateAction,
} from 'react';
import { onTouchScreen } from '@/lib/touchScreen';

/** A whole task, ready to run. */
export interface Starter {
  text: string;
  /** The tasks it takes the place of, where the draft is one of them. */
  instead: readonly string[];
}

/**
 * `draft` with `starter` on a line of its own at its end, unless it already ends with those words.
 */
export function withStarter(draft: string, starter: string | Starter): string {
  const { text, instead } = typeof starter === 'string' ? { text: starter, instead: [] } : starter;
  const kept = draft.trimEnd();
  if (!kept) return text;
  if (kept.endsWith(text.trimEnd())) return draft;
  if (instead.includes(kept.trimStart())) return text;
  return `${kept}\n${text}`;
}

/**
 * Puts a home suggestion's opening words in the task box, with the caret after them and in view, or
 * a whole task, which a touch screen shows without its keyboard over Run.
 * Call it after `useAutoGrow` for the same box, so the box takes its new height before it scrolls.
 */
export function useStarterInsert(
  box: RefObject<HTMLTextAreaElement | null>,
  setDraft: Dispatch<SetStateAction<string>>,
) {
  // Counts presses, so a press that leaves the draft as it was still moves the caret.
  const [inserted, setInserted] = useState(0);
  const whole = useRef(false);

  useLayoutEffect(() => {
    const element = box.current;
    if (!inserted || !element) return;
    if (whole.current && onTouchScreen()) {
      element.closest('.ui-composer')?.scrollIntoView({ block: 'nearest' });
      return;
    }
    const end = element.value.length;
    element.focus();
    element.setSelectionRange(end, end);
    element.scrollTop = element.scrollHeight;
  }, [box, inserted]);

  return useCallback(
    (starter: string | Starter) => {
      whole.current = typeof starter !== 'string';
      setDraft((draft) => withStarter(draft, starter));
      setInserted((count) => count + 1);
    },
    [setDraft],
  );
}
