'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactElement,
  type ReactNode,
  type RefObject,
} from 'react';

import { useT } from '@/components/providers';
import { ModelConnectionsLink } from '@/components/features/settings/ModelConnectionsLink';
import { CheckIcon } from '@/components/features/settings/icons';

import { NEW_TASK_PROMPT_ID, useFirstRun, type FirstRunStepId } from './firstRun';
import { githubAccessUrl, leaveFor } from './githubAccess';
import { rememberReturn, requestGitHubAccess } from './githubReturn';

// What the getting-started row, the new-task checklist and the Getting started
// settings page share: what each step is called, where it goes, and how Skip
// is said and undone. Which steps there are, and which are behind the owner,
// is the app's first-run answer (firstRun.tsx).

const STEP_LABELS = {
  model: 'gettingStarted.model',
  connect: 'gettingStarted.connect',
  repository: 'gettingStarted.repository',
  task: 'gettingStarted.firstTask',
} as const satisfies Record<FirstRunStepId, string>;

/** A step as a list shows it; `done` is unknown until `/config` has answered. */
export interface ShownStep {
  id: FirstRunStepId;
  done?: boolean;
  enable?: true;
}

/** What a step is called. The owner has a connection, disabled: enabling it is the step. */
export function stepLabel(step: Pick<ShownStep, 'id' | 'enable'>) {
  return step.enable ? 'gettingStarted.enableModel' : STEP_LABELS[step.id];
}

/**
 * The control that takes one step: the Models settings, GitHub, or the
 * new-task box. `children` is told while the trip to GitHub is starting.
 */
export function StepAction({
  step,
  className,
  children,
}: {
  step: FirstRunStepId;
  className: string;
  children: (leaving: boolean) => ReactNode;
}) {
  const pathname = usePathname() ?? '';
  const router = useRouter();
  const [leaving, setLeaving] = useState(false);

  async function goToGitHub(kind: 'connect' | 'manage') {
    // The new-task box holds the draft: when it is on screen, it makes the trip.
    if (requestGitHubAccess(kind)) return;
    setLeaving(true);
    rememberReturn('/');
    try {
      const url = await githubAccessUrl(kind);
      if (url) {
        leaveFor(url);
        return;
      }
      router.push('/settings/integrations');
    } catch {
      // The Integrations page is where a failed lookup is reported and retried.
      router.push('/settings/integrations');
    }
    setLeaving(false);
  }

  if (step === 'model') {
    return <ModelConnectionsLink className={className}>{children(false)}</ModelConnectionsLink>;
  }
  if (step === 'task') {
    return (
      <Link
        href="/"
        onClick={(event) => {
          // Already on the new-task page: the box is right there.
          if (pathname !== '/') return;
          event.preventDefault();
          document.getElementById(NEW_TASK_PROMPT_ID)?.focus();
        }}
        className={className}
      >
        {children(false)}
      </Link>
    );
  }
  return (
    <button
      type="button"
      disabled={leaving}
      onClick={() => void goToGitHub(step === 'connect' ? 'connect' : 'manage')}
      className={className}
    >
      {children(leaving)}
    </button>
  );
}

function StepMark({ done, number }: { done?: boolean; number: number }) {
  if (done) {
    return (
      <span
        aria-hidden="true"
        className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-status-success/15 text-status-success"
      >
        <CheckIcon className="h-3 w-3 shrink-0" />
      </span>
    );
  }
  return (
    <span
      aria-hidden="true"
      className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-border-control text-[11px] tabular-nums text-muted"
    >
      {number}
    </span>
  );
}

const ITEM =
  'flex min-h-10 w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[13px] [@media(pointer:coarse)]:min-h-11';

/**
 * The steps in order, each ticked once it is behind the owner. A step still
 * ahead goes to the screen that does it, and the next one stands out; one
 * behind them is only ticked. Steps whose state is not known yet all read
 * alike, none ticked.
 */
export function GettingStartedStepList({
  steps,
  label,
  className,
}: {
  steps: ShownStep[];
  label?: string;
  className?: string;
}) {
  const t = useT();
  const next = steps.find((step) => step.done === false)?.id;
  return (
    <ol aria-label={label} className={className}>
      {steps.map((step, index) =>
        step.done ? (
          <li key={step.id} className={`${ITEM} text-muted`}>
            <StepMark done number={index + 1} />
            <span aria-hidden="true" className="min-w-0 flex-1">
              {t(stepLabel(step))}
            </span>
            <span className="sr-only">
              {t('gettingStarted.stepDone', { step: t(stepLabel(step)) })}
            </span>
          </li>
        ) : (
          <li key={step.id}>
            <StepAction
              step={step.id}
              className={`ui-focus-ring group ${ITEM} transition-colors hover:bg-surface-hover disabled:cursor-wait disabled:opacity-70 ${
                step.id === next
                  ? 'font-medium text-foreground'
                  : step.done === undefined
                    ? 'text-foreground'
                    : 'text-muted'
              }`}
            >
              {(leaving) => (
                <>
                  <StepMark number={index + 1} />
                  <span className="min-w-0 flex-1">
                    {leaving ? t('connect.leaving') : t(stepLabel(step))}
                  </span>
                  <ArrowIcon />
                </>
              )}
            </StepAction>
          </li>
        ),
      )}
    </ol>
  );
}

