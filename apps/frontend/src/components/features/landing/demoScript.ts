// The script the home page's product demo plays.
//
// Everything here is data: two example tasks, and for each stage of a task a
// list of beats — wait this long, then change these fields of the window. The
// player only schedules beats; the window only draws a frame. Jumping to the
// end of a stage is the same beats folded without waiting, so a jump and a
// playback can never disagree about what the window shows.
//
// The examples play in turn, in one repository, and show what two of the page's
// sections describe: the first saves a rule as a memory.
// The second (agentability) starts from a short draft while the new-task
// screen's suggestion under the box is lit, has Improve prompt
// turn it into a full prompt with the success check that suggestion asks for,
// and follows the saved rule without being asked, on another agent.

export const AGENT_IDS = ['claude', 'codex', 'pi', 'opencode', 'kilo'] as const;
export type AgentId = (typeof AGENT_IDS)[number];

export const AGENT_NAMES: Record<AgentId, string> = {
  claude: 'Claude Code',
  codex: 'Codex',
  pi: 'pi',
  opencode: 'OpenCode',
  kilo: 'Kilo Code',
};

export const AGENT_MODELS: Record<AgentId, string> = {
  claude: 'sonnet',
  codex: 'gpt-5',
  pi: 'sonnet',
  opencode: 'sonnet',
  kilo: 'sonnet',
};

/** The rule the first example saves as a memory, and every later task here follows. */
export const MEMORY_RULE = 'Run make check before every commit';
/** The command that rule names, which the later examples run before they finish. */
export const RULE_COMMAND = 'make check';

type DiffKind = 'context' | 'added' | 'removed';
export type TermTone = 'command' | 'ok' | 'bad' | 'dim';

export interface DemoStep {
  /** `tool` is a call to an MCP tool, such as the memory tools every task is given. */
  kind: 'read' | 'create' | 'edit' | 'run' | 'tool';
  /** The file by its name alone, the command, or the tool. */
  path: string;
  diff?: { added?: number; removed?: number };
  /** How many files the step is the first to change. */
  changes?: number;
  result?: string;
  failed?: boolean;
  /** What a tool call was given, shown under it. */
  note?: string;
  /** The seconds its row says it took. The app names none under a second. */
  took?: number;
  /** How long the demo takes over it before its result shows. */
  ms: number;
  /** The first line prints when the step starts, the rest when it ends. */
  terminal?: { tone: TermTone; text: string }[];
}

interface DemoFile {
  path: string;
  added: number;
  removed: number;
  lines: { kind: DiffKind; number: number; text: string }[];
}

export interface DemoExample {
  /** The feature it shows, which also names its text in the dictionaries. */
  id: 'memory' | 'agentability';
  agent: AgentId;
  title: string;
  branch: string;
  /** What is sent: what was typed, or what Improve prompt made of `draft`. */
  prompt: string;
  /** A short draft typed first, which Improve prompt turns into `prompt`. */
  draft?: string;
  /** The new-task screen's suggestion lights up while the prompt is asked. */
  followsSuggestion?: boolean;
  steps: DemoStep[];
  /** `code` spans are wrapped in backticks. */
  answer: string;
  tree: { name: string; depth: number; folder?: boolean }[];
  files: DemoFile[];
  pr: { number: number; added: number; removed: number; files: number };
}

