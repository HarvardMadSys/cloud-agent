'use client';

import { buttonClass } from '@/components/ui/Button';
import { Disclosing } from '@/components/ui/Disclosing';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type MouseEvent,
  type ReactElement,
  type ReactNode,
  type RefObject,
} from 'react';

import { useT } from '@/components/providers';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { leaving as gone } from '@/lib/useAction';
import { ModelConnectionsLink } from '@/components/features/agents/models/ModelConnectionsLink';
import { CheckIcon } from '@/components/ui/icons';

import { NEW_TASK_PROMPT_ID, useFirstRun, type FirstRunStepId } from './firstRun';
import { githubAccessUrl, leaveFor } from '@/components/features/agents/githubAccess';
import { rememberReturn, requestGitHubAccess } from '@/components/features/agents/githubReturn';

// What the getting-started row, the new-task checklist and the Getting started settings page share.
// Which steps there are is firstRun.tsx's answer.

const STEP_LABELS = {
  model: 'gettingStarted.model',
  connect: 'gettingStarted.connect',
  repository: 'gettingStarted.repository',
  task: 'gettingStarted.firstTask',
} as const satisfies Record<FirstRunStepId, string>;

// The steps that leave the app for GitHub, and what each says first about what GitHub will ask.
const GITHUB_STEPS = {
  connect: 'gettingStarted.connectAbout',
  repository: 'gettingStarted.repositoryAbout',
} as const satisfies Partial<Record<FirstRunStepId, string>>;

type GitHubStepId = keyof typeof GITHUB_STEPS;

export function leavesForGitHub(step: FirstRunStepId): step is GitHubStepId {
  return step in GITHUB_STEPS;
}

/** `done` is unknown until `/config` has answered. */
export interface ShownStep {
  id: FirstRunStepId;
  done?: boolean;
  enable?: true;
}

export function stepLabel(step: Pick<ShownStep, 'id' | 'enable'>) {
  return step.enable ? 'gettingStarted.enableModel' : STEP_LABELS[step.id];
}

