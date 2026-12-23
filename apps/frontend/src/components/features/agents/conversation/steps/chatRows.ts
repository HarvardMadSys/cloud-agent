// The rows of a transcript, the same at every level, and how each level draws them. Pure, so that
// "a level only adds" can be tested.

import type { AgentEvent, ToolUseEvent } from '../../types';
import { subagentLaunches, type SubagentLaunch } from '../activityOverview';
import { eventBlockKey } from '../conversationTurnNavigation';
import { parseToolActivity } from '../toolActivity';
import { readToolCall } from '../toolCallReading';
import type { TranscriptPresentation } from '../transcriptPresentation';
import {
  hiddenRows,
  isUnfinishedSetupPhase,
  lastDrawnRow,
  lifecycleStaysInView,
  setupRun,
  type LifecycleEvent,
} from '../transcriptStatus';
import { failedSteps, rowSteps } from './rowOutcome';
import { GROUP_ROWS } from './types';
import type {
  ChatBlock,
  ChatRow,
  EventChatRow,
  SetupChatRow,
  StepCall,
  StepChatRow,
  StepGroupBlock,
  SubagentChatRow,
  WorkStretchBlock,
} from './types';

type RowBlock = Extract<ChatBlock, { kind: 'row' }>;

export interface ChatRowOptions {
  jobId: string;
  /** The turn is running and shows its live attempt. */
  live?: boolean;
  /** The turn ended as it should: a failed call in it was recovered from. */
  completed?: boolean;
}

/** To-dos live in the bar above the message box, so their calls draw no row. */
function isTaskCall(event: AgentEvent): boolean {
  return (
    event.kind === 'tool_use' &&
    parseToolActivity(event.tool, event.input, event.mcpServer)?.kind === 'tasks'
  );
}

/** Reasoning with nothing to read. While it goes on, the live status says so. */
function isWordless(event: Extract<AgentEvent, { kind: 'thinking' }>): boolean {
  return !(event.reasoningBlocks ?? [event]).some(({ text }) => text.trim());
}

/** The file a call edits. A write is none: it creates or replaces its file. */
function editedFile(event: ToolUseEvent): string | undefined {
  const reading = readToolCall(event);
  return reading?.kind === 'change' && !reading.write ? reading.path : undefined;
}

function drawsNothing(event: AgentEvent): boolean {
  return isTaskCall(event) || (event.kind === 'thinking' && isWordless(event));
}

/** Rows in the making, one event at a time. */
class RowList<Row extends ChatRow> {
  readonly rows: Row[] = [];
  /** The anchors of events that draw nothing, until there is a row to leave them on. */
  unplaced: string[] = [];
  /** The edits a next edit of the same file joins. */
  private edits: { row: StepChatRow; file: string } | null = null;

  add(row: Row): void {
    row.anchors.push(...this.unplaced);
    this.unplaced = [];
    this.rows.push(row);
    // Reasoning between two edits does not separate them.
    if (row.kind !== 'reasoning') this.edits = null;
  }

  drop(anchor: string): void {
    (this.rows.at(-1)?.anchors ?? this.unplaced).push(anchor);
  }

  addStep(this: RowList<Row | StepChatRow>, call: StepCall): void {
    const { event, blockKey } = call;
    const file = editedFile(event);
    const edits = this.edits;
    const first = edits?.row.calls[0].event;
    if (
      edits &&
      edits.file === file &&
      first?.attemptNo === event.attemptNo &&
      first?.parentToolUseId === event.parentToolUseId
    ) {
      edits.row.calls.push(call);
      edits.row.anchors.push(blockKey);
      return;
    }
    const row: StepChatRow = {
      kind: 'step',
      key: blockKey,
      anchors: [blockKey],
      attemptNo: event.attemptNo,
      calls: [call],
    };
    this.add(row);
    if (file !== undefined) this.edits = { row, file };
  }

  addReasoning(
    this: RowList<ChatRow>,
    event: Extract<AgentEvent, { kind: 'thinking' }>,
    blockKey: string,
  ): void {
    const previous = this.rows.at(-1);
    if (previous?.kind === 'reasoning' && previous.attemptNo === event.attemptNo) {
      previous.events.push(event);
      previous.anchors.push(blockKey);
      return;
    }
    this.add({
      kind: 'reasoning',
      key: blockKey,
      anchors: [blockKey],
      attemptNo: event.attemptNo,
      events: [event],
    });
  }
}