export const EXAMPLES: DemoExample[] = [
  {
    id: 'memory',
    agent: 'claude',
    title: 'Add CSV export tests',
    branch: 'agent/csv-export-tests',
    prompt:
      'Add tests for the CSV export, including empty files. Always run make check before you commit.',
    steps: [
      {
        kind: 'tool',
        path: 'memory_save',
        result: 'saved',
        note: MEMORY_RULE,
        ms: 700,
      },
      {
        kind: 'create',
        path: 'csv.test.ts',
        diff: { added: 48 },
        changes: 1,
        took: 2,
        ms: 560,
      },
      {
        kind: 'run',
        path: 'npm test -- csv',
        result: '1 failed',
        failed: true,
        took: 5,
        ms: 950,
        terminal: [
          { tone: 'command', text: '$ npm test -- csv' },
          { tone: 'bad', text: '✗ keeps the header for no rows' },
          { tone: 'dim', text: "  expected 'id,name,email\\n', got ''" },
        ],
      },
      { kind: 'edit', path: 'csv.ts', diff: { added: 3, removed: 1 }, changes: 1, ms: 520 },
      {
        kind: 'run',
        path: RULE_COMMAND,
        result: '12 passed',
        took: 9,
        ms: 1050,
        terminal: [
          { tone: 'command', text: `$ ${RULE_COMMAND}` },
          { tone: 'ok', text: '✓ lint and types' },
          { tone: 'ok', text: '✓ 12 passed (1.4s)' },
        ],
      },
    ],
    answer:
      'An empty file dropped the header row. Fixed in `csv.ts`, and `make check` passes. I saved your rule as a memory for later tasks.',
    tree: [
      { name: 'src/export/', depth: 0, folder: true },
      { name: 'csv.ts', depth: 1 },
      { name: 'xlsx.ts', depth: 1 },
      { name: 'index.ts', depth: 1 },
      { name: 'tests/export/', depth: 0, folder: true },
      { name: 'csv.test.ts', depth: 1 },
      { name: 'package.json', depth: 0 },
    ],
    files: [
      {
        path: 'tests/export/csv.test.ts',
        added: 48,
        removed: 0,
        lines: [
          { kind: 'added', number: 1, text: "+describe('toCsv', () => {" },
          { kind: 'added', number: 2, text: "+  it('keeps the header for no rows', () => {" },
          { kind: 'added', number: 3, text: '+    expect(toCsv([], cols))' },
          { kind: 'added', number: 4, text: "+      .toBe('id,name,email\\n');" },
          { kind: 'added', number: 5, text: '+  });' },
          { kind: 'added', number: 6, text: "+  it('quotes commas and newlines', () => {" },
        ],
      },
      {
        path: 'src/export/csv.ts',
        added: 3,
        removed: 1,
        lines: [
          { kind: 'removed', number: 8, text: "-  if (!rows.length) return '';" },
          { kind: 'added', number: 8, text: "+  const head = cols.join(',') + '\\n';" },
          { kind: 'added', number: 9, text: '+  if (!rows.length) return head;' },
        ],
      },
    ],
    pr: { number: 128, added: 51, removed: 1, files: 2 },
  },
  {
    id: 'agentability',
    agent: 'opencode',
    title: 'Share one retry helper',
    branch: 'agent/shared-retry-helper',
    draft: 'pull the duplicated retry logic into one helper',
    prompt:
      'Objective: pull the duplicated retry logic into one shared helper.\nRequirements: every caller keeps its current behavior.\nSuccess criteria: tests show when it recovers and when it gives up.',
    followsSuggestion: true,
    steps: [
      { kind: 'read', path: 'request.ts', result: '84 lines', ms: 420 },
      { kind: 'create', path: 'retry.ts', diff: { added: 31 }, changes: 1, took: 2, ms: 560 },
      {
        kind: 'edit',
        path: 'request.ts, upload.ts, download.ts',
        diff: { added: 12, removed: 46 },
        changes: 3,
        took: 3,
        ms: 620,
      },
      {
        kind: 'run',
        path: RULE_COMMAND,
        result: '16 passed',
        took: 8,
        ms: 1050,
        terminal: [
          { tone: 'command', text: `$ ${RULE_COMMAND}` },
          { tone: 'ok', text: '✓ recovers after two failures' },
          { tone: 'ok', text: '✓ gives up after 3 attempts' },
          { tone: 'ok', text: '✓ 16 passed (1.1s)' },
        ],
      },
    ],
    answer:
      'Three callers now share `withRetry` and behave as before. Tests show it recovers from two failures and gives up after 3 attempts. As your memory asks, `make check` passes.',
    tree: [
      { name: 'src/client/', depth: 0, folder: true },
      { name: 'request.ts', depth: 1 },
      { name: 'upload.ts', depth: 1 },
      { name: 'download.ts', depth: 1 },
      { name: 'tests/client/', depth: 0, folder: true },
      { name: 'retry.test.ts', depth: 1 },
      { name: 'package.json', depth: 0 },
    ],
    files: [
      {
        path: 'src/client/request.ts',
        added: 4,
        removed: 16,
        lines: [
          { kind: 'removed', number: 14, text: '-  for (let i = 0; i < attempts; i++) {' },
          { kind: 'removed', number: 15, text: '-    try { return await send(req); }' },
          { kind: 'added', number: 14, text: '+  return withRetry(() => send(req), {' },
          { kind: 'added', number: 15, text: '+    attempts, delay: retryDelay,' },
          { kind: 'added', number: 16, text: '+  });' },
        ],
      },
      {
        path: 'src/client/retry.ts',
        added: 31,
        removed: 0,
        lines: [
          { kind: 'added', number: 1, text: '+export async function withRetry(run, opts) {' },
          { kind: 'added', number: 2, text: '+  for (let i = 1; ; i++) {' },
          { kind: 'added', number: 3, text: '+    try { return await run(); }' },
        ],
      },
    ],
    pr: { number: 134, added: 43, removed: 46, files: 4 },
  },
];

export type DemoStage = 0 | 1 | 2;
export const STAGES: readonly DemoStage[] = [0, 1, 2];

export interface DemoFrame {
  agent: AgentId;
  /** The agent picker's highlighted row. */
  highlight: AgentId;
  picker: boolean;
  focus: boolean;
  typed: string;
  sendPressed: boolean;
  sent: boolean;
  worked: 'hidden' | 'running' | 'done';
  stepsStarted: number;
  stepsDone: number;
  pane: 'files' | 'terminal' | 'changes';
  answer: boolean;
  row: 'hidden' | 'shown' | 'pressed' | 'busy' | 'opened';
  checksPassed: boolean;
  rewrite: 'idle' | 'pressed' | 'busy' | 'done';
  /** The suggestion on the new-task screen is the one being followed. */
  suggestion: boolean;
}

