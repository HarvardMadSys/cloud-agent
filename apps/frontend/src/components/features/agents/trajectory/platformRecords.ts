// The platform's own records the step list shows without a number: a sandbox's setup, as one step
// with its stages, and the milestones an agent reports about itself. They stay out of every count
// of steps, so listing them moves no step's number.

import { translate } from '@/lib/i18n/translate';
import { asRecord } from '@/lib/record';

import { AGENT_START, READY_PHASES } from '../conversation/transcriptStatus';
import { asText } from './payload';
import {
  isStagePhase,
  setupDetail,
  stageOf,
  type SandboxSetup,
  type SetupStage,
  type SetupState,
} from './sandboxSetup';
import type { RunOutcome } from './runOutcome';
import type { StepStatus, TrajectoryStep, TurnContext } from './trajectorySteps';
import { stepName, type StepLabel } from './trajectoryStepText';

/** Milestones listed on their own, by phase. */
const MILESTONES = new Map<string, StepLabel>([
  ['result', 'agentFinished'],
  ['shared_tool_errors_observed', 'toolErrorsObserved'],
]);

const STATUS: Record<SetupState, StepStatus> = {
  running: 'waiting',
  ready: 'completed',
  failed: 'failed',
  stopped: 'cancelled',
  unfinished: 'unknown',
  unknown: 'unknown',
};

const BY_OUTCOME: Record<RunOutcome, SetupState> = {
  completed: 'ready',
  failed: 'failed',
  stopped: 'stopped',
  cancelled: 'stopped',
};

/** The phase of a main agent's lifecycle record, or null for any other step. */
function phaseOf(step: TrajectoryStep): string | null {
  const event = step.sourceEvents[0];
  if (step.kind !== 'event' || event?.event_type !== 'lifecycle') return null;
  const payload = asRecord(event.payload);
  if (asText(payload.parent_tool_use_id) || asText(payload.agent_thread_id)) return null;
  return asText(payload.phase);
}

interface SetupRecords {
  records: TrajectoryStep[];
  /** What the platform timed of the attempt's startup, from its claim on. */
  timed: TrajectoryStep[];
  stages: SetupStage[];
  /** The agent took a step after them. */
  acted: boolean;
  /** What the attempt's last error record before then says. */
  error?: string;
  /** The record that the platform ended the attempt, and why. */
  superseded?: { reason: string };
}

function setupState(setup: SetupRecords, context: TurnContext): SetupState {
  const { records, stages, acted, error, superseded } = setup;
  if (acted || stages.some((stage) => READY_PHASES.has(stage.phase))) return 'ready';
  const { jobId, attemptId } = records[0];
  const outcome = context.attemptOutcome?.(jobId, attemptId) ?? null;
  if (outcome) return BY_OUTCOME[outcome];
  if (error !== undefined) return 'failed';
  if (superseded) return 'unfinished';
  if (context.isAttemptActive(jobId, attemptId)) return 'running';
  return context.attemptReplaced?.(jobId, attemptId) ? 'unfinished' : 'unknown';
}

/** What a record that is no stage says about the end of the attempt's setup. */
function readEnd(setup: SetupRecords, step: TrajectoryStep): void {
  const event = step.sourceEvents[0];
  const payload = asRecord(event?.payload);
  if (event?.event_type === 'attempt_superseded') {
    setup.superseded = { reason: asText(payload.reason) };
  }
  // The host's count of failed calls (`runOutcome.ts`) is no reason.
  if (setup.acted || event?.event_type !== 'error' || step.runOutcome) return;
  setup.error = asText(payload.detail || payload.text);
}

function setupStep(setup: SetupRecords, context: TurnContext): TrajectoryStep {
  const { records, timed, stages } = setup;
  // What the agent reported of itself stays with its own record.
  const { harness: _harness, ...first } = records[0];
  const state = setupState(setup, context);
  const read: SandboxSetup = {
    stages,
    state,
    ...(state === 'failed' && setup.error !== undefined ? { reason: setup.error } : {}),
    ...(setup.superseded?.reason === 'lease_expired' ? { leaseExpired: true } : {}),
  };
  return {
    ...first,
    key: `setup:${first.jobId}:${first.attemptId}`,
    sourceEvents: [...timed, ...records]
      .flatMap((record) => record.sourceEvents)
      .sort((left, right) => left.id - right.id),
    actor: 'workspace',
    ...stepName('sandboxSetup'),
    detail: setupDetail((name, vars) => translate('en', name, vars), read),
    isError: state === 'failed',
    status: STATUS[state],
    truncated: records.some((record) => record.truncated),
    diagnostic: true,
    listed: true,
    setup: read,
  };
}

function list(step: TrajectoryStep, label: StepLabel): void {
  // A record of a failure is a numbered step already.
  if (step.diagnostic) Object.assign(step, stepName(label), { listed: true });
}

const attemptOf = (step: TrajectoryStep) => JSON.stringify([step.jobId, step.attemptId]);

/**
 * The stages of each attempt's startup. The first of them come before its setup's first record,
 * and they alone are no setup.
 */
function readTimed(steps: TrajectoryStep[]): Map<string, TrajectoryStep[]> {
  const timed = steps.filter((step) => step.sourceEvents[0]?.event_type === 'stage');
  const byAttempt = new Map<string, TrajectoryStep[]>();
  for (const step of timed) {
    const scope = attemptOf(step);
    byAttempt.set(scope, [...(byAttempt.get(scope) ?? []), step]);
  }
  return byAttempt;
}

/**
 * Each attempt's setup records, from its first until the agent's first step. The records that are
 * no part of a setup and belong in the list are listed here.
 */
function readSetups(steps: TrajectoryStep[]): SetupRecords[] {
  const setups = new Map<string, SetupRecords>();
  const timedOf = readTimed(steps);
  for (const step of steps) {
    const scope = attemptOf(step);
    const setup = setups.get(scope);
    const phase = phaseOf(step);
    if (phase === null) {
      const agents = step.kind === 'assistant' || step.kind === 'tool';
      if (setup && agents && !step.diagnostic) setup.acted = true;
      if (setup) readEnd(setup, step);
    } else if (isStagePhase(phase) && !setup?.acted) {
      const timed = timedOf.get(scope) ?? [];
      const group = setup ?? { records: [], timed, stages: [], acted: false };
      group.records.push(step);
      group.stages.push(stageOf(step, phase));
      setups.set(scope, group);
    } else {
      const label = AGENT_START.has(phase) ? 'agentReady' : MILESTONES.get(phase);
      if (label) list(step, label);
    }
  }
  return [...setups.values()];
}

/**
 * The steps with each attempt's setup stages gathered in one step, put before the first of them,
 * and its milestones listed. A stage's own record keeps its step, which the list leaves out.
 */
export function withPlatformRecords(
  steps: TrajectoryStep[],
  context: TurnContext,
): TrajectoryStep[] {
  const before = new Map<TrajectoryStep, TrajectoryStep>();
  for (const setup of readSetups(steps)) {
    // An agent announcing itself is no sandbox being set up.
    if (setup.stages.every((stage) => AGENT_START.has(stage.phase))) {
      for (const record of setup.records) list(record, 'agentReady');
    } else before.set(setup.records[0], setupStep(setup, context));
  }
  if (before.size === 0) return steps;
  return steps.flatMap((step) => {
    const setup = before.get(step);
    return setup ? [setup, step] : [step];
  });
}
