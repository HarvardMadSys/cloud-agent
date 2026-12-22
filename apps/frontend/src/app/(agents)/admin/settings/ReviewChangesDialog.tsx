'use client';

import { useId, useRef, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';

import { useModalDialog } from '@/components/ui/useModalDialog';

import { SettingsIcon } from './SettingsIcon';
import { ExitGhost } from '@/lib/exitGhost';

const BUTTON_CLASS = 'ui-button ui-button-secondary min-h-11';

/** One change as the review shows it: what is saved now, and what applying saves. */
export interface ReviewRow {
  key: string;
  label: string;
  current: ReactNode;
  next: ReactNode;
  /** The heading over `next`: "New value" unless the change restores a default. */
  nextHeading?: string;
  /** What else the change does, said under its values. */
  note?: ReactNode;
}

/** Why a review cannot be applied once a value it shows as current was saved again. */
export const CHANGED_SINCE_REVIEW =
  'Settings changed after this review. Go back to editing to see the current values, then review the changes again.';

/** What applying a review came to: saved, or refused with the server's reason. */
export interface ReviewOutcome {
  saved: boolean;
  refusal?: string;
}

/**
 * The one review every settings change goes through before it is saved: each
 * change's current and new value side by side, then Apply changes, or Back to
 * editing with the drafts kept. A reset (a default restored, a secret cleared)
 * is confirmed the same way, in red.
 */
export function ReviewChangesDialog({
  rows,
  busy,
  onClose,
  onConfirm,
  returnFocus,
  title = 'Review changes',
  description,
  stale = null,
  refusal = null,
  reset = false,
  held = false,
  confirmLabel = 'Apply changes',
}: {
  rows: ReviewRow[];
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
  returnFocus: RefObject<HTMLElement>;
  title?: string;
  description: string;
  /** Why the review can no longer be applied: what it shows as current has changed since. */
  stale?: string | null;
  /** Why the server refused applying it. */
  refusal?: string | null;
  reset?: boolean;
  /** Apply waits, as while what a change reaches is still being counted. */
  held?: boolean;
  confirmLabel?: string;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useModalDialog(panel, { busy, onClose, initialFocus: '[data-cancel]', returnFocus });
  // Outside the page's English root, so it says it is English itself.
  return createPortal(
    <div
      lang="en"
      className="ui-scrim fixed inset-0 z-[100] flex items-center justify-center bg-black/35 p-4 backdrop-blur-[2px]"
    >
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-description`}
        className="ui-dialog-panel ui-card max-h-[calc(100dvh-2rem)] w-full max-w-2xl overflow-y-auto rounded-2xl p-0 shadow-2xl"
      >
        <div className="flex items-center gap-3 px-5 pt-5 sm:px-6 sm:pt-6">
          <span
            className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${reset ? 'bg-status-error/10 text-status-error' : 'bg-surface-muted text-foreground'}`}
          >
            <SettingsIcon kind={reset ? 'lock' : 'review'} className="h-5 w-5" />
          </span>
          <h2 id={`${id}-title`} className="text-lg font-semibold tracking-tight text-foreground">
            {title}
          </h2>
          {!reset && (
            <span className="ml-auto shrink-0 rounded-full bg-surface-muted px-2.5 py-1 text-xs text-muted">
              {rows.length} {rows.length === 1 ? 'change' : 'changes'}
            </span>
          )}
        </div>
        <p id={`${id}-description`} className="mt-3 px-5 text-sm leading-6 text-secondary sm:px-6">
          {description}
        </p>
        <div className="mx-5 my-5 divide-y divide-border sm:mx-6 sm:my-6">
          {rows.map((row) => (
            <ReviewRowValues key={row.key} row={row} reset={reset} />
          ))}
        </div>
        {(stale ?? refusal) && (
          <p role="alert" className="mx-5 mb-5 text-sm text-status-error sm:mx-6">
            {stale ?? refusal}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2 border-t border-border bg-surface-muted/50 px-5 py-4 sm:px-6">
          <button
            data-cancel
            type="button"
            disabled={busy}
            onClick={onClose}
            className={BUTTON_CLASS}
          >
            {reset ? 'Cancel' : 'Back to editing'}
          </button>
          <button
            type="button"
            disabled={busy || !!stale || held}
            onClick={onConfirm}
            className={`ui-button min-h-11 ${reset ? 'bg-status-error text-white hover:opacity-90' : 'ui-button-primary'}`}
          >
            {busy ? 'Applying…' : confirmLabel}
          </button>
        </div>
      </div>
      <ExitGhost />
    </div>,
    document.body,
  );
}

function ReviewRowValues({ row, reset }: { row: ReviewRow; reset: boolean }) {
  return (
    <div className="py-4 first:pt-0 last:pb-0">
      <p className="text-sm font-medium text-foreground">{row.label}</p>
      <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] sm:items-stretch">
        <div className="min-w-0 rounded-xl bg-surface-muted/80 p-3.5">
          <dt className="mb-2 text-xs font-medium text-secondary">Current value</dt>
          <dd className="whitespace-pre-wrap break-words text-[13px] leading-6 text-secondary [overflow-wrap:anywhere]">
            {row.current}
          </dd>
        </div>
        <span aria-hidden="true" className="hidden items-center px-1 text-muted sm:flex">
          <svg
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            className="h-4 w-4"
          >
            <path d="M4 10h12m-5-5 5 5-5 5" />
          </svg>
        </span>
        <div
          className={`min-w-0 rounded-xl border p-3.5 ${reset ? 'border-status-error/20 bg-status-error/5' : 'border-border-strong bg-surface'}`}
        >
          <dt className="mb-2 text-xs font-medium text-secondary">
            {row.nextHeading ?? 'New value'}
          </dt>
          <dd className="whitespace-pre-wrap break-words text-[13px] font-medium leading-6 text-foreground [overflow-wrap:anywhere]">
            {row.next}
          </dd>
        </div>
      </dl>
      {row.note && <p className="mt-2 text-xs leading-5 text-status-warning">{row.note}</p>}
    </div>
  );
}
