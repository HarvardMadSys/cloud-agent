'use client';

// Old sign-in records are deleted here, those of every account. The control plane counts them up to
// the start of one day; the question names that day and that number, and the deletion is sent the
// same moment, so nothing that grows old in the meantime goes too.

import { useId, useState, type FormEvent } from 'react';
import toast from 'react-hot-toast';

import { fullDay, fullMoment } from '@/components/features/admin/list/listTime';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { Section } from '@/components/ui/Section';
import { countLoginEvents, purgeLoginEvents, type LoginEventsBefore } from '@/lib/api/accountAdmin';
import { typedNumber } from '@/lib/amounts';
import { useAction } from '@/lib/useAction';

import { SIGN_IN_RECORDS_ID } from '../adminLinks';
import { orNone } from '../reads/orNone';
import { number } from '../shared';

const MAX_DAYS = 36_500;
const PHRASE = 'delete records';

/** The start of the reader's day that was `days` days ago. */
function dayBefore(days: number, now: Date = new Date()): string {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - days).toISOString();
}

const daysTyped = (text: string) => {
  const days = typedNumber(text);
  return days !== null && Number.isInteger(days) && days >= 1 && days <= MAX_DAYS ? days : null;
};

const recordsOf = (count: number, kind = '') =>
  `${number(count)} ${kind}${count === 1 ? 'record' : 'records'}`;

/** Why nothing is asked: no record is old enough. */
function noneWords({ before, oldest_at: oldest }: LoginEventsBefore): string {
  if (!oldest) return 'There are no sign-in records.';
  return `No sign-in record is from before ${fullMoment(before)}. The oldest is from ${fullDay(new Date(oldest))}.`;
}

function Question({ before, count, oldest_at: oldest }: LoginEventsBefore) {
  const from = oldest && fullDay(new Date(oldest));
  return (
    <>
      This deletes every sign-in record from before{' '}
      <strong className="font-semibold text-foreground">{fullMoment(before)}</strong>:{' '}
      <strong className="font-semibold text-foreground">{recordsOf(count)}</strong>
      {from && (count === 1 ? `, from ${from}` : `, the oldest from ${from}`)}. This cannot be
      undone.
    </>
  );
}

function DeleteRecordsDialog({
  found,
  onClose,
  onDeleted,
}: {
  found: LoginEventsBefore;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const [typed, setTyped] = useState('');
  const { busy, error, run } = useAction();
  const ready = typed.trim() === PHRASE;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready) return;
    void run(async () => {
      const { deleted } = await purgeLoginEvents({ before: found.before });
      toast.success(
        deleted > 0
          ? `${recordsOf(deleted, 'sign-in ')} deleted`
          : 'These sign-in records were deleted already',
      );
      onDeleted();
    });
  }
  return (
    <DialogFrame
      size="md"
      lang="en"
      title="Delete old sign-in records?"
      description={<Question {...found} />}
      closeLabel="Cancel"
      closeButton={false}
      busy={busy}
      initialFocus="[data-phrase]"
      onClose={onClose}
      onSubmit={submit}
      noValidate
      footer={
        <>
          <Button held={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" look="danger" disabled={!ready} busy={busy}>
            Delete {recordsOf(found.count)}
          </Button>
        </>
      }
    >
      <FormField
        label={
          <>
            Type <span className="select-all font-mono">{PHRASE}</span> to confirm
          </>
        }
      >
        <input
          data-phrase=""
          className="ui-input w-full font-mono"
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          value={typed}
          readOnly={busy}
          onChange={(event) => setTyped(event.target.value)}
        />
      </FormField>
      {error && (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      )}
    </DialogFrame>
  );
}

export function SignInRecords() {
  const id = useId();
  const [text, setText] = useState('90');
  const [refused, setRefused] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [found, setFound] = useState<LoginEventsBefore | null>(null);
  const { busy, error, run, clear } = useAction();
  const problem = refused ? `Enter a whole number from 1 to ${number(MAX_DAYS)}.` : error;

  function type(value: string) {
    setText(value);
    setRefused(false);
    setNote(null);
    clear();
  }
  function ask(event: FormEvent) {
    event.preventDefault();
    const days = daysTyped(text);
    setRefused(days === null);
    setNote(null);
    if (days === null) return;
    void run(async () => {
      const answer = await orNone(countLoginEvents(dayBefore(days)), null);
      if (!answer) {
        setNote('Records can be deleted here once the update of the control plane is finished.');
      } else if (answer.count === 0) setNote(noneWords(answer));
      else setFound(answer);
    });
  }

  return (
    <Section
      frameId={SIGN_IN_RECORDS_ID}
      title="Sign-in records"
      about="Every attempt to sign in is kept, with its outcome, address and browser, until it is deleted here or on the page of the user."
    >
      <form noValidate onSubmit={ask} className="max-w-[736px]">
        <FormField
          layout="setting"
          label="Delete records older than"
          className="!grid-cols-[minmax(0,1fr)_auto] !gap-x-3 !border-t-0 !py-1"
        >
          {(control) => (
            <span className="flex items-center gap-3">
              <input
                {...control}
                aria-describedby={`${id}-unit ${id}-answer`}
                aria-invalid={refused || undefined}
                className="ui-input w-[76px] text-right tabular-nums"
                inputMode="numeric"
                autoComplete="off"
                value={text}
                readOnly={busy}
                onChange={(event) => type(event.target.value)}
              />
              <span id={`${id}-unit`} className="text-sm text-secondary">
                days
              </span>
              <Button
                type="submit"
                size="sm"
                className="[@media(pointer:fine)]:min-h-7"
                busy={busy}
              >
                Delete
              </Button>
            </span>
          )}
        </FormField>
        {/* Its place is kept: at the end of the page it would open below the window. */}
        <div id={`${id}-answer`} className="min-h-10 text-sm leading-5 sm:min-h-5">
          {problem ? (
            <ErrorText role="alert">{problem}</ErrorText>
          ) : (
            <p role="status" className="text-secondary">
              {note}
            </p>
          )}
        </div>
      </form>
      {found && (
        <DeleteRecordsDialog
          found={found}
          onClose={() => setFound(null)}
          onDeleted={() => setFound(null)}
        />
      )}
    </Section>
  );
}
