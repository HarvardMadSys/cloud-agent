'use client';

import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import { DISCLOSURE_SUMMARY, DisclosureChevron } from '@/components/ui/DisclosureChevron';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import type {
  EnvironmentConfig,
  EnvironmentSnapshotSummary,
  EnvironmentStep,
} from '@/lib/api/environments';
import { ErrorText } from '@/components/ui/ErrorText';

// One vocabulary for every state an environment surface shows. Tests, setup
// steps and actions report overlapping lowercase states from the server; the
// reader should see the same words and colours for the same state wherever it
// appears, and never the raw API value.

type Tone = 'success' | 'error' | 'progress' | 'neutral' | 'warning';

const STATES: Record<string, { key: TranslationKey; tone: Tone }> = {
  queued: { key: 'environment.state.queued', tone: 'progress' },
  starting: { key: 'environment.state.starting', tone: 'progress' },
  running: { key: 'environment.state.running', tone: 'progress' },
  paused: { key: 'environment.state.paused', tone: 'neutral' },
  suspended: { key: 'environment.state.suspended', tone: 'neutral' },
  succeeded: { key: 'environment.state.succeeded', tone: 'success' },
  failed: { key: 'environment.state.failed', tone: 'error' },
  skipped: { key: 'environment.state.skipped', tone: 'warning' },
  cancelled: { key: 'environment.state.cancelled', tone: 'neutral' },
  stopped: { key: 'environment.state.stopped', tone: 'neutral' },
  closed: { key: 'environment.state.closed', tone: 'neutral' },
  unknown: { key: 'environment.state.unknown', tone: 'warning' },
};

const PHASES: Record<string, TranslationKey> = {
  setup: 'environment.phase.setup',
  update: 'environment.phase.update',
  start: 'environment.phase.start',
  verify: 'environment.phase.verify',
};

const TONES: Record<Tone, string> = {
  success: 'bg-status-success/10 text-status-success',
  error: 'bg-status-error/10 text-status-error',
  progress: 'bg-status-info/10 text-status-info',
  warning: 'bg-status-warning/10 text-status-warning',
  neutral: 'bg-surface-muted text-muted',
};

export const ACTIVE_STATES = ['queued', 'starting', 'running', 'paused', 'suspended'];

const VARIABLE_COUNTS = {
  held: ['environment.variableCountOne', 'environment.variableCount'],
  import: ['environment.confirmImportOne', 'environment.confirmImport'],
} as const;

/**
 * A number of variables, "1 variable" or "3 variables": what an environment or
 * version holds, or, as `import`, the Import button's "Import 1 variable".
 */
export function variableCount(
  t: Translator,
  count: number,
  kind: keyof typeof VARIABLE_COUNTS = 'held',
): string {
  const [one, many] = VARIABLE_COUNTS[kind];
  return t(count === 1 ? one : many, { count });
}

