'use client';

// The transcript's rows about the run rather than the agent's work. Each status that changes is
// one row that changes in place.

import { useState, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import { useNow } from '@/lib/useNow';
import { lifecyclePhaseLabel } from '../adapt/events';
import { useClaimedAt } from '../job-detail/claimedAt';
import { runClock } from '../runState';
import { useChanged } from './useArrivals';
import type { AgentEvent } from '../types';
import {
  lifecycleNeedsAttention,
  setupSpans,
  type LifecycleEvent,
  type SetupSpans,
  type SetupState,
} from './transcriptStatus';

type ModelRetryEvent = Extract<AgentEvent, { kind: 'model_retry' }>;

// What milestones mean, shown on the first turn of the owner's first conversation only.
const FIRST_RUN_CAPTIONS: Partial<Record<string, TranslationKey>> = {
  started: 'firstRun.started',
  workspace_preparing: 'firstRun.preparing',
  checked_out: 'firstRun.checkedOut',
  workspace_created: 'firstRun.workspaceCreated',
};

const ROW = 'flex items-center gap-2.5 text-[13px] text-secondary';

/**
 * A tick for a milestone, a cross for one that needs attention, a turning ring for one under way,
 * or a dot for a note that claims no success.
 */
function StatusMark({ mark }: { mark: 'done' | 'attention' | 'working' | 'note' }) {
  // The mark that takes a turning ring's place fades in. One the row was
  // first drawn with is simply there.
  const replaced = useChanged(mark);
  return (
    <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-gray-100 text-gray-500 dark:bg-white/5 dark:text-gray-400">
      <svg
        key={mark}
        aria-hidden="true"
        className={`h-3 w-3 ${
          mark === 'working'
            ? 'animate-spin motion-reduce:animate-none'
            : replaced
              ? 'ui-enter'
              : ''
        }`}
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2.5}
      >
        {mark === 'working' ? (
          <path strokeLinecap="round" d="M12 4a8 8 0 0 1 8 8" />
        ) : mark === 'note' ? (
          <circle cx="12" cy="12" r="2.5" fill="currentColor" stroke="none" />
        ) : (
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d={mark === 'attention' ? 'm7 7 10 10M7 17 17 7' : 'm6 12 4 4 8-9'}
          />
        )}
      </svg>
    </span>
  );
}

/** First-run captions under a row, kept inside the row's anchor. */
function Captioned({
  blockKey,
  captions,
  children,
}: {
  blockKey?: string;
  captions: string[];
  children: ReactNode;
}) {
  return (
    <div data-block-key={blockKey} className="relative pb-2">
      {children}
      {captions.map((caption) => (
        <p key={caption} className="ml-[26px] mt-0.5 text-xs leading-relaxed text-secondary">
          {caption}
        </p>
      ))}
    </div>
  );
}

export function LifecycleRow({
  text,
  blockKey,
  firstRun = false,
  diagnostic = false,
  diagnosticReasons,
  detailed = false,
}: {
  text: string;
  blockKey?: string;
  firstRun?: boolean;
  /** Bookkeeping shown as it was recorded (the Detailed view lists these). */
  diagnostic?: boolean;
  /** Diagnostic reasons recorded with this row's error, such as `[ede_diagnostic]`. */
  diagnosticReasons?: string;
  detailed?: boolean;
}) {
  const t = useT();
  const { text: label, milestone } = lifecyclePhaseLabel(text);

  if (detailed && diagnosticReasons) {
    return (
      <div data-block-key={blockKey}>
        <LifecycleRow text={text} firstRun={firstRun} diagnostic={diagnostic} />
        <LifecycleRow text={diagnosticReasons} diagnostic />
      </div>
    );
  }

  // A phase this build does not recognise is a diagnostic, not an achievement.
  if (!milestone || diagnostic) {
    return (
      <div
        data-block-key={blockKey}
        className="flex items-center gap-2.5 py-1 text-xs text-secondary"
      >
        <span className="h-1 w-1 shrink-0 rounded-full bg-gray-300 dark:bg-gray-600" />
        <span className="font-mono [overflow-wrap:anywhere]">{diagnostic ? text : label}</span>
      </div>
    );
  }

  const caption = firstRun ? FIRST_RUN_CAPTIONS[text.trim().toLowerCase()] : undefined;
  const row = (
    <div data-block-key={caption ? undefined : blockKey} className={`${ROW} py-2`}>
      <StatusMark mark={lifecycleNeedsAttention(text) ? 'attention' : 'done'} />
      <span>{label}</span>
    </div>
  );
  if (!caption) return row;
  return (
    <Captioned blockKey={blockKey} captions={[t(caption)]}>
      {row}
    </Captioned>
  );
}

/**
 * The seconds since the run was claimed, as the header's pill counts them, or since the setup's
 * first milestone while no claim is known.
 */
function SetupClock({ claimedAt, milestone }: { claimedAt?: number | null; milestone?: string }) {
  const [observedAt] = useState(() => Date.now());
  const now = useNow(true);
  const recorded = Date.parse(milestone ?? '');
  const from = claimedAt ?? (Number.isFinite(recorded) ? recorded : observedAt);
  return (
    <span role="timer" aria-live="off" className="tabular-nums text-muted">
      {runClock(now - from)}
    </span>
  );
}

/**
 * How long the sandbox took, over the time the clock counted. The preparation of the workspace
 * alone, which leaves out starting the container, goes by its own name.
 */
