// The steps of a conversation, as the Trajectory lists them and its inspector reads them: a prompt,
// a model's answer with the blocks it carried, a call with its result, or something that happened.
// A step is named by its span's place in its attempt's log, which stays when earlier turns are
// read, and never by a row index or its number.

import type { AgentJobApi } from '@/lib/api/agents';
import { sameValue } from '@/lib/record';
import type { AttemptLog, ToldSpan, Trajectory } from '@/lib/api/agents/spans';
import { attemptsOf } from '@/lib/trajectory/trajectory';
import type { StepOutcome } from './runOutcome';
import type { SandboxSetup } from './sandboxSetup';
import type { StepLabel } from './trajectoryStepText';
import { stepsOfTurn } from './turnSteps';

export type StepKind = 'user' | 'assistant' | 'tool' | 'event';

/** The lanes the minimap groups steps into, coarse on purpose. */
export type TrajectoryLane = 'input' | 'model' | 'tools' | 'other';

/** Who or what a step is of, in the vocabulary the reader sees. */
export type StepActor = 'user' | 'assistant' | 'tool' | 'system' | 'runtime' | 'workspace';

/**
 * What is known of how a step came out. `waiting` requires an attempt that goes on. `skipped` is a
 * call whose runtime had nothing to do, which is no failure.
 */
export type StepStatus =
  | 'completed'
  | 'failed'
  | 'skipped'
  | 'waiting'
  | 'cancelled'
  | 'recorded'
  | 'unknown'
  | 'not_recorded';

export interface AssistantBlock {
  type: 'thinking' | 'text';
  text: string;
}

/** What one answer used; null where the runtime did not say it of this answer. */
export interface AssistantUsage {
  outputTokens: number | null;
  reasoningTokens: number | null;
}

export interface ToolResultView {
  text: string;
  isError: boolean;
  exitCode: number | null;
}

export interface StepTiming {
  /** What timed it (`Clock`); null where nothing did. */
  clock: ToldSpan['clock'] | null;
  startedAt: string | null;
  finishedAt: string | null;
  durationMs: number | null;
  /** The time between the call and its result as they were read, where the sandbox timed it too. */
  readMs: number | null;
  /** The work that went on after the call returned, and its end once that is known. */
  background: {
    /** `left`: it still ran when its run ended. */
    status: 'running' | 'left' | 'ended';
    endedAt: string | null;
    durationMs: number | null;
  } | null;
}

export interface HarnessMcpServer {
  name: string;
  status: string | null;
}

/**
 * What a runtime said at init about the harness it started, quoted from the record. Claude Code
 * never puts its system prompt on the wire, so this is not one and is never presented as one.
 */
export interface HarnessInventory {
  runtimeVersion: string | null;
  model: string | null;
  permissionMode: string | null;
  tools: string[];
  /** The platform's bound cut the tool list short. */
  toolsTruncated: boolean;
  mcpServers: HarnessMcpServer[];
}

