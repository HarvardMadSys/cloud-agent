'use client';

import {
  useLayoutEffect,
  useState,
  type Dispatch,
  type RefObject,
  type SetStateAction,
} from 'react';
import { useOpening } from '../opening';

/**
 * Takes over what the reader typed in the box the server drew (`NewTaskOpening`), before the page
 * is painted again: the text, after a draft kept from an earlier visit, and the caret where it was.
 * Call it after `useAutoGrow` for the same box, so the box has its height before the caret is set.
 */
export function useTypedTask(
  box: RefObject<HTMLTextAreaElement | null>,
  userId: string | undefined,
  task: string,
  setTask: Dispatch<SetStateAction<string>>,
) {
  const opening = useOpening();
  const [caret, setCaret] = useState<{ start: number; end: number } | null>(null);

  useLayoutEffect(() => {
    const typed = opening?.current.typed;
    if (!opening || !typed) return;
    opening.current.typed = null;
    // Another account's words are not this one's to send.
    if (typed.userId !== userId) return;
    const kept = typed.text && task.trim() ? `${task.trimEnd()}\n\n` : task;
    if (typed.text) setTask(kept + typed.text);
    if (typed.focused) {
      setCaret({ start: kept.length + typed.start, end: kept.length + typed.end });
    }
  }, [opening, setTask, task, userId]);

  useLayoutEffect(() => {
    const element = box.current;
    if (!caret || !element) return;
    element.focus();
    element.setSelectionRange(caret.start, caret.end);
  }, [box, caret]);
}
