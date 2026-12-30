// What `look.screens.ts` opens of a task: a run with a step of each kind, and what its Context view
// lists of the files and commands.
import type { Page } from '@playwright/test';
import {
  command,
  commandsPage,
  fileOperation,
  fileRow,
  filesPage,
  operationsPage,
} from '../src/test/contextCalls';
import { answer, at, attempt, call, setUp, text, thinking } from './turns';

const COMPLETED = { facts: { status: 'completed' } };
const FAILED = { state: 'failed' as const, facts: { status: 'failed', exit_code: 1 } };

/** Reasoning, a call that worked, one that failed, a subagent with a call of its own, an answer. */
export const STEPS = attempt(
  [
    ...setUp(300),
    answer({ response_id: 'm1', prompt_tokens: 41_000, context_window: 200_000 }, at(290, 20)),
    thinking(
      'The total divides by the number of items, which an empty cart does not have.',
      at(290, 8),
    ),
    text('I will read the total, then run its tests.', at(280, 2)),
    call('Read', { file_path: 'src/checkout.ts' }, 'export const total = 0;', {
      ...COMPLETED,
      ...at(276, 1),
    }),
    call('Bash', { command: 'npm test -- checkout' }, 'FAILED checkout.test.ts\n1 failed', {
      ...FAILED,
      ...at(270, 30),
    }),
    answer({ response_id: 'm2', prompt_tokens: 47_000, context_window: 200_000 }, at(150, 10)),
    call('Agent', { description: 'Look for other divisions', prompt: 'Look.' }, 'None left.', {
      ...COMPLETED,
      ...at(145, 40),
    }),
    call('Grep', { pattern: '/ items', path: 'src' }, 'src/checkout.ts:4', {
      ...COMPLETED,
      ...at(140, 2),
      parent: 10,
      agent: 10,
    }),
    text('An empty cart costs nothing now.', at(20, 5)),
  ],
  { duration_ms: 285_000 },
);

const OF_THE_TURN = { job_id: 'source', turn_no: 1 };
const COMMANDS = [
  command({
    ...OF_THE_TURN,
    span_id: '1:8',
    command: 'npm test -- checkout',
    cwd: null,
    program: 'npm',
    status: 'failed',
    exit_code: 1,
    duration_ms: 30_000,
    output_preview: 'FAILED checkout.test.ts\n1 failed',
    output_chars: 33,
  }),
  command({
    ...OF_THE_TURN,
    span_id: '1:21',
    command: 'npm run dev',
    program: 'npm',
    background: true,
  }),
  command({ ...OF_THE_TURN, span_id: '1:22', command: 'git status --short', program: 'git' }),
];
/** What the list beside them says is worth a look: one of its rows can be pressed. */
const ATTENTION = {
  slowest: { command: COMMANDS[0].command, duration_ms: 30_000 },
  failing: { name: 'npm', count: 1 },
  repeats: null,
  background: 1,
};

const PATH = 'src/checkout.ts';
const FILES = [
  fileRow({ path: PATH, reads: 1, writes: 1, added: 4, removed: 1, operations: 2 }),
  fileRow({ path: 'README.md', type_label: 'MD', file_kind: 'text' }),
];
const OPERATIONS = [
  fileOperation({ ...OF_THE_TURN, span_id: '1:12', path: PATH }),
  fileOperation({ ...OF_THE_TURN, path: PATH, kind: 'read', action: 'read', tool: 'Read' }),
];

/** Serves the files and commands of the task `source`, over `routeContext`. */
export async function routeCalls(page: Page) {
  const thread = '**/api/v1/tasks/source';
  await page.route(`${thread}/context/commands**`, (route) =>
    route.fulfill({ json: commandsPage(COMMANDS, { attention: ATTENTION }) }),
  );
  await page.route(`${thread}/file-activity**`, (route) =>
    route.fulfill({ json: filesPage(FILES) }),
  );
  await page.route(`${thread}/file-activity/operations**`, (route) =>
    route.fulfill({ json: operationsPage(OPERATIONS) }),
  );
}
