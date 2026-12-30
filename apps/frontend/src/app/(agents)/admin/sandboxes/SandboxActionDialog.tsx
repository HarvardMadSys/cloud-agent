'use client';

import { useId, useState, type FormEvent, type RefObject } from 'react';
import toast from 'react-hot-toast';

import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { useLiveClock } from '@/lib/liveClock';

import { useAccountNames } from '../accountNames';
import { countOf } from '../shared';
import { TaskTitle } from '../taskTitle';
import {
  ACTION_VERBS,
  DESTRUCTIVE,
  DISCARD_PROMPT,
  DISCARD_WARNING,
  discardPhrase,
  sandboxActionButton,
  sandboxQuestion,
} from './actionLabels';
import type { SandboxAction } from './sandboxActions';
import {
  blockedReason,
  reviewText,
  wasAccepted,
  type ReviewedSandbox,
  type SandboxResult,
  type SandboxTarget,
} from './sandboxReview';
import { useSandboxReview } from './useSandboxReview';

/** What an administrator chose to do, and with which sandboxes. Pass the same one until it ends. */
export interface SandboxAsk {
  kind: SandboxAction;
  targets: SandboxTarget[];
  /** `delete` goes on with a deletion whose retries have stopped, and is called that. */
  resume?: boolean;
}

/** A sandbox in the question or its results: its title and its ID. */
function SandboxName({ title, id }: SandboxTarget) {
  return (
    <span className="[overflow-wrap:anywhere]">
      <span className="font-medium text-foreground">
        <TaskTitle title={title} />
      </span>{' '}
      <code className="text-xs text-muted">{id}</code>
    </span>
  );
}

const STATUS_WORDS: Record<SandboxResult['status'], string> = {
  queued: 'Waiting',
  requested: 'Accepted',
  completed: 'Done',
  failed: 'Failed',
  skipped: 'Left alone',
};

/** Each of several sandboxes, with whether it can be changed, or what came of it. */
function SandboxLines({
  label,
  items,
}: {
  label: string;
  items: (SandboxTarget & { text: string; bad?: boolean })[];
}) {
  return (
    <ul aria-label={label} className="divide-y divide-border/60 border-y border-border/60">
      {items.map((item) => (
        <li key={item.id} className="py-2 text-[13px] leading-5">
          <SandboxName {...item} />
          <span className={`block ${item.bad ? 'text-status-error' : 'text-secondary'}`}>
            {item.text}
          </span>
        </li>
      ))}
    </ul>
  );
}

function resultsLine(results: SandboxResult[]): string {
  const accepted = results.filter(wasAccepted).length;
  return `${accepted} of ${countOf(results.length, 'sandbox', 'sandboxes')} accepted.`;
}

/** Owners of the sandboxes, by the names that admin pages show for them. */
function useOwners(items: ReviewedSandbox[]): string[] {
  const ids = [...new Set(items.flatMap(({ detail }) => detail?.sandbox.user_id ?? []))];
  const nameOf = useAccountNames(ids);
  return ids.map((id) => nameOf(id) ?? id);
}

/** The words over the buttons, while the question stands. */
function Question({
  ask: { kind, resume },
  review,
  eligible,
  nowMs,
}: {
  ask: SandboxAsk;
  review: ReviewedSandbox[];
  eligible: ReviewedSandbox[];
  nowMs: number;
}) {
  const several = review.length > 1;
  const owners = useOwners(review);
  return (
    <>
      {several ? (
        <SandboxLines
          label="Sandboxes"
          items={review.map((item) => {
            const blocked = blockedReason(item, kind, nowMs, resume);
            const tasks = item.detail?.sandbox.member_count ?? 0;
            const text = blocked
              ? `${STATUS_WORDS.skipped}: ${blocked}`
              : `Ready, ${countOf(tasks, 'task', 'tasks')}`;
            return { ...item, text };
          })}
        />
      ) : (
        <p>
          <SandboxName {...review[0]} />
          {owners.length ? <span className="block">{owners[0]}</span> : null}
        </p>
      )}
      {eligible.length ? (
        <p>{reviewText(kind, eligible, review.length - eligible.length)}</p>
      ) : several ? null : (
        <p role="status">{blockedReason(review[0], kind, nowMs, resume)}</p>
      )}
    </>
  );
}

function Phrase({
  phrase,
  typed,
  busy,
  onType,
}: {
  phrase: string;
  typed: string;
  busy: boolean;
  onType: (typed: string) => void;
}) {
  const id = useId();
  return (
    <>
      <p className="font-medium text-status-error">{DISCARD_WARNING}</p>
      <FormField label={DISCARD_PROMPT}>
        {(control) => (
          <>
            <code id={id} className="block select-all font-mono text-sm text-foreground">
              {phrase}
            </code>
            <input
              {...control}
              className="ui-input w-full font-mono"
              aria-describedby={id}
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              autoFocus
              value={typed}
              readOnly={busy}
              onChange={(event) => onType(event.target.value)}
            />
          </>
        )}
      </FormField>
    </>
  );
}

/** Whether a yes can be given: something to change, and the phrase typed where one is asked. */
function isReady(kind: SandboxAction, count: number, typed: string): boolean {
  return count > 0 && (kind !== 'discard' || typed.trim() === discardPhrase(count));
}

