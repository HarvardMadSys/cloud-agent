// The steps of one turn, made of its spans.

import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { callDuration, endOf } from '@/lib/trajectory/spans';
import { isOver } from '@/lib/trajectory/trajectory';
import { startsTask } from '../adapt/backgroundCommands';
import { readableValue } from '../adapt/events';
import { isBeingWritten, spanIdOf } from '../adapt/turnRows';
import { eventFields } from './eventStep';
import { withPlatformRecords } from './platformRecords';
import { runOutcomeOf, type RunOutcome } from './runOutcome';
import { preview } from './stepLine';
import type {
  AssistantBlock,
  AssistantUsage,
  StepStatus,
  StepTiming,
  ToolResultView,
  TrajectoryStep,
  TurnToRead,
} from './trajectorySteps';
import { stepName, type StepLabel } from './trajectoryStepText';

const UNTIMED: StepTiming = {
  clock: null,
  startedAt: null,
  finishedAt: null,
  durationMs: null,
  readMs: null,
  background: null,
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

const lines = new WeakMap<ToldSpan, string>();

/** What was said, asked or answered, as one line. A running turn is read again for all its news. */
function lineOf(span: ToldSpan): string {
  const isAsked = span.kind === 'tool' || span.kind === 'message';
  const line = lines.get(span) ?? preview(isAsked ? span.input : span.output);
  lines.set(span, line);
  return line;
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
  return {
    ...baseOf(read, span),
    kind: 'user',
    lane: 'input',
    actor: 'user',
    ...stepName('steer'),
    detail: lineOf(span),
    inputText: readableValue(span.input),
    status: 'recorded',
    steer: { duringStep: null },
  };
}

const isBlock = ({ kind }: ToldSpan) => kind === 'text' || kind === 'thinking';

function blockOf({ kind, output }: ToldSpan): AssistantBlock {
  return { type: kind === 'text' ? 'text' : 'thinking', text: readableValue(output) };
}

function usageOf(facts: ToldSpan['facts']): AssistantUsage {
  return {
    outputTokens: facts.output_tokens ?? null,
    reasoningTokens: facts.reasoning_tokens ?? null,
  };
}

function labelOfAnswer(agent: number | null, isEmpty: boolean, isThinking: boolean): StepLabel {
  if (isEmpty) return 'emptyAssistant';
  if (agent !== null) return 'subagent';
  return isThinking ? 'thinking' : 'assistant';
}

/**
 * What the model wrote in one answer, with `parts`, its blocks and its calls in order. A block of a
 * runtime that does not tell its answers apart is both.
 */
function assistantStep(
  read: AttemptToRead,
  answer: ToldSpan,
  parts: readonly ToldSpan[],
): TrajectoryStep {
  const { facts, agent } = answer;
  const written = parts.filter(isBlock);
  const said = written.filter(({ output }) => readableValue(output).trim() !== '');
  const texts = said.filter(({ kind }) => kind === 'text');
  // One that ends with a call waits for it, if it is not over.
  const streaming = read.running && isBeingWritten(answer) && parts.at(-1)?.kind !== 'tool';
  const isCalling = parts.length > written.length;
  const isEmpty = !streaming && !isCalling && said.length === 0;
  const isThinking =
    texts.length === 0 && (streaming ? written : said).some(({ kind }) => kind === 'thinking');
  // OpenCode and Kilo tell a text whole only as the turn ends.
  const isWhole = texts.some(({ state }) => (state === 'open' ? answer.state : state) === 'done');
  const messageId =
    facts.response_id ?? written.find((block) => block.facts.block_id)?.facts.block_id;
  return {
    ...baseOf(read, answer),
    kind: 'assistant',
    spans: answer.kind === 'answer' ? [answer, ...written] : [answer],
    lane: 'model',
    actor: 'assistant',
    ...stepName(labelOfAnswer(agent, isEmpty, isThinking)),
    detail: preview((texts.length > 0 ? texts : said).map(lineOf).join(' ')),
    status: streaming ? 'waiting' : isWhole ? 'completed' : 'recorded',
    truncated: written.some((block) => block.facts.output_truncated === true),
    blocks: said.map(blockOf),
    toolKeys: [],
    usage: usageOf(facts),
    ...(messageId === undefined ? {} : { messageId }),
    ...(streaming ? { streaming } : {}),
    ...(isEmpty ? { diagnostic: true } : {}),
  };
}

/** Whether a call came back. Work that goes on in the background after that leaves it open. */
const hasReturned = ({ state, data }: ToldSpan) =>
  state !== 'open' || startsTask(data.structured_output);

function statusOfCall(span: ToldSpan, running: boolean): StepStatus {
  const { state, facts } = span;
  if (!hasReturned(span)) return running ? 'waiting' : 'not_recorded';
  if (state === 'stopped') return 'cancelled';
  if (state === 'failed') return 'failed';
  if (facts.status === 'skipped') return 'skipped';
  return facts.exit_code ? 'failed' : 'completed';
}

/** What a call sent to the background, which goes on once the call has returned. */
function backgroundWork(span: ToldSpan, running: boolean): StepTiming['background'] {
  if (!startsTask(span.data.structured_output)) return null;
  return {
    running: running && span.state === 'open',
    endedAt: endOf(span),
    durationMs: span.duration_ms,
  };
}

function timingOfCall(span: ToldSpan, running: boolean): StepTiming {
  const durationMs = callDuration(span);
  // A call told of only once it was over has one moment, its end.
  const isEnd = durationMs === null && span.state !== 'open';
  return {
    clock: durationMs === null ? null : span.clock,
    startedAt: isEnd ? null : span.started_at,
    finishedAt: isEnd ? span.started_at : endOf({ ...span, duration_ms: durationMs }),
    durationMs,
    readMs: span.facts.read_ms ?? null,
    background: backgroundWork(span, running),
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
    detail: lineOf(span),
    status: statusOfCall(span, read.running),
    timing: timingOfCall(span, read.running),
    // Only a name the call has: a view names an unnamed call itself.
    ...(name ? { toolName: name } : {}),
    ...(facts.server ? { mcpServer: facts.server } : {}),
    ...(input === null ? {} : { payloadValue: input }),
    ...(result ? { result } : {}),
    ...(!result && output !== null ? { outputPreview: readableValue(output) } : {}),
  };
}

/** What belongs to each answer, by the answer's number: its blocks and the calls it made. */
function partsOfAnswers(spans: readonly ToldSpan[]): ReadonlyMap<number, ToldSpan[]> {
  const parts = new Map<number, ToldSpan[]>();
  for (const span of spans) {
    if (span.kind === 'answer') parts.set(span.no, []);
    else if (isBlock(span) || span.kind === 'tool') parts.get(span.parent)?.push(span);
  }
  return parts;
}

function eventStep(read: AttemptToRead, span: ToldSpan): TrajectoryStep {
  const fields = eventFields(span, read.outcome);
  // A result whose call is not known came at a time all the same.
  const timing = fields.kind === 'tool' ? timingOfCall(span, read.running) : UNTIMED;
  return { ...baseOf(read, span), ...fields, timing };
}

function stepOfSpan(
  read: AttemptToRead,
  span: ToldSpan,
  answers: ReturnType<typeof partsOfAnswers>,
): TrajectoryStep | null {
  const { kind, name, parent, no } = span;
  if (kind === 'answer') return assistantStep(read, span, answers.get(no)!);
  if (isBlock(span)) return answers.has(parent) ? null : assistantStep(read, span, [span]);
  if (kind === 'tool') return toolStep(read, span);
  if (kind === 'message') return steerStep(read, span);
  if (kind === 'event' && !name?.startsWith('platform_')) return eventStep(read, span);
  // The stages, the processes and the requests of an attempt, and what the platform added to its
  // prompt, have views of their own.
  return null;
}

function stepsOfAttempt(read: AttemptToRead): TrajectoryStep[] {
  const { attempt } = read;
  const answers = partsOfAnswers(attempt.spans);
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
