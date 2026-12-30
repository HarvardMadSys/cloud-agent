'use client';

import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';

import { useValueWords } from './valueWords';

/** Asks before what is not saved is left behind. `useLeaveGuard` says when. */
export function LeaveQuestion({
  names,
  onStay,
  onLeave,
}: {
  /** What has a change that is not saved. */
  names: string[];
  onStay: () => void;
  onLeave: () => void;
}) {
  const words = useValueWords();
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
      <p className="text-sm leading-6 text-secondary">
        {words.leaveText(names.length, words.list(names))}
      </p>
    </DialogFrame>
  );
}