/** What the last try left: the sandboxes it did not change, or how each of several went. */
function Outcome({ results }: { results: SandboxResult[] }) {
  if (results.length === 1)
    return wasAccepted(results[0]) || results[0].status === 'queued' ? null : (
      <ErrorText role="alert">{results[0].message}</ErrorText>
    );
  return (
    <>
      <p role="status">{resultsLine(results)}</p>
      <SandboxLines
        label="Results"
        items={results.map((item) => ({
          ...item,
          text: `${STATUS_WORDS[item.status]}: ${item.message}`,
          bad: item.status === 'failed',
        }))}
      />
    </>
  );
}

/** The dialog's buttons: no, yes, and in the place of a yes that cannot be given a new look. */
function Answers({
  asks,
  verb,
  danger,
  ready,
  busy,
  over,
  onClose,
  onCheck,
}: {
  asks: boolean;
  verb: string;
  danger: boolean;
  ready: boolean;
  busy: boolean;
  /** It is done, and there is nothing to call off. */
  over: boolean;
  onClose: () => void;
  /** Reads the sandboxes again; null while they are being read. */
  onCheck: (() => void) | null;
}) {
  return (
    <>
      <Button data-cancel="" held={busy} onClick={onClose}>
        {over ? 'Close' : 'Cancel'}
      </Button>
      {asks ? (
        <Button
          type="submit"
          look={danger ? 'danger' : 'primary'}
          data-confirm=""
          disabled={!ready}
          busy={busy}
        >
          {verb}
        </Button>
      ) : null}
      {!asks && !over && onCheck ? <Button onClick={onCheck}>Check again</Button> : null}
    </>
  );
}

/** What the dialog says, over its buttons. */
function Body({
  ask,
  several,
  sent: { review, results, applying },
  eligible,
  nowMs,
  typed,
  onType,
}: {
  ask: SandboxAsk;
  several: boolean;
  sent: ReturnType<typeof useSandboxReview>;
  eligible: ReviewedSandbox[];
  nowMs: number;
  typed: string;
  onType: (typed: string) => void;
}) {
  if (!review)
    return <LoadingLine>{several ? 'Reading the sandboxes…' : 'Reading the sandbox…'}</LoadingLine>;
  const typing = applying ? !several : !results && eligible.length > 0;
  return (
    <>
      {results && several ? null : <Question {...{ ask, review, eligible, nowMs }} />}
      {ask.kind === 'discard' && typing ? (
        <Phrase
          phrase={discardPhrase(eligible.length)}
          typed={typed}
          busy={applying}
          onType={onType}
        />
      ) : null}
      {results ? <Outcome results={results} /> : null}
    </>
  );
}

/**
 * Asks before sandboxes are stopped, deleted or taken off the list, and does it. Each is read once
 * for the question, and what it was read as is what the request names, whatever the page behind the
 * dialog reads meanwhile. The server refuses a sandbox that has changed since.
 */
export function SandboxActionDialog({
  ask,
  onDenied,
  onDone,
  onClose,
  returnFocus,
}: {
  ask: SandboxAsk;
  onDenied: () => void;
  /** Told once what came of it, when at least one request was accepted. */
  onDone: (results: SandboxResult[]) => void;
  onClose: () => void;
  /** Where the focus goes then, when that is not what asked. */
  returnFocus?: RefObject<HTMLElement>;
}) {
  const { kind, targets, resume } = ask;
  const several = targets.length > 1;
  const sent = useSandboxReview(kind, targets, onDenied, resume);
  const { review, results, applying } = sent;
  const [typed, setTyped] = useState('');
  const nowMs = useLiveClock();
  /** Those a yes was given for. They stay the ones named, however old their reading grows. */
  const [confirmed, setConfirmed] = useState<ReviewedSandbox[] | null>(null);
  const eligible =
    confirmed ?? (review ?? []).filter((item) => blockedReason(item, kind, nowMs, resume) === null);
  const owners = useOwners(eligible);
  const ready = isReady(kind, eligible.length, typed);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready || applying || results) return;
    // One may have grown too old since this was drawn. The next draw then says so.
    const now = performance.now();
    if (eligible.some((item) => blockedReason(item, kind, now, resume) !== null)) return;
    setConfirmed(eligible);
    const outcome = await sent.apply(eligible);
    if (!outcome?.some(wasAccepted)) return;
    onDone(outcome);
    if (several) return;
    toast.success(outcome[0].message);
    onClose();
  }

  function checkAgain() {
    setTyped('');
    setConfirmed(null);
    sent.again();
  }

  const verb = resume ? 'Resume deletion' : ACTION_VERBS[kind];
  return (
    <DialogFrame
      size={several ? 'lg' : 'md'}
      title={
        resume
          ? 'Resume the deletion?'
          : sandboxQuestion(kind, review ? eligible.length : targets.length, targets.length)
      }
      closeLabel="Close"
      closeButton={false}
      busy={applying}
      onClose={onClose}
      initialFocus="button[data-cancel]"
      returnFocus={returnFocus}
      lang="en"
      bodyDescribes
      noValidate
      onSubmit={(event) => void submit(event)}
      footer={
        <Answers
          asks={applying || (!results && eligible.length > 0)}
          verb={several ? sandboxActionButton(kind, eligible.length, owners) : verb}
          danger={DESTRUCTIVE.has(kind)}
          ready={ready}
          busy={applying}
          over={!applying && Boolean(results?.some(wasAccepted))}
          onClose={onClose}
          onCheck={review && checkAgain}
        />
      }
    >
      <div className="space-y-3 text-sm leading-6 text-secondary">
        <Body {...{ ask, several, sent, eligible, nowMs, typed }} onType={setTyped} />
      </div>
    </DialogFrame>
  );
}
