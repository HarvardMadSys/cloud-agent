// The steps of one turn, made of its spans.

import { callDuration, endOf, type AttemptLog, type ToldSpan } from '@/lib/trajectory/spans';
import { isOver } from '@/lib/trajectory/trajectory';
import { readableValue } from '../adapt/events';
import { spanIdOf } from '../adapt/turnRows';
import { eventFields } from './eventStep';
import { withPlatformRecords } from './platformRecords';
import { runOutcomeOf, type RunOutcome } from './runOutcome';
import { preview } from './stepLine';
import type {
  AssistantBlock,
  StepStatus,
  StepTiming,
  ToolResultView,
  TrajectoryStep,
  TurnToRead,
} from './trajectorySteps';
import { stepName } from './trajectoryStepText';

const UNTIMED: StepTiming = {
  clock: null,
  startedAt: null,
  finishedAt: null,
  durationMs: null,
  readMs: null,
};

/** How an attempt stands, and where its steps are. */
export interface AttemptToRead {
  attempt: AttemptLog;
  running: boolean;
  /** How the turn ended, for the attempt that its row names. */
  outcome: RunOutcome | null;
}

type StepBase = Pick<
  TrajectoryStep,
  | 'key'
  | 'jobId'
  | 'turnNo'
  | 'attemptId'
  | 'attemptNo'
  | 'stepNo'
  | 'spans'
  | 'at'
  | 'truncated'
  | 'timing'
>;

function baseOf({ attempt }: AttemptToRead, span: ToldSpan): StepBase {
  return {
    key: spanIdOf(attempt, span.no),
    jobId: attempt.job_id,
    turnNo: attempt.turn_no,
    attemptId: attempt.attempt_id,
    attemptNo: attempt.attempt_no,
    stepNo: 0,
    spans: [span],
    at: span.started_at,
    truncated: span.facts.input_truncated === true || span.facts.output_truncated === true,
    timing: UNTIMED,
  };
}

function promptStep(jobId: string, turnNo: number, text: string, at: string | null) {
  return {
    key: `user:${jobId}`,
    kind: 'user',
    jobId,
    turnNo,
    attemptId: 0,
    attemptNo: 0,
    stepNo: 0,
    spans: [],
    lane: 'input',
    actor: 'user',
    ...stepName('user'),
    detail: preview(text),
    inputText: text,
    at,
    status: 'recorded',
    truncated: false,
    timing: UNTIMED,
  } satisfies TrajectoryStep;
}

/** A message the owner sent into the running turn, where the turn took it. */
function steerStep(read: AttemptToRead, span: ToldSpan): TrajectoryStep {
  const text = readableValue(span.input);
  return {
    ...baseOf(read, span),
    kind: 'user',
    lane: 'input',
    actor: 'user',
    ...stepName('steer'),
    detail: preview(text),
    inputText: text,
    status: 'recorded',
    steer: { duringStep: null },
  };
}

const isBlock = ({ kind }: ToldSpan) => kind === 'text' || kind === 'thinking';

function blockOf({ kind, output }: ToldSpan): AssistantBlock {
  return { type: kind === 'text' ? 'text' : 'thinking', text: readableValue(output) };
}

/**
 * What the model wrote in one answer. `spans` are the answer and its blocks, or one block of a
 * runtime that does not tell its answers apart.
 */
function assistantStep(
  read: AttemptToRead,
  spans: readonly ToldSpan[],
  calls: number,
): TrajectoryStep {
  const [first] = spans;
  const { facts } = first;
  const written = spans.filter(isBlock);
  const blocks = written.map(blockOf);
  const texts = blocks.filter((block) => block.type === 'text' && block.text.trim());
  const isOpen = ({ state }: ToldSpan) => state === 'open';
  const streaming =
    read.running && (written.some(isOpen) || (first.kind === 'answer' && isOpen(first) && !calls));
  const isEmpty = !streaming && !calls && !blocks.some((block) => block.text.trim());
  const isSaid = written.some(({ kind, state }) => kind === 'text' && state === 'done');
  const words = texts.length > 0 ? texts : blocks;
  const messageId =
    facts.response_id ?? written.find((block) => block.facts.block_id)?.facts.block_id;
  return {
    ...baseOf(read, first),
    kind: 'assistant',
    spans,
    lane: 'model',
    actor: 'assistant',
    ...stepName(
      isEmpty
        ? 'emptyAssistant'
        : first.agent !== null
          ? 'subagent'
          : texts.length === 0 && blocks.length > 0
            ? 'thinking'
            : 'assistant',
    ),
    detail: preview(words.map(({ text }) => text).join(' ')),
    status: streaming ? 'waiting' : isSaid ? 'completed' : 'recorded',
    truncated: written.some((block) => block.facts.output_truncated === true),
    blocks,
    toolKeys: [],
    usage: {
      outputTokens: facts.output_tokens ?? null,
      reasoningTokens: facts.reasoning_tokens ?? null,
    },
    ...(messageId === undefined ? {} : { messageId }),
    ...(streaming ? { streaming } : {}),
    ...(isEmpty ? { diagnostic: true } : {}),
  };
}

/** Whether a call came back. Work that goes on in the background after that leaves it open. */
const hasReturned = ({ state, facts }: ToldSpan) =>
  state !== 'open' || facts.returned_ms !== undefined;

