// A sandbox's setup as the Trajectory reads it: every stage the platform recorded, how far it got,
// and how long it took.

import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { asRecord } from '@/lib/record';
import type { ToldSpan } from '@/lib/api/agents/spans';
import { endOf } from '@/lib/trajectory/spans';

import { AGENT_START, setupSpans, type SetupSpans } from '../conversation/transcriptStatus';
import { asText } from '@/lib/payload';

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
  /** When a host claimed the turn for the attempt, where the time of its setup begins. */
  claimedAt: string | null;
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

function stageOf(span: ToldSpan): SetupStage[] {
  const { name: phase, data, started_at: at } = span;
  if (!isStagePhase(phase)) return [];
  const ran = typeof data.ran === 'boolean' ? { ran: data.ran } : {};
  return [{ phase, label: stageLabel(phase, data), at, ...ran, scripts: scriptsOf(data) }];
}

/**
 * The stages that the spans of a setup tell of, in order. The end of the workspace's preparation is
 * a stage of its own: it stands before those that are known to be later, and before the agent's
 * start unless that is known to be earlier.
 */
export function stagesOf(spans: readonly ToldSpan[]): SetupStage[] {
  const stages = spans.flatMap(stageOf);
  for (const span of spans) {
    if (span.name !== 'workspace_preparing' || span.state !== 'done') continue;
    const at = endOf(span);
    const next = stages.findIndex((stage) => {
      const later = Date.parse(stage.at ?? '') - Date.parse(at ?? '');
      return later > 0 || (AGENT_START.has(stage.phase) && !(later < 0));
    });
    const place = next < 0 ? stages.length : next;
    const phase = 'workspace_ready';
    stages.splice(place, 0, { phase, label: STAGE_LABEL[phase], at, scripts: [] });
  }
  return stages;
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
 * Each stage's time after the host claimed the run, or after the first stage where no claim is
 * known, and the time since the stage before it. Null where the records do not say.
 */
export function stageTimes({
  stages,
  claimedAt,
}: SandboxSetup): { offsetMs: number | null; tookMs: number | null }[] {
  const since = (from: number, at: number) => (at >= from ? at - from : null);
  const recorded = stages.map((stage) => Date.parse(stage.at ?? ''));
  const claimed = Date.parse(claimedAt ?? '');
  const start = Number.isFinite(claimed) ? claimed : recorded[0];
  return recorded.map((at, index) => ({
    offsetMs: since(start, at),
    tookMs: since(index === 0 ? claimed : recorded[index - 1], at),
  }));
}

/** How long the setup took, by the clock Chat's setup row uses. */
export function stageSpans({ stages, claimedAt }: SandboxSetup): SetupSpans {
  const phases = stages.map(({ phase, at }) => ({
    kind: 'lifecycle' as const,
    text: phase as string,
    ...(at ? { at } : {}),
  }));
  const claimed = Date.parse(claimedAt ?? '');
  return setupSpans(phases, Number.isFinite(claimed) ? claimed : null);
}
