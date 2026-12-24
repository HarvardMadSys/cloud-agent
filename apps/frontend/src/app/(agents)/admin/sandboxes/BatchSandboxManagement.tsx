'use client';

import { useEffect, useRef, useState } from 'react';

import { getAdminSandbox, type AdminSandboxDetail } from '@/lib/api/adminSandboxes';
import { useConfirm } from '@/components/ui/useConfirm';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAccountNames } from '../accountNames';
import { FILTER_ROW } from '../console';
import { accessDenied, ADMIN_CONFIRM, BUTTON, DANGER_BUTTON, countOf } from '../shared';
import { TypedConfirmation } from '../TypedConfirmation';
import {
  DESTRUCTIVE,
  DISCARD_PROMPT,
  DISCARD_WARNING,
  discardPhrase,
  discardSummary,
  sandboxActionButton,
  sandboxQuestion,
} from './actionLabels';
import type { SandboxObservation } from './present';
import {
  applySandboxAction,
  sandboxActionBlocked,
  sandboxActionState,
  type SandboxAction,
  withoutContainer,
} from './sandboxActions';

const ACTIONS: { value: SandboxAction; label: string }[] = [
  { value: 'stop', label: 'Stop idle sandboxes' },
  { value: 'delete', label: 'Archive to S3 and delete' },
  { value: 'discard', label: 'Delete without archive' },
  { value: 'archive', label: 'Remove from inventory' },
  { value: 'restore', label: 'Restore to inventory' },
];
const CONCURRENCY = 4;

interface ReviewedSandbox {
  id: string;
  /** The session's title, where admin pages may show it; the ID names it otherwise. */
  title: string | null;
  detail: AdminSandboxDetail | null;
  observedAtMs: number;
  error: string | null;
}

interface BatchResult {
  id: string;
  title: string | null;
  status: 'queued' | 'requested' | 'completed' | 'failed' | 'skipped';
  message: string;
}

async function runBounded<T>(items: T[], signal: AbortSignal, apply: (item: T) => Promise<void>) {
  let index = 0;
  await Promise.all(
    Array.from({ length: Math.min(CONCURRENCY, items.length) }, async () => {
      while (!signal.aborted && index < items.length) {
        const item = items[index++];
        await apply(item);
      }
    }),
  );
}

function blockedReason(item: ReviewedSandbox, kind: SandboxAction, nowMs: number): string | null {
  if (item.error) return item.error;
  const state = sandboxActionState(item.detail, item.observedAtMs, nowMs);
  const blocked = sandboxActionBlocked(kind, state);
  if (blocked) return blocked;
  if (kind === 'archive' && item.detail?.sandbox.archived_at)
    return 'This sandbox is already removed from inventory.';
  if (kind === 'restore' && !item.detail?.sandbox.archived_at)
    return 'This sandbox is already in inventory.';
  return null;
}

function consequence(kind: SandboxAction, items: ReviewedSandbox[]): string {
  if (kind === 'stop')
    return 'Workspace files are kept. New work is blocked until the host confirms the stop.';
  if (kind === 'archive')
    return 'Containers, workspace files, native sessions and chat history are kept. An entry returns when its host reports it running or new work resumes.';
  if (kind === 'restore') return '';
  const running = items.some((item) => item.detail?.sandbox.state === 'running');
  const verification = running
    ? 'Where one is recorded as running, the server first verifies that its container is stopped or dead, and idle; it does not stop a running one. '
    : '';
  if (kind === 'delete')
    return `${verification}Workspace files and native session history are uploaded to S3 and verified first. Live native resume ends. Chat history remains.`;
  const sandboxes = items.flatMap((item) => (item.detail ? [item.detail.sandbox] : []));
  const absent = sandboxes.filter(withoutContainer);
  const restorable = absent.filter((sandbox) => sandbox.restorable).length;
  const absentNote = absent.length
    ? ` ${absent.length} of them have no container, and their chats cannot continue.${restorable ? ` The files saved in the checkpoint of ${restorable} of these are lost to their chats.` : ''}`
    : '';
  const cold = sandboxes.filter(
    (sandbox) => sandbox.state === 'cold' && !withoutContainer(sandbox),
  ).length;
  const coldNote = cold
    ? ` ${cold} of them exist only as a checkpoint in S3: they are deleted at once. The files saved in it are lost to their chats, the chats cannot continue, and their queued messages fail. The checkpoints stay in S3 under the bucket’s lifecycle rules.`
    : '';
  return `${verification}Workspace files and native session history on the host are destroyed without an S3 archive and cannot be restored. Chat history remains.${coldNote}${absentNote}`;
}

