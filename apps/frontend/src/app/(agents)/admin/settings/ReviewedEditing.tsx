'use client';

import { useCallback, useRef, useState, type ReactNode, type Ref, type RefObject } from 'react';

import { ReviewChangesDialog, type ReviewOutcome, type ReviewRow } from './ReviewChangesDialog';
import { GROUP_HEAD } from './settingRows';

/**
 * Settings are read-only until Edit. This is the same button on every card of
 * the Settings page.
 */
export function EditButton({
  label,
  disabled,
  hidden = false,
  onClick,
  buttonRef,
}: {
  /** Names what it edits, as "Edit Sandbox archives". */
  label: string;
  disabled: boolean;
  hidden?: boolean;
  onClick: () => void;
  buttonRef?: Ref<HTMLButtonElement>;
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      aria-label={label}
      disabled={disabled}
      hidden={hidden}
      className={`ui-button ui-button-ghost min-h-9 shrink-0 gap-1.5 px-2.5 text-xs hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${hidden ? 'hidden' : ''}`}
      onClick={onClick}
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 20 20"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        className="h-4 w-4"
      >
        <path d="m12.5 4.5 3 3M4 16l3.5-.5L16 7a2.1 2.1 0 0 0-3-3l-8.5 8.5L4 16Z" />
      </svg>
      Edit
    </button>
  );
}

export function EditingBadge() {
  return <span className="text-xs text-accent">Editing</span>;
}

/** A card's title, Editing while it is edited, and its Edit button at the end of the row. */
export function CardHeading({
  children,
  editing,
  canEdit,
  busy,
  editLabel,
  editButton,
  onEdit,
}: {
  /** The card's heading element. */
  children: ReactNode;
  editing: boolean;
  /** False until there are saved values to edit. */
  canEdit: boolean;
  busy: boolean;
  editLabel: string;
  editButton: Ref<HTMLButtonElement>;
  onEdit: () => void;
}) {
  return (
    <div className={GROUP_HEAD}>
      <div className="flex min-w-0 flex-wrap items-baseline gap-2.5">
        {children}
        {editing && <EditingBadge />}
      </div>
      {canEdit && (
        <EditButton
          buttonRef={editButton}
          label={editLabel}
          disabled={busy || editing}
          hidden={editing}
          onClick={onEdit}
        />
      )}
    </div>
  );
}

/**
 * The bar under a group being edited: how many changes it holds and what it
 * edits, Cancel, which discards them, and Review changes, which submits the
 * group's form. It floats at the bottom of the column while its group is in
 * view, so the count and both buttons stay in reach of a long group.
 */
export const REVIEW_BAR =
  'sticky bottom-4 z-10 mt-4 rounded-xl border border-border bg-surface-raised py-2 pl-4 pr-2 shadow-card';

export function ReviewFooter({
  subject,
  changed,
  busy,
  onCancel,
  canReview = true,
  onReview,
  className = REVIEW_BAR,
}: {
  /** What the card edits, for the buttons' names: "Review Sandbox archives changes". */
  subject: string;
  changed: number;
  busy: boolean;
  onCancel: () => void;
  /** False while something other than a missing change keeps the review closed. */
  canReview?: boolean;
  /** Told which button opened the review, for focus to return to. */
  onReview?: (button: HTMLButtonElement) => void;
  className?: string;
}) {
  return (
    <div className={`flex flex-wrap items-center justify-end gap-2 ${className}`}>
      <span className="mr-auto min-w-0 text-sm">
        <span className="font-medium text-foreground">
          {changed
            ? `${changed} unsaved ${changed === 1 ? 'change' : 'changes'}`
            : 'No changes yet'}
        </span>
        <span className="text-secondary"> · {subject}</span>
      </span>
      <button
        type="button"
        disabled={busy}
        className="ui-button ui-button-ghost min-h-11"
        onClick={onCancel}
        aria-label={`Cancel editing ${subject}`}
      >
        Cancel
      </button>
      <button
        type="submit"
        disabled={busy || !changed || !canReview}
        className="ui-button ui-button-primary min-h-11"
        aria-label={`Review ${subject} changes`}
        onClick={(event) => onReview?.(event.currentTarget)}
      >
        Review changes
      </button>
    </div>
  );
}

/**
 * The review a card has open: the rows it shows, what applying them saves,
 * and why the server refused the last Apply, if it did. Applying closes the
 * review once saved; a refusal keeps it open with the reason, and Back to
 * editing returns to the drafts unchanged.
 */
export function useReview<Payload>() {
  const [review, setReview] = useState<{ rows: ReviewRow[]; payload: Payload } | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);
  const returnFocus = useRef<HTMLElement | null>(null);

  // With no change there is nothing to review, as when Enter submits an unchanged form.
  const open = useCallback((rows: ReviewRow[], payload: Payload, opener?: HTMLElement | null) => {
    if (!rows.length) return;
    if (opener !== undefined) returnFocus.current = opener;
    setRefusal(null);
    setReview({ rows, payload });
  }, []);

  const close = useCallback(() => setReview(null), []);

  /**
   * Save the open review with `save`. On success `onSaved` runs first, so the
   * card can leave editing before focus returns to `focusAfter`.
   */
  const apply = async (
    save: (payload: Payload) => Promise<ReviewOutcome>,
    { onSaved, focusAfter }: { onSaved?: () => void; focusAfter?: HTMLElement | null } = {},
  ) => {
    if (!review || applying) return;
    setApplying(true);
    setRefusal(null);
    try {
      const outcome = await save(review.payload);
      if (outcome.saved) {
        if (focusAfter !== undefined) returnFocus.current = focusAfter;
        onSaved?.();
        setReview(null);
      } else {
        setRefusal(outcome.refusal ?? null);
      }
    } finally {
      setApplying(false);
    }
  };

  return { review, refusal, applying, open, close, apply, returnFocus };
}

/** The review `useReview` keeps for a card. */
export type Review<Payload> = ReturnType<typeof useReview<Payload>>;

/**
 * A card's open review, if it has one. Apply changes saves it with `save`;
 * once saved, `onSaved` runs and focus goes to `focusAfter`, the card's Edit.
 */
export function OpenReview<Payload>({
  review,
  busy,
  description,
  stale = null,
  save,
  onSaved,
  focusAfter,
}: {
  review: Review<Payload>;
  busy: boolean;
  description: string;
  /** Why the review can no longer be applied, when it cannot. */
  stale?: string | false | null;
  save: (payload: Payload) => Promise<ReviewOutcome>;
  onSaved?: () => void;
  focusAfter?: RefObject<HTMLElement>;
}) {
  if (!review.review) return null;
  return (
    <ReviewChangesDialog
      rows={review.review.rows}
      busy={busy || review.applying}
      refusal={review.refusal}
      stale={stale || null}
      description={description}
      onClose={review.close}
      onConfirm={() =>
        void review.apply(save, {
          onSaved,
          ...(focusAfter ? { focusAfter: focusAfter.current } : {}),
        })
      }
      returnFocus={review.returnFocus}
    />
  );
}