export interface TrajectoryStep {
  /** `<attempt id>:<span>`, `user:<job id>` or `setup:<attempt id>`. */
  key: string;
  kind: StepKind;
  jobId: string;
  turnNo: number;
  /** 0 for a turn's prompt, as is its number within the turn. */
  attemptId: number;
  attemptNo: number;
  /** Its number within its turn, for display: it changes as steps are added before it. */
  stepNo: number;
  /** What it is made of, its own span first. Empty for a turn's prompt. */
  spans: readonly ToldSpan[];
  lane: TrajectoryLane;
  actor: StepActor;
  label: string;
  /** Set when `label` is a name given here, so a view can translate it. */
  labelKey?: StepLabel;
  detail: string;
  at: string | null;
  status: StepStatus;
  /** Some of its text was cut before it was stored. */
  truncated: boolean;
  timing: StepTiming;
  /** Assistant steps: the runtime's own name of the answer. */
  messageId?: string;
  /** The model is still writing it. */
  streaming?: boolean;
  inputText?: string;
  /**
   * User steps: set on a message sent into the running turn, with the last step the agent took
   * before it, or null for none.
   */
  steer?: { duringStep: number | null };
  /** Assistant steps: the blocks that hold any words. */
  blocks?: AssistantBlock[];
  usage?: AssistantUsage;
  /** Assistant steps: the steps of this answer's calls. */
  toolKeys?: string[];
  toolName?: string;
  /** Tool steps: the MCP server a Codex call went to; Claude names it in `toolName`. */
  mcpServer?: string;
  /** Tool steps: the answer that made the call. */
  parentKey?: string;
  /** The call whose subagent took this step. */
  delegationParentKey?: string;
  /** Tool steps: the steps of the subagent that this call started. */
  delegatedKeys?: string[];
  /** Tool steps: the arguments, where the call has any. */
  payloadValue?: unknown;
  result?: ToolResultView;
  /** Tool steps: what a call without a result has printed so far. */
  outputPreview?: string;
  /** Event steps: what the runtime reported about the harness it started. */
  harness?: HarnessInventory;
  /**
   * Runtime bookkeeping: without a number, excluded from execution counts and the timeline, and
   * from the step list unless it is `listed`.
   */
  diagnostic?: boolean;
  /** A `diagnostic` step the list shows all the same: what the platform did, or a retry. */
  listed?: boolean;
  /** Event steps: the stages of the sandbox's setup, on the step that gathers them. */
  setup?: SandboxSetup;
  /** Event steps: the host's count of an attempt's failed calls, shown as how the run ended. */
  runOutcome?: StepOutcome;
}

/** What a turn's row adds to its trajectory: the prompt, and how the turn stands. */
export type StepTurn = Pick<
  AgentJobApi,
  | 'id'
  | 'turn_no'
  | 'state'
  | 'cancel_requested'
  | 'current_attempt_id'
  | 'task_prompt'
  | 'created_at'
>;

export interface TurnToRead {
  jobId: string;
  turnNo: number;
  attempts: readonly AttemptLog[];
  /** Undefined for a turn whose row was not read. */
  row?: StepTurn;
}

function turnsToRead(trajectory: Trajectory, rows: readonly StepTurn[]): TurnToRead[] {
  const read = new Set(rows.map(({ id }) => id));
  const others = [...trajectory].flatMap(([jobId, attempts]) =>
    read.has(jobId) || attempts.length === 0
      ? []
      : [{ jobId, turnNo: attempts[0].turn_no, attempts }],
  );
  const known = rows.map((row) => ({
    jobId: row.id,
    turnNo: row.turn_no,
    attempts: attemptsOf(trajectory, row.id),
    row,
  }));
  // A turn that waits has a row and no attempt yet.
  return [...others, ...known].sort((left, right) => left.turnNo - right.turnNo);
}

function signatureOf(row: StepTurn | undefined): string {
  if (!row) return '';
  const { state, cancel_requested, current_attempt_id, task_prompt, created_at } = row;
  return JSON.stringify([state, cancel_requested, current_attempt_id, task_prompt, created_at]);
}

/**
 * `steps`, each as the object it was in `before` if it says the same: what a step's row reads and
 * draws is kept with the object, and news of a running turn changes one or two of its steps.
 */
function keepUnchanged(before: TrajectoryStep[], steps: TrajectoryStep[]): TrajectoryStep[] {
  const held = new Map(before.map((step) => [step.key, step]));
  return steps.map((step) => {
    const known = held.get(step.key);
    return known && sameValue(known, step) ? known : step;
  });
}

type StepsReader = (trajectory: Trajectory, rows: readonly StepTurn[]) => TrajectoryStep[];

/** Reads a conversation's steps again and again, each time only of the turns that changed. */
export function createStepsReader(): StepsReader {
  let built = new Map<
    string,
    { attempts: readonly AttemptLog[]; signature: string; steps: TrajectoryStep[] }
  >();
  return (trajectory, rows) => {
    const next: typeof built = new Map();
    for (const turn of turnsToRead(trajectory, rows)) {
      const { jobId, attempts, row } = turn;
      const signature = signatureOf(row);
      const known = built.get(jobId);
      if (known?.attempts === attempts && known.signature === signature) {
        next.set(jobId, known);
      } else {
        const steps = keepUnchanged(known?.steps ?? [], stepsOfTurn(turn));
        next.set(jobId, { attempts, signature, steps });
      }
    }
    built = next;
    return [...next.values()].flatMap(({ steps }) => steps);
  };
}