function confirmation(kind: SandboxAction, items: ReviewedSandbox[], skipped: number): string {
  const sessions = items.reduce((sum, item) => sum + (item.detail?.sandbox.member_count ?? 0), 0);
  const label = ACTIONS.find((action) => action.value === kind)!.label;
  const scope = `${label} for ${countOf(items.length, 'sandbox', 'sandboxes')} shared by ${countOf(sessions, 'member session', 'member sessions')}? `;
  const skipping = skipped
    ? `${skipped} other selected ${skipped === 1 ? 'sandbox is' : 'sandboxes are'} skipped; the review lists why. `
    : '';
  return (scope + skipping + consequence(kind, items)).trimEnd();
}

/** Each reviewed sandbox's starting result: skipped, with why, or queued. */
function planBatch(review: ReviewedSandbox[], kind: SandboxAction, nowMs: number) {
  const results = review.map((item): BatchResult => {
    const blocked = blockedReason(item, kind, nowMs);
    return {
      id: item.id,
      title: item.title,
      status: blocked ? 'skipped' : 'queued',
      message: blocked ?? 'Waiting to submit.',
    };
  });
  const eligible = review.filter((_, index) => results[index].status === 'queued');
  return { eligible, results };
}

/** What the server's answer to an accepted change means for its sandbox. */
function appliedResult(
  kind: SandboxAction,
  next: AdminSandboxDetail | undefined,
): Pick<BatchResult, 'status' | 'message'> {
  if (kind === 'stop')
    return { status: 'requested', message: 'Stop requested. Waiting for the host.' };
  if (kind === 'archive') return { status: 'completed', message: 'Removed from inventory.' };
  if (kind === 'restore') return { status: 'completed', message: 'Restored to inventory.' };
  // Only a sandbox that no host holds is deleted by the request itself.
  if (next?.sandbox?.deletion_state !== 'deleted')
    return { status: 'requested', message: 'Deletion requested. Waiting for the host.' };
  return {
    status: 'completed',
    message: next.sandbox.container_id
      ? 'Deleted at once: only its checkpoint in S3 held it, so no host was asked.'
      : 'Deleted at once: it had no container, and its host is gone.',
  };
}

function batchStatus(applying: boolean, results: BatchResult[]): string {
  const accepted = results.filter(
    (item) => item.status === 'completed' || item.status === 'requested',
  ).length;
  const skipped = results.filter((item) => item.status === 'skipped').length;
  const skippedNote = skipped ? ` ${skipped} skipped; each says why below.` : '';
  const of = countOf(results.length, 'sandbox', 'sandboxes');
  return `${applying ? 'Batch in progress.' : 'Batch finished.'} ${accepted} of ${of} accepted.${skippedNote}`;
}

/** A sandbox in the review and its results: its title, when it has one, and its ID. */
function SandboxName({ title, id }: { title: string | null; id: string }) {
  return (
    <>
      {title && <span className="font-medium">{title}</span>} <code>{id}</code>
    </>
  );
}

/**
 * The button that applies a reviewed batch: its verb, how many sandboxes and
 * whose. Deleting without an archive asks for a typed phrase first; the
 * confirmation with the full consequences still follows either way.
 */