interface Beat {
  /** Milliseconds to wait before applying `patch`. */
  wait: number;
  patch: Partial<DemoFrame>;
}

/** A new conversation, on the agent last used. */
export function initialFrame(agent: AgentId): DemoFrame {
  return {
    agent,
    highlight: agent,
    picker: false,
    focus: false,
    typed: '',
    sendPressed: false,
    sent: false,
    worked: 'hidden',
    stepsStarted: 0,
    stepsDone: 0,
    pane: 'files',
    answer: false,
    row: 'hidden',
    checksPassed: false,
    rewrite: 'idle',
    suggestion: false,
  };
}

function keystrokeWait(previous: string | undefined, index: number): number {
  if (index === 0) return 240;
  if (previous === ',' || previous === '.') return 150;
  if (previous === ' ') return 36;
  return 25;
}

function typing(text: string): Beat[] {
  return Array.from({ length: text.length }, (_, index) => ({
    wait: keystrokeWait(text[index - 1], index),
    patch: { typed: text.slice(0, index + 1) },
  }));
}

function rewriteDraft(example: DemoExample): Beat[] {
  return [
    { wait: 520, patch: { rewrite: 'pressed' } },
    { wait: 170, patch: { rewrite: 'busy' } },
    { wait: 1300, patch: { rewrite: 'done', typed: example.prompt } },
  ];
}

function giveTask(example: DemoExample): Beat[] {
  return [
    { wait: 320, patch: { picker: true } },
    { wait: 480, patch: { highlight: example.agent } },
    { wait: 420, patch: { agent: example.agent } },
    { wait: 520, patch: { picker: false } },
    { wait: 300, patch: { focus: true, suggestion: example.followsSuggestion === true } },
    ...typing(example.draft ?? example.prompt),
    ...(example.draft ? rewriteDraft(example) : []),
    // Long enough to read a rewritten prompt before it goes.
    { wait: example.draft ? 2200 : 440, patch: { sendPressed: true } },
  ];
}

/**
 * How long a turn thinks before it acts: the mark's pages turn and its book fills, in the first
 * half of its loop. Between two calls the line is only up long enough to read.
 */
const THINKING_MS = 1600;

function followWork(example: DemoExample): Beat[] {
  const beats: Beat[] = [
    {
      wait: 180,
      patch: {
        sendPressed: false,
        focus: false,
        typed: '',
        sent: true,
        rewrite: 'idle',
        suggestion: false,
      },
    },
    { wait: 440, patch: { worked: 'running', pane: 'terminal' } },
  ];
  example.steps.forEach((step, index) => {
    beats.push({ wait: index ? 420 : THINKING_MS, patch: { stepsStarted: index + 1 } });
    beats.push({ wait: step.ms, patch: { stepsDone: index + 1 } });
  });
  beats.push({ wait: 380, patch: { worked: 'done' } });
  return beats;
}

function reviewResult(): Beat[] {
  return [
    { wait: 300, patch: { pane: 'changes' } },
    { wait: 560, patch: { answer: true } },
    { wait: 420, patch: { row: 'shown' } },
    { wait: 1150, patch: { row: 'pressed' } },
    { wait: 170, patch: { row: 'busy' } },
    { wait: THINKING_MS, patch: { row: 'opened' } },
    { wait: 1400, patch: { checksPassed: true } },
  ];
}

export function stageBeats(example: DemoExample, stage: DemoStage): Beat[] {
  if (stage === 0) return giveTask(example);
  if (stage === 1) return followWork(example);
  return reviewResult();
}

export function stageDuration(example: DemoExample, stage: DemoStage): number {
  return stageBeats(example, stage).reduce((total, beat) => total + beat.wait, 0);
}

/** The frame at the end of `stage` (or at the very start, for -1). */
export function frameAfter(example: DemoExample, stage: DemoStage | -1, from: AgentId): DemoFrame {
  let frame = initialFrame(from);
  for (const each of STAGES) {
    if (each > stage) break;
    for (const beat of stageBeats(example, each)) frame = { ...frame, ...beat.patch };
  }
  return frame;
}

/** Whether the agent is at work: on the task, or on the pull request it was asked for. */
export function isLive(frame: DemoFrame): boolean {
  return frame.sent && (frame.worked !== 'done' || frame.row === 'busy');
}

/** How many files the finished steps have changed. */
export function changedFiles(example: DemoExample, frame: DemoFrame): number {
  return example.steps
    .slice(0, frame.stepsDone)
    .reduce((total, step) => total + (step.changes ?? 0), 0);
}

export function visibleTerminal(example: DemoExample, frame: DemoFrame) {
  return example.steps.flatMap((step, index) => {
    const lines = step.terminal ?? [];
    if (index < frame.stepsDone) return lines;
    if (index < frame.stepsStarted) return lines.slice(0, 1);
    return [];
  });
}