function subagentRow(
  call: StepCall,
  launch: SubagentLaunch,
  callAt: (index: number) => StepCall,
): SubagentChatRow {
  const steps = new RowList<StepChatRow>();
  for (const index of launch.calls) {
    const own = callAt(index);
    if (isTaskCall(own.event)) steps.drop(own.blockKey);
    else steps.addStep(own);
  }
  return {
    kind: 'subagent',
    key: call.blockKey,
    anchors: [call.blockKey, ...steps.unplaced],
    attemptNo: call.event.attemptNo,
    call,
    agent: launch.agent,
    steps: steps.rows,
  };
}

/**
 * A transcript's rows, the same at every level. To-do calls, reasoning without text, diagnostics
 * and the agent's closing record draw none. A subagent's calls are rows of the call that started
 * it.
 */
export function chatRows(
  events: readonly AgentEvent[],
  { jobId, live = false }: ChatRowOptions,
): ChatRow[] {
  // The overview is kept by the list itself, so it is passed on as it is; nothing writes to it.
  const launches = subagentLaunches(events as AgentEvent[]);
  const hidden = new Set(hiddenRows(events));
  const newest = lastDrawnRow(events, hidden);
  /** Events a row before them already stands for. */
  const placed = new Set<number>();
  for (const { calls } of launches.values()) for (const index of calls) placed.add(index);

  const keyAt = (index: number) => eventBlockKey(jobId, events[index], index);
  const callAt = (index: number): StepCall => ({
    event: events[index] as ToolUseEvent,
    blockKey: keyAt(index),
  });
  const setupRow = (start: number): SetupChatRow | null => {
    const run = setupRun(events, start, hidden, live);
    if (!run) return null;
    for (const index of run.indices) placed.add(index);
    const phases = run.indices.map((index) => ({
      event: events[index] as LifecycleEvent,
      blockKey: keyAt(index),
    }));
    return {
      kind: 'setup',
      key: phases[0].blockKey,
      anchors: phases.map(({ blockKey }) => blockKey),
      attemptNo: events[start].attemptNo,
      phases,
      state: run.state,
    };
  };
  const eventRow = (index: number): EventChatRow => ({
    kind: 'event',
    key: keyAt(index),
    anchors: [keyAt(index)],
    attemptNo: events[index].attemptNo,
    event: events[index],
    index,
    ...(index === newest ? { newest: true } : {}),
  });

  const list = new RowList<ChatRow>();
  events.forEach((event, index) => {
    if (placed.has(index)) return;
    const launch = launches.get(index);
    if (launch) list.add(subagentRow(callAt(index), launch, callAt));
    else if (hidden.has(index) || drawsNothing(event)) list.drop(keyAt(index));
    else if (event.kind === 'tool_use') list.addStep(callAt(index));
    else if (event.kind === 'thinking') list.addReasoning(event, keyAt(index));
    else list.add(setupRow(index) ?? eventRow(index));
  });
  return list.rows;
}

/**
 * The rows Standard draws, and an open stretch in Compact: every one but reasoning, whose anchors
 * go to the row before it, or else the one after.
 */
export function standardRows(rows: readonly ChatRow[]): ChatRow[] {
  const drawn: ChatRow[] = [];
  let loose: string[] = [];
  const place = () => {
    const last = drawn.at(-1);
    if (!last || loose.length === 0) return;
    drawn[drawn.length - 1] = { ...last, anchors: [...last.anchors, ...loose] };
    loose = [];
  };
  for (const row of rows) {
    if (row.kind === 'reasoning') {
      for (const anchor of row.anchors) loose.push(anchor);
      continue;
    }
    place();
    drawn.push(row);
  }
  place();
  return drawn;
}

/**
 * `rows` with those that follow each other as work, and nothing the reader is told between them,
 * put into groups. A group is named by its first row, so it stays the same one as the run grows.
 */
export function groupedRows(rows: readonly ChatRow[]): (StepGroupBlock | RowBlock)[] {
  const blocks: (StepGroupBlock | RowBlock)[] = [];
  for (const row of rows) {
    if (row.kind === 'event' || row.kind === 'setup') {
      blocks.push({ kind: 'row', row });
      continue;
    }
    const last = blocks.at(-1);
    if (last?.kind === 'group') last.rows.push(row);
    else blocks.push({ kind: 'group', key: `group:${row.key}`, rows: [row] });
  }
  return blocks;
}

/**
 * How many of a group's rows are drawn while the rest is folded under its last line. The rows in
 * `kept` that follow the first few are drawn too.
 */
export function rowsBeforeFold(
  { rows }: StepGroupBlock,
  kept: ReadonlySet<string> = new Set(),
): number {
  let drawn = GROUP_ROWS;
  while (drawn < rows.length && kept.has(rows[drawn].key)) drawn += 1;
  // The line would take the room of a single row.
  return rows.length > drawn + 1 ? drawn : rows.length;
}

