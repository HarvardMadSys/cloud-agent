'use client';

import { useEffect, useRef } from 'react';

import { DialogFrame } from '@/components/ui/DialogFrame';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { hasPrimaryModifier } from '@/lib/keyboardShortcuts';
import { onDemand, useLoadWhen } from '@/lib/onDemand';

import { SaveBar } from './SaveBar';
import { useLeaveGuard } from './useLeaveGuard';
import type { ValueEditor } from './useValueEditor';
import type { ConsequenceCounts } from './ValueReview';
import { countOf } from './words';

const ValueReview = onDemand(
  () => import('./ValueReview').then((module) => module.ValueReview),
  ({ editor }, waiting) => (
    <DialogFrame
      title="Review"
      closeLabel="Close review"
      onClose={editor.closeReview}
      size="xl"
      sheet
      lang="en"
    >
      <PartWaiting {...waiting} />
    </DialogFrame>
  ),
);

/** Ctrl or ⌘ and S, which the browser keeps while there is nothing to review. */
function useReviewKey(active: boolean, review: () => void) {
  const latest = useRef(review);
  latest.current = review;
  useEffect(() => {
    if (!active) return undefined;
    const press = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== 's' || !hasPrimaryModifier(event)) return;
      if (event.altKey || event.shiftKey || event.defaultPrevented) return;
      event.preventDefault();
      if (!event.repeat && !document.querySelector('[aria-modal="true"]')) latest.current();
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [active]);
}

function LeaveQuestion({
  editor,
  onStay,
  onLeave,
}: {
  editor: ValueEditor;
  onStay: () => void;
  onLeave: () => void;
}) {
  const names = editor.unsaved.map(({ field }) => field.label).join(', ');
  return (
    <DialogFrame
      title="Leave without saving?"
      closeLabel="Stay"
      closeButton={false}
      onClose={onStay}
      initialFocus="button[data-stay]"
      size="md"
      lang="en"
      bodyDescribes
      footer={
        <>
          <button type="button" onClick={onLeave} className="ui-button ui-button-secondary">
            Leave
          </button>
          <button
            type="button"
            data-stay=""
            onClick={onStay}
            className="ui-button ui-button-primary"
          >
            Stay
          </button>
        </>
      }
    >
      <p className="text-sm leading-6 text-secondary">
        {countOf(editor.unsaved.length, 'change')} {editor.unsaved.length === 1 ? 'is' : 'are'} not
        saved: {names}.
      </p>
    </DialogFrame>
  );
}

/**
 * What an editor of values has once: the bar of unsaved changes, their review, and the question
 * before they are left behind. It goes at the end of the column that holds the rows.
 */
export function ValueEditing({
  editor,
  counts,
  takesNote = false,
}: {
  editor: ValueEditor;
  /** How the consequences that name a count are counted. */
  counts?: ConsequenceCounts;
  /** Whether the save keeps a note with the change. */
  takesNote?: boolean;
}) {
  const { unsaved, blocked } = editor;
  const count = unsaved.length;
  useLoadWhen(count > 0, ValueReview);
  useReviewKey(count > 0, editor.review);
  const { leave, stay } = useLeaveGuard(count > 0);
  const first = useRef<string>();
  if (count) first.current = unsaved[0].field.key;
  /** The first control that was changed, where its row is in view. */
  const focusRow = () => {
    const row = document.querySelector(`[data-setting="${CSS.escape(first.current ?? '')}"]`);
    row?.querySelector('label')?.control?.focus({ preventScroll: true });
  };
  return (
    <>
      <SaveBar
        count={count}
        places={[...new Set(unsaved.map(({ field }) => field.path[0]))]}
        blockedBy={blocked?.label}
        onDiscard={editor.discard}
        onReview={editor.review}
        onDown={focusRow}
      />
      {editor.reviewing ? (
        <ValueReview editor={editor} counts={counts} takesNote={takesNote} />
      ) : null}
      {leave ? <LeaveQuestion editor={editor} onStay={stay} onLeave={leave} /> : null}
    </>
  );
}