export function ArrowIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0 text-muted opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M5 12h14m0 0-6-6m6 6-6 6" />
    </svg>
  );
}

/** How long the note after Skip stays, once nothing is holding it. */
export const UNDO_SKIP_MS = 6000;

// Said in the guide's place right after Skip: where it went, and a way back for
// a Skip pressed by mistake. It leaves after a few seconds, but not while it
// is pointed at or focused — not from under a hand reaching for Undo.
function SkippedNote({
  className,
  focusUndo,
  onUndo,
  onGone,
}: {
  className: string;
  focusUndo: boolean;
  onUndo: (fromKeyboard: boolean) => void;
  onGone: () => void;
}) {
  const t = useT();
  const undo = useRef<HTMLButtonElement>(null);
  const [pointedAt, setPointedAt] = useState(false);
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (focusUndo) undo.current?.focus();
  }, [focusUndo]);

  useEffect(() => {
    if (pointedAt || focused) return undefined;
    const timer = window.setTimeout(onGone, UNDO_SKIP_MS);
    return () => window.clearTimeout(timer);
  }, [pointedAt, focused, onGone]);

  return (
    <div className={className}>
      <div
        role="status"
        onMouseEnter={() => setPointedAt(true)}
        onMouseLeave={() => setPointedAt(false)}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        className="flex items-center gap-2 rounded-xl bg-surface-hover px-2.5 py-2 text-[12px] leading-snug text-muted"
      >
        <span className="min-w-0 flex-1">{t('gettingStarted.hidden')}</span>
        <button
          ref={undo}
          type="button"
          // A press from the keyboard has no click count.
          onClick={(event) => onUndo(event.detail === 0)}
          className="ui-focus-ring shrink-0 rounded-lg px-1.5 py-1 font-medium text-foreground transition-colors hover:bg-surface [@media(pointer:coarse)]:min-h-11"
        >
          {t('gettingStarted.undo')}
        </button>
      </div>
    </div>
  );
}

/**
 * Skip for a guide, with the note that follows it. A Skip pressed from the
 * keyboard hands its place to Undo, and Undo hands it back, so focus is not
 * dropped. `note` is what to show in the guide's place, while there is one.
 */
export function useSkip(noteClassName: string): {
  skipButton: RefObject<HTMLButtonElement>;
  onSkip: (event: MouseEvent<HTMLButtonElement>) => void;
  note: ReactElement | null;
} {
  const { skip, hidden, show } = useFirstRun();
  // Set by Skip until the note after it goes.
  const [note, setNote] = useState<{ fromKeyboard: boolean } | null>(null);
  const noteGone = useCallback(() => setNote(null), []);
  const skipButton = useRef<HTMLButtonElement>(null);
  const refocusSkip = useRef(false);

  // Brought back from Settings while the note was still up: it has nothing
  // left to say.
  useEffect(() => {
    if (!hidden) setNote(null);
  }, [hidden]);

  useEffect(() => {
    if (!refocusSkip.current || !skipButton.current) return;
    refocusSkip.current = false;
    skipButton.current.focus();
  });

  return {
    skipButton,
    onSkip: (event) => {
      skip();
      setNote({ fromKeyboard: event.detail === 0 });
    },
    note:
      note && hidden ? (
        <SkippedNote
          className={noteClassName}
          focusUndo={note.fromKeyboard}
          onUndo={(fromKeyboard) => {
            refocusSkip.current = fromKeyboard;
            setNote(null);
            show();
          }}
          onGone={noteGone}
        />
      ) : null,
  };
}

/** The guide's Skip, beside its progress. */
export function SkipControl({
  done,
  total,
  skipButton,
  onSkip,
}: {
  done: number;
  total: number;
  skipButton: RefObject<HTMLButtonElement>;
  onSkip: (event: MouseEvent<HTMLButtonElement>) => void;
}) {
  const t = useT();
  return (
    <span className="flex items-center gap-1">
      <span className="tabular-nums">{t('gettingStarted.progress', { done, total })}</span>
      <span aria-hidden="true">·</span>
      <button
        ref={skipButton}
        type="button"
        onClick={onSkip}
        className="ui-focus-ring rounded-lg px-1.5 py-1 transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11"
      >
        {t('gettingStarted.skip')}
      </button>
    </span>
  );
}
