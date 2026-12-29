// A sandbox's setup as the Trajectory reads it: every stage the platform recorded, how far it got,
// and how long it took.

import type { AgentJobApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { asRecord } from '@/lib/record';
import { endOf, type ToldSpan } from '@/lib/trajectory/spans';

import { setupSpans, type SetupSpans } from '../conversation/transcriptStatus';
import type { AgentJob } from '../types';
import { asText } from './payload';

const STAGE_LABEL = {
  started: 'trajectory.setup.started',
  workspace_preparing: 'trajectory.setup.preparing',
  initial_archive: 'trajectory.setup.archive',
  base_imported: 'trajectory.setup.baseImported',
  uploads_imported: 'trajectory.setup.uploads',
  checked_out: 'trajectory.setup.checkedOut',
  workspace_reused: 'trajectory.setup.reused',
  workspace_created: 'trajectory.setup.created',
  setup: 'trajectory.setup.script',
  environment_prepared: 'trajectory.setup.environment',
  workspace_ready: 'trajectory.setup.ready',
  init: 'trajectory.setup.agentReady',
} as const satisfies Record<string, TranslationKey>;

export type StagePhase = keyof typeof STAGE_LABEL;

/** One of the task environment's scripts, as the host recorded it. */
export interface SetupScript {
  phase: string;
  state: string;
  durationMs: number | null;
  detail: string;
}

export interface SetupStage {
  phase: StagePhase;
  label: TranslationKey;
  at: string | null;
  /** A setup script's record says whether it ran. */
  ran?: boolean;
  scripts: SetupScript[];
}

/**
 * `unfinished`: the attempt ended or was replaced before the sandbox was ready, and nothing says
 * that it failed. `unknown`: the records do not say how it ended.
 */
export type SetupState = 'running' | 'ready' | 'failed' | 'stopped' | 'unfinished' | 'unknown';

export interface SandboxSetup {
  stages: SetupStage[];
  state: SetupState;
  /** Why it failed, as the attempt's own error record says. No stage records its own failure. */
  reason?: string;
  /** The platform ended the attempt because its host stopped renewing the lease. */
  leaseExpired?: boolean;
}

export function isStagePhase(phase: string | null | undefined): phase is StagePhase {
  return phase != null && Object.hasOwn(STAGE_LABEL, phase);
}

function stageLabel(phase: StagePhase, data: ToldSpan['data']): TranslationKey {
  if (phase !== 'checked_out') return STAGE_LABEL[phase];
  if (data.reused === true) return STAGE_LABEL.workspace_reused;
  return data.temporary === true ? STAGE_LABEL.workspace_created : STAGE_LABEL.checked_out;
}

function scriptsOf({ steps }: ToldSpan['data']): SetupScript[] {
  if (!Array.isArray(steps)) return [];
  return steps.map(asRecord).flatMap((script) => {
    const phase = asText(script.phase);
    if (!phase) return [];
    const seconds = script.duration_seconds;
    return [
      {
        phase,
        state: asText(script.state),
        // A script that was skipped, or was installed already, records no time or none spent.
        durationMs: typeof seconds === 'number' && script.ran !== false ? seconds * 1000 : null,
        detail: asText(script.detail),
      },
    ];
  });
}

/** What a span says of a setup: one stage, or two where it is the workspace's preparation. */
export function stagesOf(span: ToldSpan, phase: StagePhase): SetupStage[] {
  const { data, started_at: at } = span;
  const stage: SetupStage = {
    phase,
    label: stageLabel(phase, data),
    at,
    ...(typeof data.ran === 'boolean' ? { ran: data.ran } : {}),
    scripts: scriptsOf(data),
  };
  if (phase !== 'workspace_preparing' || span.state !== 'done') return [stage];
  const ready = { phase: 'workspace_ready', label: STAGE_LABEL.workspace_ready } as const;
  return [stage, { ...ready, at: endOf(span), scripts: [] }];
}

/** What a setup's line says before the last stage it recorded, unless it is ready. */
const LINE = {
  failed: 'trajectory.setup.failedAfter',
  stopped: 'trajectory.setup.stoppedAfter',
  unfinished: 'trajectory.setup.unfinishedAfter',
  unknown: 'trajectory.setup.lastStage',
} as const satisfies Partial<Record<SetupState, TranslationKey>>;

/** A setup's line: how many stages it had, or how far it got. */
export function setupDetail(t: Translator, setup: SandboxSetup): string {
  const { stages, state } = setup;
  if (state === 'ready') {
    const one = stages.length === 1;
    return t(one ? 'trajectory.setup.stages.one' : 'trajectory.setup.stages.other', {
      count: stages.length,
    });
  }
  const stage = t(stages[stages.length - 1].label);
  return state === 'running' ? stage : t(LINE[state], { stage });
}

/** Each stage's name, for the search. */
export function setupWords(t: Translator, { stages }: SandboxSetup): string {
  return stages.map((stage) => t(stage.label)).join(' ');
}

/**
 * Each stage's time after the host claimed the run, or after the first stage while no claim is
 * known, and the time since the stage before it. Null where the records do not say.
 */
export function stageTimes(
  { stages }: SandboxSetup,
  claimedAt: number | null | undefined,
): { offsetMs: number | null; tookMs: number | null }[] {
  const since = (from: number, at: number) => (at >= from ? at - from : null);
  const recorded = stages.map((stage) => Date.parse(stage.at ?? ''));
  const start = claimedAt ?? recorded[0];
  return recorded.map((at, index) => ({
    offsetMs: since(start, at),
    tookMs: since(index === 0 ? (claimedAt ?? NaN) : recorded[index - 1], at),
  }));
}

/** How long the setup took, by the clock Chat's setup row uses. */
export function stageSpans(
  { stages }: SandboxSetup,
  claimedAt: number | null | undefined,
): SetupSpans {
  const phases = stages.map(({ phase, at }) => ({
    kind: 'lifecycle' as const,
    text: phase as string,
    ...(at ? { at } : {}),
  }));
  return setupSpans(phases, claimedAt);
}

/** When the newest run of turn `jobId` started, as its row says. */
export function runStart(
  jobId: string,
  jobs: readonly AgentJobApi[],
  loaded: AgentJob | undefined,
): string | null | undefined {
  if (loaded?.id === jobId && loaded.startedAt) return loaded.startedAt;
  return jobs.find((job) => job.id === jobId)?.started_at;
}