function SetupTook({ whole, workspace }: SetupSpans) {
  const t = useT();
  const took = whole ?? workspace;
  if (took === undefined || took < 1000) return null;
  const duration = formatDuration(took)!;
  return (
    <span className="tabular-nums text-muted">
      {whole === undefined ? t('runStatus.workspaceTook', { duration }) : duration}
    </span>
  );
}

function setupParts({ container, workspace }: SetupSpans, t: Translator): string | undefined {
  const parts = [formatDuration(container), formatDuration(workspace)];
  if (parts[1] === null) return undefined;
  return parts[0] === null
    ? t('runStatus.setupWorkspace', { workspace: parts[1] })
    : t('runStatus.setupParts', { container: parts[0], workspace: parts[1] });
}

function firstRunCaptions(phases: LifecycleEvent[], t: Translator): string[] {
  return phases.flatMap(({ text }) => {
    const caption = FIRST_RUN_CAPTIONS[text];
    return caption ? [t(caption)] : [];
  });
}

/**
 * A sandbox's setup milestones as one row. Each milestone keeps its reading anchor, laid over the
 * row.
 */
export function SandboxSetupRow({
  phases,
  state,
  jobId,
  startedAt,
  firstRun = false,
}: {
  phases: { event: LifecycleEvent; blockKey: string }[];
  state: SetupState;
  jobId: string;
  /** When the turn's newest run started, as its row says. */
  startedAt?: string | null;
  firstRun?: boolean;
}) {
  const t = useT();
  const events = phases.map(({ event }) => event);
  const running = state === 'running';
  const milestone = events[0]?.at ?? undefined;
  const claimedAt = useClaimedAt(jobId, startedAt, milestone);
  const spans = setupSpans(events, claimedAt);
  const captions = firstRun ? firstRunCaptions(events, t) : [];
  return (
    <Captioned blockKey={phases[0]?.blockKey} captions={captions}>
      {phases.slice(1).map(({ blockKey }) => (
        <span
          key={blockKey}
          data-block-key={blockKey}
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
        />
      ))}
      <div className={`${ROW} pt-2`} title={running ? undefined : setupParts(spans, t)}>
        <StatusMark mark={running ? 'working' : 'done'} />
        <span>{t(running ? 'runStatus.settingUp' : 'runStatus.sandboxReady')}</span>
        {running ? <SetupClock {...{ claimedAt, milestone }} /> : null}
        {/* Not a figure that its own read is about to replace. */}
        {running || claimedAt === null ? null : <SetupTook {...spans} />}
      </div>
    </Captioned>
  );
}

/** "(6 of 15)" or "(6)": the retry's number and, when the CLI said, its limit. */
function retryProgress(event: ModelRetryEvent, t: Translator): string | undefined {
  if (event.attempt === undefined) return undefined;
  return event.maxRetries === undefined
    ? t('runStatus.retryNumber', { attempt: event.attempt })
    : t('runStatus.retryOf', { attempt: event.attempt, limit: event.maxRetries });
}

/** Whole seconds until the next try, from the notice's time and the delay it gave. */
function secondsToNextTry(event: ModelRetryEvent, now: number, observedAt: number): number {
  if (event.delayMs === undefined) return 0;
  const recordedAt = Date.parse(event.at ?? '');
  const deadline = (Number.isFinite(recordedAt) ? recordedAt : observedAt) + event.delayMs;
  // A clock behind the server's cannot make the wait longer than the CLI said.
  return Math.max(0, Math.min(Math.ceil((deadline - now) / 1000), Math.ceil(event.delayMs / 1000)));
}

function liveRetryText(event: ModelRetryEvent, seconds: number, t: Translator): string {
  const progress = retryProgress(event, t);
  if (seconds > 0) {
    return progress
      ? t('runStatus.retryingIn', { progress, seconds })
      : t('runStatus.retryingInPlain', { seconds });
  }
  return progress ? t('runStatus.retryingNow', { progress }) : t('runStatus.retryingNowPlain');
}

/** Drawn anew for each notice, so one without a recorded time counts down from when it arrived. */
function RetryNotice({ event, live }: { event: ModelRetryEvent; live: boolean }) {
  const t = useT();
  const [observedAt] = useState(() => Date.now());
  const now = useNow(live);
  const retries = event.attempt ?? event.notices ?? 1;
  const reason = live
    ? t(event.unavailable ? 'runStatus.providerUnavailable' : 'runStatus.providerBusy')
    : t(event.unavailable ? 'runStatus.providerWasUnavailable' : 'runStatus.providerWasBusy');
  const outcome = live
    ? liveRetryText(event, secondsToNextTry(event, now, observedAt), t)
    : t(retries === 1 ? 'runStatus.retried.one' : 'runStatus.retried.other', { count: retries });
  return (
    <>
      <StatusMark mark={live ? 'working' : 'note'} />
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {t('runStatus.retryLine', { reason, outcome })}
      </span>
    </>
  );
}

export function ModelRetryRow({
  event,
  blockKey,
  live = false,
}: {
  event: ModelRetryEvent;
  blockKey?: string;
  /** The newest row of the running turn: the retries are still going on. */
  live?: boolean;
}) {
  return (
    <div data-block-key={blockKey} className={`${ROW} py-2`}>
      <RetryNotice key={event.notices ?? 1} event={event} live={live} />
    </div>
  );
}
