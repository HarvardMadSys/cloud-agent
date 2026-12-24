'use client';

import type { ReactNode, RefObject } from 'react';

import { DialogFrame } from '@/components/ui/DialogFrame';

import { SettingsIcon } from './SettingsIcon';
import { ErrorText } from '@/components/ui/ErrorText';

const BUTTON_CLASS = 'ui-button ui-button-secondary';

export interface ReviewRow {
  key: string;
  label: string;
  current: ReactNode;
  next: ReactNode;
  /** "New value" unless the change restores a default. */
  nextHeading?: string;
  note?: ReactNode;
}

export const CHANGED_SINCE_REVIEW =
  'Settings changed after this review. Go back to editing to see the current values, then review the changes again.';

export interface ReviewOutcome {
  saved: boolean;
  refusal?: string;
}

/**
 * The one review every settings change goes through before it is saved. A reset (a default
 * restored, a secret cleared) is confirmed the same way, in red.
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
  /** What applying does that the values do not say. */
  description?: string;
  /** Why the review cannot be applied: what it shows as current has changed, or may have. */
  stale?: string | null;
  refusal?: string | null;
  reset?: boolean;
  /** Apply waits, as while what a change reaches is still being counted. */
  held?: boolean;
  confirmLabel?: string;
}) {
  return (
    <DialogFrame
      size="2xl"
      title={title}
      icon={<SettingsIcon kind={reset ? 'lock' : 'review'} className="h-5 w-5" />}
      iconTone={reset ? 'danger' : 'neutral'}
      description={description}
      headerEnd={
        !reset && (
          <span className="shrink-0 rounded-full bg-surface-muted px-2.5 py-1 text-xs text-muted">
            {rows.length} {rows.length === 1 ? 'change' : 'changes'}
          </span>
        )
      }
      closeLabel="Close"
      onClose={onClose}
      busy={busy}
      initialFocus="[data-cancel]"
      returnFocus={returnFocus}
      // Outside the page's English root, so it says it is English itself.
      lang="en"
      footer={
        <>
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
            disabled={!!stale || held}
            aria-disabled={busy}
            aria-busy={busy}
            onClick={() => {
              if (!busy) onConfirm();
            }}
            className={`ui-button ${reset ? 'ui-button-danger' : 'ui-button-primary'} ui-button-held`}
          >
            {busy ? 'Applying…' : confirmLabel}
          </button>
        </>
      }
    >
      <div className="divide-y divide-border">
        {rows.map((row) => (
          <ReviewRowValues key={row.key} row={row} reset={reset} />
        ))}
      </div>
      {(stale ?? refusal) && (
        <ErrorText role="alert" className="mt-5 text-sm">
          {stale ?? refusal}
        </ErrorText>
      )}
    </DialogFrame>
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
