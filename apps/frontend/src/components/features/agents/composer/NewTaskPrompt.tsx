'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { AttachmentStrip } from '../attachments/AttachmentStrip';
import type { useAttachments } from '../attachments/useAttachments';
import { NEW_TASK_PROMPT_ID } from '../firstRun';
import type { GoalCommandControls } from '../goal/useGoalCommand';
import { ComposerCommandMenu } from './ComposerCommandMenu';
import { isComposerSubmit } from './composerKeys';
import { TASK_PROMPT } from './taskBox';
import { AUTO_GROW_CLASS } from './useAutoGrow';

/**
 * New task's box: the command menu over it, the files attached, and the text. Enter runs the task
 * unless the menu takes it.
 */
export function NewTaskPrompt({
  taskBox,
  task,
  onTaskChange,
  goalCommand,
  attachments,
  submitting,
  locked,
  busy,
  describedBy,
  onRun,
}: {
  taskBox: RefObject<HTMLTextAreaElement>;
  task: string;
  onTaskChange: (task: string) => void;
  goalCommand: GoalCommandControls;
  attachments: ReturnType<typeof useAttachments>;
  submitting: boolean;
  locked: boolean;
  busy: boolean;
  describedBy: string;
  onRun: () => void;
}) {
  const t = useT();
  return (
    <>
      <ComposerCommandMenu
        id={goalCommand.menuId}
        entries={goalCommand.entries}
        activeIndex={goalCommand.activeIndex}
        onHighlight={goalCommand.onHighlight}
        onChoose={goalCommand.onChoose}
      />
      <AttachmentStrip
        entries={attachments.entries}
        onRemove={attachments.remove}
        disabled={submitting}
      />

      <textarea
        ref={taskBox}
        rows={3}
        value={task}
        onPaste={(event) => {
          if (locked || busy) return;
          attachments.onPaste(event);
        }}
        onChange={(event) => onTaskChange(event.target.value)}
        onKeyDown={(event) => {
          // While the menu shows, Enter confirms the highlighted command instead of sending.
          if (goalCommand.onKeyDown(event)) return;
          if (!isComposerSubmit(event)) return;
          event.preventDefault();
          onRun();
        }}
        // The caret never leaves the box, so the highlighted row is named to it. No `aria-
        // expanded`: the textbox role does not support it.
        aria-autocomplete="list"
        aria-controls={goalCommand.open ? goalCommand.menuId : undefined}
        aria-activedescendant={goalCommand.activeId}
        id={NEW_TASK_PROMPT_ID}
        disabled={locked}
        aria-label={t('composer.heading')}
        placeholder={t('composer.placeholder')}
        aria-describedby={describedBy}
        className={`${TASK_PROMPT} ${AUTO_GROW_CLASS}`}
      />
    </>
  );
}
