'use client';

// The transcript's own rows about the run rather than the agent's work: its
// milestones, the sandbox getting ready, the model provider being retried, and
// diagnostics. Each status that changes is one row that changes in place.

import { useEffect, useState, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import { lifecyclePhaseLabel } from '../adapt/events';
import type { AgentEvent } from '../types';
import {
  lifecycleNeedsAttention,
  setupDuration,
  type LifecycleEvent,
  type SetupState,
} from './transcriptStatus';

type ModelRetryEvent = Extract<AgentEvent, { kind: 'model_retry' }>;

// What a first run's milestones mean, said once: on the first turn of the
// owner's first conversation, and never again. The rest need no gloss.
const FIRST_RUN_CAPTIONS: Partial<Record<string, TranslationKey>> = {
  started: 'firstRun.started',
  workspace_preparing: 'firstRun.preparing',
  checked_out: 'firstRun.checkedOut',
  workspace_created: 'firstRun.workspaceCreated',
};

const ROW = 'flex items-center gap-2.5 text-[13px] text-gray-500 dark:text-gray-400';

/** The current time, read again every second while `active`. */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

/**
 * A row's mark: a tick for a milestone, a cross for one that needs attention,
 * a turning ring for one under way, or a dot for a note that claims no success.
 */
function StatusMark({ mark }: { mark: 'done' | 'attention' | 'working' | 'note' }) {
  return (
    <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-gray-100 text-gray-500 dark:bg-white/5 dark:text-gray-400">
      <svg
        aria-hidden="true"
        className={`h-3 w-3 ${mark === 'working' ? 'animate-spin motion-reduce:animate-none' : ''}`}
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
        <p key={caption} className="ml-[26px] mt-0.5 text-xs leading-relaxed text-muted">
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
  /** The Detailed view, which lists `diagnosticReasons` under the row. */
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

  // A phase this build does not recognise is a diagnostic, not an achievement:
  // no tick, muted, and clearly a passthrough of what the runtime said.
  if (!milestone || diagnostic) {
    return (
      <div data-block-key={blockKey} className="flex items-center gap-2.5 py-1 text-xs text-muted">
        <span className="h-1 w-1 shrink-0 rounded-full bg-gray-300 dark:bg-gray-600" />
        <span className="font-mono [overflow-wrap:anywhere]">{diagnostic ? text : label}</span>
      </div>
    );
  }

  const caption = firstRun ? FIRST_RUN_CAPTIONS[text.trim().toLowerCase()] : undefined;
  const row = (
    <div data-block-key={caption ? undefined : blockKey} className={`${ROW} py-2`}>
      <StatusMark mark={lifecycleNeedsAttention(text) ? 'attention' : 'done'} />
      <span className="capitalize">{label}</span>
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
 * The seconds so far while the sandbox is being set up, or how long it took
 * once ready, when that was a second or more.
 */
function SetupTime({ phases, running }: { phases: LifecycleEvent[]; running: boolean }) {
  const [observedAt] = useState(() => Date.now());
  const now = useNow(running);
  if (!running) {
    const took = setupDuration(phases);
    return took !== undefined && took >= 1000 ? (
      <span className="tabular-nums text-muted">{formatDuration(took)}</span>
    ) : null;
  }
  const startedAt = Date.parse(phases[0]?.at ?? '');
  const from = Number.isFinite(startedAt) ? startedAt : observedAt;
  const seconds = Math.max(0, Math.floor((now - from) / 1000));
  return (
    <span role="timer" aria-live="off" className="tabular-nums text-muted">
      {formatDuration(seconds * 1000)}
    </span>
  );
}

/** What the first run's milestones among `phases` mean, in order. */
function firstRunCaptions(phases: LifecycleEvent[], t: Translator): string[] {
  return phases.flatMap(({ text }) => {
    const caption = FIRST_RUN_CAPTIONS[text];
    return caption ? [t(caption)] : [];
  });
}

/**
 * A sandbox's setup milestones as one row: "Setting up sandbox…" with the
 * seconds so far while it runs, then "Sandbox ready" with how long it took.
 * Each milestone keeps its reading anchor, laid over the row.
 */
export function SandboxSetupRow({
  phases,
  state,
  firstRun = false,
}: {
  phases: { event: LifecycleEvent; blockKey: string }[];
  state: SetupState;
  firstRun?: boolean;
}) {
  const t = useT();
  const events = phases.map(({ event }) => event);
  const running = state === 'running';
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
      {/* `Captioned` gives the row its space below. */}
      <div className={`${ROW} pt-2`}>
        <StatusMark mark={running ? 'working' : 'done'} />
        <span>{t(running ? 'runStatus.settingUp' : 'runStatus.sandboxReady')}</span>
        <SetupTime phases={events} running={running} />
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

/**
 * What a retry row says about its latest notice. It is drawn anew for each
 * notice, so a notice without a recorded time counts down from when it arrived.
 */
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

/**
 * A model provider's refusals and the CLI's retries, as one row. While the
 * request is still being retried it says which try is next and when; once
 * anything follows, it says in the past tense how many tries it took.
 */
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
