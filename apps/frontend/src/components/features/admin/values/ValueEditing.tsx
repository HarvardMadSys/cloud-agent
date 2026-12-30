'use client';

import { useEffect, useRef } from 'react';

import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { hasPrimaryModifier } from '@/lib/keyboardShortcuts';
import { onDemand, useLoadWhen, type Waiting } from '@/lib/onDemand';

import { focusSetting } from './focusSetting';
import { SaveBar } from './SaveBar';
import type { Change } from './types';
import { useLeaveGuard } from './useLeaveGuard';
import type { ValueEditor } from './useValueEditor';
import type { ConsequenceCounts } from './ValueReview';
import { useValueWords, type ValueWords } from './valueWords';

function ReviewWaiting({ onClose, waiting }: { onClose: () => void; waiting: Waiting }) {
  const { lang, review, closeReview } = useValueWords();
  return (
    <DialogFrame
      title={review}
      closeLabel={closeReview}
      onClose={onClose}
      size="xl"
      sheet
      lang={lang}
      // The room of the review's buttons, which come with it.
      footer={<span aria-hidden="true" className="ui-button invisible" />}
    >
      <PartWaiting {...waiting} />
    </DialogFrame>
  );
}

const ValueReview = onDemand(
  () =>
    // With what says that it is saved, so that no save waits for that or goes without Undo.
    Promise.all([import('./ValueReview'), import('./savedMessage')]).then(
      ([module]) => module.ValueReview,
    ),
  ({ editor }, waiting) => <ReviewWaiting onClose={editor.closeReview} waiting={waiting} />,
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
  const some = [...editor.unsaved, ...editor.leftOut];
  const words = useValueWords();
  const names = words.list(some.map(({ field }) => field.label));
  return (
    <DialogFrame
      title={words.leaveTitle}
      closeLabel={words.stay}
      closeButton={false}
      onClose={onStay}
      initialFocus="button[data-stay]"
      size="md"
      lang={words.lang}
      bodyDescribes
      footer={
        <>
          <Button onClick={onLeave}>{words.leave}</Button>
          <Button look="primary" data-stay="" onClick={onStay}>
            {words.stay}
          </Button>
        </>
      }
    >
      <p className="text-sm leading-6 text-secondary">{words.leaveText(some.length, names)}</p>
    </DialogFrame>
  );
}

/** What the bar says of the changes that no save holds. */
function leftOutInBar({ leftOut, discard }: ValueEditor, list: ValueWords['list']) {
  if (!leftOut.length) return undefined;
  return {
    names: list(leftOut.map(({ field }) => field.label)),
    why: [...new Set(leftOut.map(({ why }) => why))].join(' '),
    onDiscard: () => discard(leftOut),
  };
}

/**
 * What an editor of values has once: the bar of unsaved changes, their review, and the question
 * before they are left behind. It goes at the end of the column that holds the rows.
 */
export function ValueEditing({
  editor,
  counts,
  takesNote = false,
  remark,
  inside,
  onNoneShown,
}: {
  editor: ValueEditor;
  /** How the consequences that name a count are counted. */
  counts?: ConsequenceCounts;
  /** Whether the save keeps a note with the change. */
  takesNote?: boolean;
  /** What the review says of these changes together. */
  remark?: (changes: Change[]) => string | null;
  /** Which other addresses this editor is on, so that a move to one leaves nothing behind. */
  inside?: (pathname: string) => boolean;
  /** Takes the focus from the bar where none of the settings that were changed is shown. */
  onNoneShown?: () => void;
}) {
  const { unsaved, leftOut, blockedWhy } = editor;
  const { list } = useValueWords();
  const count = unsaved.length;
  useLoadWhen(count > 0, ValueReview);
  useReviewKey(count > 0, editor.review);
  const { leave, stay } = useLeaveGuard(count + leftOut.length > 0, inside);
  const changed = useRef<string[]>([]);
  if (count) changed.current = unsaved.map(({ id }) => id);
  /** To the first setting that was changed and is shown. */
  const focusRow = () => {
    if (!changed.current.some(focusSetting)) onNoneShown?.();
  };
  return (
    <>
      <SaveBar
        count={count}
        places={[...new Set(unsaved.map(({ field }) => field.path[0]))]}
        blocked={blockedWhy}
        leftOut={leftOutInBar(editor, list)}
        onDiscard={() => editor.discard()}
        onReview={editor.review}
        onDown={focusRow}
      />
      {editor.reviewing ? (
        <ValueReview
          editor={editor}
          counts={counts}
          takesNote={takesNote}
          remark={remark?.(unsaved.map(({ change }) => change))}
        />
      ) : null}
      {leave ? <LeaveQuestion editor={editor} onStay={stay} onLeave={leave} /> : null}
    </>
  );
}
