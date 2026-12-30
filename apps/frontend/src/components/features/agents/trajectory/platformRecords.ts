// What the platform did, as the step list shows it without a number: a sandbox's setup, as one step
// with its stages, and the milestones an agent reports about itself. They stay out of every count
// of steps, so listing them moves no step's number.

import { translate } from '@/lib/i18n/translate';
import { readableValue } from '../adapt/events';
import { AGENT_START, READY_PHASES } from '../conversation/transcriptStatus';
import { asText } from '@/lib/payload';
import type { RunOutcome } from './runOutcome';
import {
  isStagePhase,
  setupDetail,
  stagesOf,
  type SandboxSetup,
  type SetupStage,
  type SetupState,
} from './sandboxSetup';
import type { StepStatus, TrajectoryStep } from './trajectorySteps';
import { stepName, type StepLabel } from './trajectoryStepText';
import type { AttemptToRead } from './turnSteps';

/** Milestones listed on their own. */
const MILESTONES = new Map<string, StepLabel>([
  ...[...AGENT_START].map((name) => [name, 'agentReady'] as const),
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

interface Setup {
  records: TrajectoryStep[];
  stages: SetupStage[];
  /** The agent took a step after them. */
  acted: boolean;
}

/** The name of an event of the main agent's, or null for any other step. */
function phaseOf({ kind, spans }: TrajectoryStep): string | null {
  const [span] = spans;
  return kind === 'event' && span.kind === 'event' && span.agent === null ? span.name : null;
}

/** The attempt's setup: what it did from its first stage until the agent's first step. */
function setupOf(steps: readonly TrajectoryStep[]): Setup {
  const records: TrajectoryStep[] = [];
  let acted = false;
  for (const step of steps) {
    const isAgents = (step.kind === 'assistant' || step.kind === 'tool') && !step.diagnostic;
    acted = isAgents && records.length > 0;
    if (acted) break;
    if (isStagePhase(phaseOf(step))) records.push(step);
  }
  return { records, stages: stagesOf(records.map(({ spans }) => spans[0])), acted };
}

function stateOf(
  { stages, acted }: Setup,
  { running, outcome, attempt }: AttemptToRead,
  error: string | undefined,
): SetupState {
  if (acted || stages.some(({ phase }) => READY_PHASES.has(phase))) return 'ready';
  if (outcome) return BY_OUTCOME[outcome];
  if (error !== undefined) return 'failed';
  if (running) return 'running';
  return attempt.status === 'finished' ? 'unknown' : 'unfinished';
}

function setupStep(setup: Setup, read: AttemptToRead, steps: TrajectoryStep[]): TrajectoryStep {
  const { records, stages, acted } = setup;
  // The host's count of failed calls (`runOutcome.ts`) is no reason.
  const failure = steps.findLast((step) => phaseOf(step) === 'error' && !step.runOutcome);
  const error = failure && !acted ? readableValue(failure.spans[0].output) : undefined;
  const superseded = steps.find((step) => phaseOf(step) === 'attempt_superseded');
  const state = stateOf(setup, read, error);
  const shown: SandboxSetup = {
    stages,
    claimedAt: read.attempt.started_at,
    state,
    ...(state === 'failed' && error !== undefined ? { reason: error } : {}),
    ...(asText(superseded?.spans[0].data.reason) === 'lease_expired' ? { leaseExpired: true } : {}),
  };
  const own = new Set(records.flatMap(({ spans }) => spans));
  // What the agent reported of itself stays with its own step.
  const { harness: _harness, ...first } = records[0];
  return {
    ...first,
    key: `setup:${first.attemptId}`,
    // With what the platform timed of the startup, which has no step of its own.
    spans: read.attempt.spans.filter((span) => span.kind === 'stage' || own.has(span)),
    actor: 'workspace',
    ...stepName('sandboxSetup'),
    detail: setupDetail((name, vars) => translate('en', name, vars), shown),
    status: STATUS[state],
    truncated: records.some(({ truncated }) => truncated),
    diagnostic: true,
    listed: true,
    setup: shown,
  };
}

/**
 * An attempt's steps with the stages of its setup gathered in one step, put before the first of
 * them, and its milestones listed. A stage keeps its own step, which the list leaves out.
 */
export function withPlatformRecords(
  steps: TrajectoryStep[],
  read: AttemptToRead,
): TrajectoryStep[] {
  const setup = setupOf(steps);
  // An agent announcing itself is no sandbox being set up.
  const isSetup = setup.stages.some(({ phase }) => !AGENT_START.has(phase));
  const gathered = new Set(isSetup ? setup.records : []);
  for (const step of steps) {
    const label = MILESTONES.get(phaseOf(step) ?? '');
    // One that failed is a numbered step already.
    if (label === undefined || !step.diagnostic || gathered.has(step)) continue;
    Object.assign(step, stepName(label), { listed: true });
  }
  if (!isSetup) return steps;
  const at = steps.indexOf(setup.records[0]);
  return [...steps.slice(0, at), setupStep(setup, read, steps), ...steps.slice(at)];
}