function BatchApply({
  kind,
  eligible,
  applying,
  disabled,
  onApply,
}: {
  kind: SandboxAction;
  eligible: ReviewedSandbox[];
  applying: boolean;
  disabled: boolean;
  onApply: () => void;
}) {
  const ownerIds = [...new Set(eligible.map((item) => item.detail!.sandbox.user_id))];
  const nameOf = useAccountNames(ownerIds);
  const owners = ownerIds.map((id) => nameOf(id) ?? id);
  const label = applying ? 'Applying batch…' : sandboxActionButton(kind, eligible.length, owners);
  if (kind === 'discard')
    return (
      <div>
        <TypedConfirmation
          label="Delete without archive"
          consequence={discardSummary(eligible.length)}
          warning={DISCARD_WARNING}
          prompt={DISCARD_PROMPT}
          phrase={discardPhrase(eligible.length)}
          confirm={label}
          busy={disabled}
          blocked={eligible.length === 0}
          onConfirm={onApply}
        />
      </div>
    );
  return (
    <button
      type="button"
      className={`self-start ${DESTRUCTIVE.has(kind) ? DANGER_BUTTON : BUTTON} ui-button-held`}
      disabled={eligible.length === 0}
      aria-disabled={disabled}
      onClick={onApply}
    >
      {label}
    </button>
  );
}

