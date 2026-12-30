'use client';

import '@/lib/i18n/dictionaries/environment';
import { Disclosure } from '@/components/ui/Disclosure';
import { useT } from '@/components/providers';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import type {
  EnvironmentConfig,
  EnvironmentSnapshotSummary,
  EnvironmentStep,
} from '@/lib/api/environments';
import { Badge } from '@/components/ui/Badge';
import type { StatusTone } from '@/components/ui/StatusText';
import { ErrorText } from '@/components/ui/ErrorText';
import { CodeBox } from '@/components/ui/CodeBox';

const STATES: Record<string, { key: TranslationKey; tone: StatusTone }> = {
  queued: { key: 'environment.state.queued', tone: 'info' },
  starting: { key: 'environment.state.starting', tone: 'info' },
  running: { key: 'environment.state.running', tone: 'info' },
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

export const ACTIVE_STATES = ['queued', 'starting', 'running', 'paused', 'suspended'];

const VARIABLE_COUNTS = {
  held: ['environment.variableCountOne', 'environment.variableCount'],
  import: ['environment.confirmImportOne', 'environment.confirmImport'],
} as const;

/** What an environment or version holds, or, as `import`, the Import button's label. */
export function variableCount(
  t: Translator,
  count: number,
  kind: keyof typeof VARIABLE_COUNTS = 'held',
): string {
  const [one, many] = VARIABLE_COUNTS[kind];
  return t(count === 1 ? one : many, { count });
}

export function TeamBadge({ name }: { name: string }) {
  const t = useT();
  const label = t('environment.teamBadge', { team: name });
  return (
    <Badge>
      <span className="max-w-[14rem] truncate" title={label}>
        {label}
      </span>
    </Badge>
  );
}

/** An unrecognised state is shown as sent. */
export function StateBadge({ state }: { state: string }) {
  const t = useT();
  // Own entries only, here and for phases: `__proto__` must not find Object.prototype's.
  const known = Object.hasOwn(STATES, state) ? STATES[state] : undefined;
  return (
    <Badge dot tone={known?.tone ?? 'neutral'}>
      {known ? t(known.key) : state}
    </Badge>
  );
}

export function usePhaseLabel(): (phase: string) => string {
  const t = useT();
  return (phase) => (Object.hasOwn(PHASES, phase) ? t(PHASES[phase]) : phase);
}

/** What the last test says about the saved version a list row shows. */
export function testStatus(
  environment: EnvironmentConfig,
  globalRevision: number,
): { key: TranslationKey; tone: StatusTone } {
  const test = environment.latest_test;
  if (!test) return { key: 'environment.test.never', tone: 'neutral' };
  if (ACTIVE_STATES.includes(test.state)) return { key: 'environment.test.running', tone: 'info' };
  // A pass for another version, or other global variables, says nothing about this one.
  if (test.revision !== environment.revision || test.global_revision !== globalRevision)
    return { key: 'environment.test.outdated', tone: 'warning' };
  if (test.state === 'succeeded') return { key: 'environment.test.passed', tone: 'success' };
  if (test.state === 'failed') return { key: 'environment.test.failed', tone: 'error' };
  return { key: 'environment.test.cancelled', tone: 'neutral' };
}

export function TestBadge({
  environment,
  globalRevision,
}: {
  environment: EnvironmentConfig;
  globalRevision: number;
}) {
  const t = useT();
  const { key, tone } = testStatus(environment, globalRevision);
  return (
    <Badge dot tone={tone}>
      {t(key)}
    </Badge>
  );
}

/**
 * Whether new tasks of an environment skip its installation. The title says when it was built, or
 * why the build failed. `lang` is the app's language, which writes the date.
 */
export function snapshotStatus(
  snapshot: EnvironmentSnapshotSummary | null | undefined,
  lang: string,
): {
  key: TranslationKey;
  tone: StatusTone;
  title?: string;
} {
  if (!snapshot) return { key: 'environment.snapshot.none', tone: 'neutral' };
  if (snapshot.state === 'ready')
    return {
      key: 'environment.snapshot.ready',
      tone: 'success',
      title: snapshot.ready_at ? new Date(snapshot.ready_at).toLocaleString(lang) : undefined,
    };
  if (snapshot.state === 'failed')
    return {
      key: 'environment.snapshot.failed',
      tone: 'error',
      title: snapshot.detail ?? undefined,
    };
  return { key: 'environment.snapshot.building', tone: 'info' };
}

/**
 * A step that ended well without running: its script is empty, or the installation came from a
 * snapshot or was there before a restore. The host gives a reason only for an installation it kept.
 */
function satisfiedLabel(step: EnvironmentStep): TranslationKey | null {
  if (step.state !== 'succeeded' || step.ran !== false) return null;
  if (step.snapshot_id) return 'environment.fromSnapshot';
  return step.detail ? 'environment.keptAfterRestore' : 'environment.nothingToRun';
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
          <Disclosure
            row
            chevron="end"
            open={step.state === 'failed'}
            summary={
              <>
                <span className="font-medium text-foreground">{phase(step.phase)}</span>
                {satisfiedLabel(step) ? (
                  <Badge dot tone="success">
                    {t(satisfiedLabel(step)!)}
                  </Badge>
                ) : (
                  <StateBadge state={step.state} />
                )}
                <span className="ml-auto flex shrink-0 items-center gap-2 text-xs tabular-nums text-muted">
                  {step.exit_code ? (
                    <span>{t('environment.exitCode', { code: step.exit_code })}</span>
                  ) : null}
                  {step.duration_seconds !== undefined ? (
                    <span>{formatDuration(step.duration_seconds * 1000)}</span>
                  ) : null}
                </span>
              </>
            }
            summaryClassName="text-sm"
            bodyClassName="space-y-2 border-t border-border px-3 py-2"
          >
            {step.detail && !satisfiedLabel(step) ? (
              <ErrorText className="text-xs">{step.detail}</ErrorText>
            ) : null}
            {step.output ? (
              <CodeBox
                label={t('environment.outputOf', { name: phase(step.phase) })}
                className="break-all"
              >
                {step.output}
              </CodeBox>
            ) : (
              <p className="text-xs text-secondary">{t('environment.noOutput')}</p>
            )}
          </Disclosure>
        </li>
      ))}
    </ol>
  );
}
