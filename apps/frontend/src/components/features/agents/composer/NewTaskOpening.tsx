'use client';

import { useLayoutEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import { NEW_TASK_PROMPT_ID } from '../firstRun';
import { useOpening } from '../opening';
import { NewTaskFrame, NewTaskHeading, SUGGESTIONS_ROOM } from './NewTaskHeading';
import { NimboSeated } from './nimbo/Nimbo';
import { AvatarTile } from './UserAvatar';
import { TASK_PROMPT, taskBoxClass, TaskControlsOutline, TaskRowOutline } from './taskBox';

/**
 * New task in the server's HTML, before the app can run: its heading, and a box that already takes
 * typing. What is in the box when the composer takes its place goes with it (`useTypedTask`).
 */
export function NewTaskOpening({ userId }: { userId: string | undefined }) {
  const t = useT();
  const opening = useOpening();
  const prompt = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const element = prompt.current;
    if (!element || !opening) return undefined;
    const left = opening.current;
    // Read as the box goes, with its text and focus still in it.
    return () => {
      left.typed = {
        userId,
        text: element.value,
        start: element.selectionStart,
        end: element.selectionEnd,
        focused: document.activeElement === element,
      };
    };
  }, [opening, userId]);
  return (
    <NewTaskFrame>
      <NewTaskHeading avatar={<AvatarTile />} temporary={false} firstVisit={false} still />
      <div className={`${taskBoxClass(true)} mt-8`}>
        <NimboSeated />
        <textarea
          ref={prompt}
          rows={3}
          id={NEW_TASK_PROMPT_ID}
          aria-label={t('composer.heading')}
          placeholder={t('composer.placeholder')}
          className={`${TASK_PROMPT} resize-none`}
        />
        <div className="p-2">
          <TaskControlsOutline />
        </div>
      </div>
      <TaskRowOutline />
      <div aria-hidden="true" className={SUGGESTIONS_ROOM} />
    </NewTaskFrame>
  );
}