function statusOfCall(span: ToldSpan, running: boolean): StepStatus {
  const { state, facts } = span;
  if (!hasReturned(span)) return running ? 'waiting' : 'not_recorded';
  if (state === 'stopped') return 'cancelled';
  if (state === 'failed') return 'failed';
  if (facts.status === 'skipped') return 'skipped';
  return facts.exit_code ? 'failed' : 'completed';
}

function timingOfCall(span: ToldSpan): StepTiming {
  const durationMs = callDuration(span);
  // A call told of only once it was over has one moment, its end.
  const isEnd = durationMs === null && span.state !== 'open';
  return {
    clock: durationMs === null ? null : span.clock,
    startedAt: isEnd ? null : span.started_at,
    finishedAt: isEnd ? span.started_at : endOf({ ...span, duration_ms: durationMs }),
    durationMs,
    readMs: span.facts.read_ms ?? null,
  };
}

function resultOfCall(span: ToldSpan): ToolResultView | undefined {
  const { state, facts, data, output } = span;
  const text = readableValue(output);
  if (!hasReturned(span) || (state === 'stopped' && !text)) return undefined;
  return {
    text,
    isError: state === 'failed' || data.is_error === true || Boolean(facts.exit_code),
    exitCode: facts.exit_code ?? null,
  };
}

function toolStep(read: AttemptToRead, span: ToldSpan): TrajectoryStep {
  const { name, input, output, facts } = span;
  const result = resultOfCall(span);
  return {
    ...baseOf(read, span),
    kind: 'tool',
    lane: 'tools',
    actor: 'tool',
    ...(name === 'commandExecution'
      ? stepName('shell')
      : name
        ? { label: name }
        : stepName('unnamedTool')),
    detail: preview(input),
    status: statusOfCall(span, read.running),
    timing: timingOfCall(span),
    // Only a name the call has: a view names an unnamed call itself.
    ...(name ? { toolName: name } : {}),
    ...(facts.server ? { mcpServer: facts.server } : {}),
    ...(input === null ? {} : { payloadValue: input }),
    ...(result ? { result } : {}),
    ...(!result && output !== null ? { outputPreview: readableValue(output) } : {}),
  };
}

/** The spans that belong to each answer: its blocks, and the calls it made. */
function answersOf(spans: readonly ToldSpan[]) {
  const answers = new Map<number, { blocks: ToldSpan[]; calls: ToldSpan[] }>();
  for (const span of spans) {
    if (span.kind === 'answer') answers.set(span.no, { blocks: [], calls: [] });
    const answer = answers.get(span.parent);
    if (isBlock(span)) answer?.blocks.push(span);
    if (span.kind === 'tool') answer?.calls.push(span);
  }
  return answers;
}

function stepOfSpan(
  read: AttemptToRead,
  span: ToldSpan,
  answers: ReturnType<typeof answersOf>,
): TrajectoryStep | null {
  const { kind, parent, no } = span;
  if (kind === 'answer') {
    const { blocks, calls } = answers.get(no)!;
    return assistantStep(read, [span, ...blocks], calls.length);
  }
  if (isBlock(span)) return answers.has(parent) ? null : assistantStep(read, [span], 0);
  if (kind === 'tool') return toolStep(read, span);
  if (kind === 'message') return steerStep(read, span);
  if (kind === 'event') return { ...baseOf(read, span), ...eventFields(span, read.outcome) };
  // The stages, the processes and the requests of an attempt have views of their own.
  return null;
}

function stepsOfAttempt(read: AttemptToRead): TrajectoryStep[] {
  const { attempt } = read;
  const answers = answersOf(attempt.spans);
  const steps = attempt.spans.flatMap((span) => stepOfSpan(read, span, answers) ?? []);
  const byKey = new Map(steps.map((step) => [step.key, step]));
  for (const step of steps) {
    const [{ parent, agent }] = step.spans;
    if (step.kind === 'tool' && answers.has(parent)) {
      const answer = byKey.get(spanIdOf(attempt, parent));
      step.parentKey = answer?.key;
      answer?.toolKeys?.push(step.key);
    }
    const call =
      agent === null || step.diagnostic ? undefined : byKey.get(spanIdOf(attempt, agent));
    if (call?.kind !== 'tool') continue;
    step.delegationParentKey = call.key;
    (call.delegatedKeys ??= []).push(step.key);
  }
  return withPlatformRecords(steps, read);
}

/**
 * Numbers the steps a reader sees, and gives each message sent into the turn the number of the
 * agent's step it arrived during.
 */
function numberSteps(steps: TrajectoryStep[]): TrajectoryStep[] {
  let last = 0;
  let ofAgent: number | null = null;
  for (const step of steps) {
    if (step.diagnostic) continue;
    last += 1;
    step.stepNo = last;
    if (step.steer) step.steer.duringStep = ofAgent;
    else if (step.kind !== 'user') ofAgent = last;
  }
  return steps;
}

export function stepsOfTurn({ jobId, turnNo, attempts, row }: TurnToRead): TrajectoryStep[] {
  const outcome = row ? runOutcomeOf(row) : null;
  const prompt = row ? [promptStep(jobId, turnNo, row.task_prompt, row.created_at)] : [];
  const steps = attempts.flatMap((attempt) =>
    stepsOfAttempt({
      attempt,
      running: !isOver(attempt) && outcome === null,
      outcome: row?.current_attempt_id === attempt.attempt_id ? outcome : null,
    }),
  );
  return numberSteps([...prompt, ...steps]);
}