export function BatchSandboxManagement({
  selected,
  nowMs,
  onDenied,
  onChanged,
  onCompleted,
  onBusyChange,
}: {
  selected: SandboxObservation[];
  nowMs: number;
  onDenied: () => void;
  onChanged: () => void;
  onCompleted: (ids: string[]) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  // No action comes ready: nothing is reviewed or applied until the
  // administrator picks one. Picking it reads each selected sandbox again.
  const [kind, setKind] = useState<SandboxAction | ''>('');
  const [review, setReview] = useState<ReviewedSandbox[] | null>(null);
  const [results, setResults] = useState<BatchResult[]>([]);
  const [busy, setBusy] = useState<'review' | 'apply' | null>(null);
  const request = useRef<AbortController | null>(null);
  const { confirm, confirmation: question } = useConfirm(ADMIN_CONFIRM);
  const selectionKey = JSON.stringify(selected.map(({ sandbox }) => sandbox.id).sort());

  useEffect(() => {
    setReview(null);
  }, [selectionKey]);
  useEffect(() => () => request.current?.abort(), []);

  function updateResult(id: string, status: BatchResult['status'], message: string) {
    setResults((current) =>
      current.map((item) => (item.id === id ? { ...item, status, message } : item)),
    );
  }

  async function reviewSelected(chosen: SandboxAction) {
    if (request.current || selected.length === 0) return;
    setKind(chosen);
    const controller = new AbortController();
    request.current = controller;
    setBusy('review');
    onBusyChange(true);
    setReview(null);
    setResults([]);
    const items: ReviewedSandbox[] = selected.map(({ sandbox }) => ({
      id: sandbox.id,
      title: sandbox.title,
      detail: null,
      observedAtMs: 0,
      error: null,
    }));
    try {
      await runBounded(items, controller.signal, async (item) => {
        try {
          const detail = await getAdminSandbox(item.id, controller.signal);
          if (controller.signal.aborted) return;
          if (detail.sandbox.id !== item.id)
            throw new Error('Sandbox identity changed. Review it again.');
          item.detail = detail;
          item.observedAtMs = performance.now();
        } catch (cause) {
          if (controller.signal.aborted) return;
          if (accessDenied(cause)) {
            controller.abort();
            onDenied();
          } else item.error = getErrorMessage(cause);
        }
      });
      if (!controller.signal.aborted) setReview(items);
    } finally {
      if (!controller.signal.aborted) {
        setBusy(null);
        onBusyChange(false);
      }
      if (request.current === controller) request.current = null;
    }
  }

  async function applyReviewed() {
    if (!review || request.current || !kind) return;
    const { eligible, results: planned } = planBatch(review, kind, performance.now());
    if (eligible.length === 0) {
      // Nothing is refused without a reason: each sandbox says why it was skipped.
      setResults(planned);
      return;
    }
    const text = confirmation(kind, eligible, planned.length - eligible.length);
    if (!(await confirm(sandboxQuestion(kind, eligible.length, text))) || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy('apply');
    onBusyChange(true);
    setResults(planned);
    const accepted: string[] = [];
    try {
      await runBounded(eligible, controller.signal, async (item) => {
        // A long confirmation or earlier host checks can age the review. Never
        // fetch a new identity and silently retry an administrator's decision.
        const blocked = blockedReason(item, kind, performance.now());
        if (blocked) {
          updateResult(item.id, 'skipped', blocked);
          return;
        }
        try {
          const sandbox = item.detail!.sandbox;
          const state = sandboxActionState(item.detail, item.observedAtMs, performance.now());
          const next = await applySandboxAction(
            kind,
            sandbox,
            controller.signal,
            state.staleInventoryEntry,
          );
          if (controller.signal.aborted) return;
          accepted.push(item.id);
          const result = appliedResult(kind, next);
          updateResult(item.id, result.status, result.message);
        } catch (cause) {
          if (controller.signal.aborted) return;
          if (accessDenied(cause)) {
            controller.abort();
            onDenied();
          } else updateResult(item.id, 'failed', getErrorMessage(cause));
        }
      });
      if (!controller.signal.aborted) {
        setReview(null);
        if (accepted.length > 0) {
          onCompleted(accepted);
          onChanged();
        }
      }
    } finally {
      if (!controller.signal.aborted) {
        setBusy(null);
        onBusyChange(false);
      }
      if (request.current === controller) request.current = null;
    }
  }

  // The row of actions sits under the filter row while rows are selected.
  // What a batch found and did stays under it after its rows leave the selection.
  if (selected.length === 0 && !review && results.length === 0) return question;
  return (
    <section aria-label="Batch sandbox operations" className="flex flex-col gap-3">
      {question}
      {selected.length > 0 && (
        <div className={FILTER_ROW}>
          <p className="mr-2 text-sm font-semibold text-foreground">
            {countOf(selected.length, 'sandbox', 'sandboxes')} selected
          </p>
          {ACTIONS.map(({ value, label }) => (
            <button
              key={value}
              type="button"
              className={`${BUTTON} ui-button-held`}
              aria-pressed={kind === value}
              aria-disabled={busy !== null}
              onClick={() => void reviewSelected(value)}
            >
              {label}
            </button>
          ))}
          {busy === 'review' && (
            <span role="status" className="text-xs text-secondary">
              Reviewing sandboxes…
            </span>
          )}
        </div>
      )}
      {review && kind && (
        <>
          <ul aria-label="Sandbox batch review" className="space-y-1 text-xs text-secondary">
            {review.map((item) => (
              <li key={item.id}>
                <SandboxName title={item.title} id={item.id} />:{' '}
                {blockedReason(item, kind, nowMs) ??
                  `Ready · ${countOf(item.detail!.sandbox.member_count, 'member session', 'member sessions')}`}
              </li>
            ))}
          </ul>
          <BatchApply
            kind={kind}
            eligible={review.filter((item) => blockedReason(item, kind, nowMs) === null)}
            applying={busy === 'apply'}
            disabled={busy !== null}
            onApply={() => void applyReviewed()}
          />
        </>
      )}
      {results.length > 0 && (
        <>
          <p role="status" className="text-sm text-foreground">
            {batchStatus(busy === 'apply', results)}
          </p>
          <ul aria-label="Sandbox batch results" className="space-y-1 text-xs text-secondary">
            {results.map((item) => (
              <li key={item.id}>
                <SandboxName title={item.title} id={item.id} />: {item.status} — {item.message}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