/** A state carries a dot; a plain label such as Default does not. */
export function Badge({
  tone,
  dot = true,
  children,
}: {
  tone: Tone;
  dot?: boolean;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${TONES[tone]}`}
    >
      {dot ? <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current" /> : null}
      {children}
    </span>
  );
}

/** Marks a team's shared environment, naming the team. */
export function TeamBadge({ name }: { name: string }) {
  const t = useT();
  const label = t('environment.teamBadge', { team: name });
  return (
    <Badge tone="neutral" dot={false}>
      <span className="max-w-[14rem] truncate" title={label}>
        {label}
      </span>
    </Badge>
  );
}

/** A server state as a coloured label; an unrecognised state is shown as sent. */
export function StateBadge({ state }: { state: string }) {
  const t = useT();
  // Own entries only, here and for phases: `__proto__` must not find
  // Object.prototype's.
  const known = Object.hasOwn(STATES, state) ? STATES[state] : undefined;
  return <Badge tone={known?.tone ?? 'neutral'}>{known ? t(known.key) : state}</Badge>;
}

export function usePhaseLabel(): (phase: string) => string {
  const t = useT();
  return (phase) => (Object.hasOwn(PHASES, phase) ? t(PHASES[phase]) : phase);
}

/**
 * What the last test says about the saved version a list row shows, as a
 * sentence and its tone.
 */
export function testStatus(
  environment: EnvironmentConfig,
  globalRevision: number,
): { key: TranslationKey; tone: Tone } {
  const test = environment.latest_test;
  if (!test) return { key: 'environment.test.never', tone: 'neutral' };
  if (ACTIVE_STATES.includes(test.state))
    return { key: 'environment.test.running', tone: 'progress' };
  // A pass for another version, or another set of global variables, says
  // nothing about this one.
  if (test.revision !== environment.revision || test.global_revision !== globalRevision)
    return { key: 'environment.test.outdated', tone: 'warning' };
  if (test.state === 'succeeded') return { key: 'environment.test.passed', tone: 'success' };
  if (test.state === 'failed') return { key: 'environment.test.failed', tone: 'error' };
  return { key: 'environment.test.cancelled', tone: 'neutral' };
}

/** `testStatus` as a coloured label. */
export function TestBadge({
  environment,
  globalRevision,
}: {
  environment: EnvironmentConfig;
  globalRevision: number;
}) {
  const t = useT();
  const { key, tone } = testStatus(environment, globalRevision);
  return <Badge tone={tone}>{t(key)}</Badge>;
}

/**
 * Whether new tasks of an environment skip its installation, as a sentence,
 * its tone, and what a pointer held over it adds: when it was built, or why
 * the build failed.
 */
export function snapshotStatus(snapshot?: EnvironmentSnapshotSummary | null): {
  key: TranslationKey;
  tone: Tone;
  title?: string;
} {
  if (!snapshot) return { key: 'environment.snapshot.none', tone: 'neutral' };
  if (snapshot.state === 'ready')
    return {
      key: 'environment.snapshot.ready',
      tone: 'success',
      title: snapshot.ready_at ? new Date(snapshot.ready_at).toLocaleString() : undefined,
    };
  if (snapshot.state === 'failed')
    return {
      key: 'environment.snapshot.failed',
      tone: 'error',
      title: snapshot.detail ?? undefined,
    };
  return { key: 'environment.snapshot.building', tone: 'progress' };
}

/** `snapshotStatus` as a coloured label. */
export function SnapshotBadge({ snapshot }: { snapshot?: EnvironmentSnapshotSummary | null }) {
  const t = useT();
  const { key, tone, title } = snapshotStatus(snapshot);
  const badge = <Badge tone={tone}>{t(key)}</Badge>;
  return snapshot?.state === 'ready' || snapshot?.state === 'failed' ? (
    <span title={title}>{badge}</span>
  ) : (
    badge
  );
}

/** A step satisfied without running: installed from a snapshot, or before a restore. */
function satisfiedLabel(step: EnvironmentStep): TranslationKey | null {
  if (step.state !== 'succeeded' || step.ran !== false || step.phase !== 'setup') return null;
  return step.snapshot_id ? 'environment.fromSnapshot' : 'environment.keptAfterRestore';
}

function formatDuration(seconds: number): string {
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}m ${whole % 60}s`;
}

/** Install, start and verify steps, with a failed step's output already open. */
export function EnvironmentSteps({ steps }: { steps: EnvironmentStep[] }) {
  const t = useT();
  const phase = usePhaseLabel();
  if (!steps.length) return null;
  return (
    <ol className="divide-y divide-border overflow-hidden rounded-lg border border-border">
      {steps.map((step, index) => (
        <li key={`${step.phase}-${index}`} className="bg-surface">
          <details open={step.state === 'failed'}>
            <summary
              className={`${DISCLOSURE_SUMMARY} gap-2 px-3 py-2 text-sm hover:bg-surface-hover`}
            >
              <span className="font-medium text-foreground">{phase(step.phase)}</span>
              {satisfiedLabel(step) ? (
                <Badge tone="success">{t(satisfiedLabel(step)!)}</Badge>
              ) : (
                <StateBadge state={step.state} />
              )}
              <span className="ml-auto flex shrink-0 items-center gap-2 text-xs tabular-nums text-muted">
                {step.exit_code !== undefined && step.exit_code !== null && step.exit_code !== 0 ? (
                  <span>{t('environment.exitCode', { code: step.exit_code })}</span>
                ) : null}
                {step.duration_seconds !== undefined ? (
                  <span>{formatDuration(step.duration_seconds)}</span>
                ) : null}
                <DisclosureChevron />
              </span>
            </summary>
            <div className="space-y-2 border-t border-border px-3 py-2">
              {step.detail && !satisfiedLabel(step) ? (
                <ErrorText className="text-xs">{step.detail}</ErrorText>
              ) : null}
              {step.output ? (
                <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-md bg-surface-muted p-2 font-mono text-xs text-foreground">
                  {step.output}
                </pre>
              ) : (
                <p className="text-xs text-secondary">{t('environment.noOutput')}</p>
              )}
            </div>
          </details>
        </li>
      ))}
    </ol>
  );
}