/** The control that takes one step. `children` is told while the trip to GitHub is starting. */
export function StepAction({
  step,
  className,
  describedBy,
  trip,
  children,
}: {
  step: FirstRunStepId;
  className: string;
  describedBy?: string;
  /** The trip's state, when the caller outlives this control. */
  trip?: [boolean, (leaving: boolean) => void];
  children: (leaving: boolean) => ReactNode;
}) {
  const pathname = usePathname() ?? '';
  const router = useRouter();
  const own = useState(false);
  const [leaving, setLeaving] = trip ?? own;

  async function goToGitHub(kind: 'connect' | 'manage') {
    // The new-task box holds the draft: when it is on screen, it makes the trip.
    if (requestGitHubAccess(kind)) return;
    setLeaving(true);
    rememberReturn('/');
    try {
      const url = await githubAccessUrl(kind);
      if (url) {
        leaveFor(url);
        await gone();
      } else router.push('/settings/integrations');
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
      // Marked rather than disabled while leaving, so it keeps keyboard focus.
      aria-disabled={leaving || undefined}
      aria-describedby={describedBy}
      onClick={() => {
        if (!leaving) void goToGitHub(step === 'connect' ? 'connect' : 'manage');
      }}
      className={className}
    >
      {children(leaving)}
    </button>
  );
}

/**
 * A step that leaves for GitHub: it opens a sentence on what GitHub will be asked, with the button
 * that goes there. `panelClassName` lines the sentence up with the step's label.
 */
export function GitHubStep({
  step,
  open,
  onToggle,
  className,
  panelClassName,
  children,
}: {
  step: GitHubStepId;
  open: boolean;
  onToggle: () => void;
  className: string;
  panelClassName: string;
  children: ReactNode;
}) {
  const t = useT();
  const { branding } = useSiteConfig();
  const panelId = useId();
  const aboutId = useId();
  // Kept here, so closing the step while GitHub is opening does not forget the trip and let a
  // second press start another.
  const trip = useState(false);
  return (
    <Disclosing open={open}>
      <button
        type="button"
        // At the foot of the sidebar what opens under it moves it up.
        data-glide-row=""
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={onToggle}
        className={className}
      >
        {children}
        <DisclosureChevron open={open} className="text-muted" />
      </button>
      {open ? (
        <div id={panelId} data-disclosure-body="" className={panelClassName}>
          <p id={aboutId} className="text-[12px] leading-5 text-secondary">
            {t(GITHUB_STEPS[step], { app_name: branding.appName })}
          </p>
          <StepAction
            step={step}
            describedBy={aboutId}
            trip={trip}
            className={`${buttonClass('secondary', 'sm')} ui-button-held mt-2`}
          >
            {(leaving) => (leaving ? t('connect.leaving') : t('gettingStarted.continueToGitHub'))}
          </StepAction>
        </div>
      ) : null}
    </Disclosing>
  );
}

function StepMark({ done, number }: { done?: boolean; number: number }) {
  if (done) {
    return (
      <span
        aria-hidden="true"
        className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-status-success/15 text-status-success"
      >
        <CheckIcon size={12} />
      </span>
    );
  }
  return (
    <span
      aria-hidden="true"
      className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-border-control text-[12px] tabular-nums text-muted"
    >
      {number}
    </span>
  );
}

const ITEM =
  'flex min-h-10 w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[13px] [@media(pointer:coarse)]:min-h-11';
// Under the step's label: past its padding, its mark and the gap after it.
const ITEM_PANEL = 'pb-2 pl-[2.375rem] pr-2';

function StepAhead({
  step,
  number,
  tone,
  open,
  onToggle,
}: {
  step: ShownStep;
  number: number;
  tone: string;
  open: boolean;
  onToggle: () => void;
}) {
  const t = useT();
  const className = `ui-focus-ring group ${ITEM} transition-colors hover:bg-surface-hover ${tone}`;
  const summary = (
    <>
      <StepMark number={number} />
      <span className="min-w-0 flex-1">{t(stepLabel(step))}</span>
    </>
  );
  if (leavesForGitHub(step.id)) {
    return (
      <GitHubStep
        step={step.id}
        open={open}
        onToggle={onToggle}
        className={className}
        panelClassName={ITEM_PANEL}
      >
        {summary}
      </GitHubStep>
    );
  }
  return (
    <StepAction step={step.id} className={className}>
      {() => (
        <>
          {summary}
          <ArrowIcon />
        </>
      )}
    </StepAction>
  );
}

/**
 * The steps in order, each ticked once it is behind the owner; the next one stands out. One step
 * is open at a time.
 */
export function GettingStartedStepList({
  steps,
  className,
}: {
  steps: ShownStep[];
  className?: string;
}) {
  const t = useT();
  const [open, setOpen] = useState<FirstRunStepId | null>(null);
  const next = steps.find((step) => step.done === false)?.id;
  return (
    <ol className={className}>
      {steps.map((step, index) =>
        step.done ? (
          <li key={step.id} className={`${ITEM} text-secondary`}>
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
            <StepAhead
              step={step}
              number={index + 1}
              tone={
                step.id === next
                  ? 'font-medium text-foreground'
                  : step.done === undefined
                    ? 'text-foreground'
                    : 'text-muted'
              }
              open={open === step.id}
              onToggle={() => setOpen((current) => (current === step.id ? null : step.id))}
            />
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

// Shown in the guide's place right after Skip, with an Undo. It stays while it is pointed at or
// focused.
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
        className="flex items-center gap-2 rounded-xl bg-surface-hover px-2.5 py-2 text-[12px] leading-snug text-secondary"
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
 * Skip for a guide, with the note that follows it. A Skip from the keyboard moves focus to Undo,
 * and Undo moves it back.
 */
export function useSkip(noteClassName: string): {
  skipButton: RefObject<HTMLButtonElement>;
  onSkip: (event: MouseEvent<HTMLButtonElement>) => void;
  note: ReactElement | null;
} {
  const { skip, hidden, show } = useFirstRun();
  const [note, setNote] = useState<{ fromKeyboard: boolean } | null>(null);
  const noteGone = useCallback(() => setNote(null), []);
  const skipButton = useRef<HTMLButtonElement>(null);
  const refocusSkip = useRef(false);

  // Brought back from Settings while the note was still up.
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