/** Words of the agent's to the reader. */
function isSpoken(row: ChatRow): boolean {
  return row.kind === 'event' && row.event.kind === 'message' && row.event.text.trim() !== '';
}

/** Calls by which Claude Code asks the owner, who answers above the message box. */
const ASKS_OWNER = new Set(['AskUserQuestion', 'ExitPlanMode']);

function awaitsOwner(row: ChatRow): boolean {
  return (
    row.kind === 'step' &&
    row.calls.every(({ event }) => ASKS_OWNER.has(event.tool) && event.resultState === 'waiting')
  );
}

/**
 * Where the final answer is: every message after the last step, or in a completed turn without one
 * its last message. A running turn's newest message is one too, so an answer shows as it is
 * written, and so does what the agent said before a question that waits for the owner. An attempt
 * that was replaced did not answer, unless none after it worked or spoke.
 */
function answerRows(rows: readonly ChatRow[], live: boolean, completed: boolean): Set<number> {
  const last = rows.findLast((row) => rowSteps(row) > 0 || isSpoken(row));
  const isAnswer = (row: ChatRow) => isSpoken(row) && row.attemptNo === last?.attemptNo;
  const answer = new Set<number>();
  const worked = (row: ChatRow) => rowSteps(row) > 0 && !(live && awaitsOwner(row));
  for (let index = rows.length - 1; index >= 0 && !worked(rows[index]); index -= 1) {
    if (isAnswer(rows[index])) answer.add(index);
  }
  if (completed && answer.size === 0) answer.add(rows.findLastIndex(isAnswer));
  return answer;
}

/** What the owner said, and what needs them or says why the run stopped. */
function staysInView(row: ChatRow): boolean {
  if (row.kind !== 'event') return false;
  const { event } = row;
  return (
    event.kind === 'user_message' ||
    (event.kind === 'lifecycle' && (lifecycleStaysInView(event) || isUnfinishedSetupPhase(event)))
  );
}

/** What the running turn waits for, which folds once it goes on. */
function stillWaits(row: ChatRow, live: boolean): boolean {
  if (row.kind === 'setup') return row.state === 'running';
  return live && row.kind === 'event' && row.event.kind === 'model_retry' && row.newest === true;
}

function stretchOf(rows: ChatRow[]): WorkStretchBlock {
  const sum = (count: (row: ChatRow) => number) =>
    rows.reduce((total, row) => total + count(row), 0);
  const steps = sum(rowSteps);
  const isNote = (row: ChatRow) =>
    isSpoken(row) || (row.kind === 'event' && row.event.kind === 'tool_result');
  return {
    kind: 'stretch',
    key: `stretch:part:${rows[0].key}`,
    rows,
    steps,
    failed: sum(failedSteps),
    ...(steps === 0 && rows.some(isNote) ? { notes: true } : {}),
  };
}

/**
 * Names the stretches between two rows that stay in view, `first` being the key of the first row
 * there. A message or a retry can part them only until the next step, so the one with something to
 * say, or else the newest, has the name the whole will have: a reader who opened it keeps it open.
 * No name is a row's own key, under which that row's disclosure is remembered.
 */
function nameStretches(stretches: readonly WorkStretchBlock[], first: string): void {
  const main = stretches.find(({ steps, notes }) => steps > 0 || notes) ?? stretches.at(-1);
  if (main) main.key = `stretch:${first}`;
}

function compactBlocks(rows: readonly ChatRow[], live: boolean, completed: boolean): ChatBlock[] {
  const answer = answerRows(rows, live, completed);
  const blocks: ChatBlock[] = [];
  let folded: ChatRow[] = [];
  let first = 0;
  let stretches: WorkStretchBlock[] = [];
  const fold = () => {
    if (folded.length === 0) return;
    const stretch = stretchOf(folded);
    blocks.push(stretch);
    stretches.push(stretch);
    folded = [];
  };
  const endPart = (next: number) => {
    fold();
    if (stretches.length > 0) nameStretches(stretches, rows[first].key);
    stretches = [];
    first = next;
  };
  rows.forEach((row, index) => {
    if (staysInView(row)) endPart(index + 1);
    else if (answer.has(index) || stillWaits(row, live)) fold();
    else {
      folded.push(row);
      return;
    }
    blocks.push({ kind: 'row', row });
  });
  endPart(rows.length);
  return blocks;
}

/** What `level` draws, in order. */
export function chatBlocks(
  rows: readonly ChatRow[],
  level: TranscriptPresentation,
  { live = false, completed = false }: Partial<ChatRowOptions>,
): ChatBlock[] {
  if (level === 'compact') return compactBlocks(rows, live, completed);
  return groupedRows(level === 'detailed' ? rows : standardRows(rows));
}
