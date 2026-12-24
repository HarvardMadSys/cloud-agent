// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { displayJob } from '@/test/displayJob';

import type { AgentEvent, AgentJob } from '../types';
import { OutcomeCard } from './RunOutcome';

// What the card of a run that stopped or failed says the run left.

const NOT_COUNTED = 'Commands may also have changed files.';
const OUTPUT = '/tmp/claude-11001/-workspace/5d0e/tasks/b1.output';

const edit = (path: string): AgentEvent => ({
  kind: 'tool_use',
  tool: 'Edit',
  detail: path,
  input: { file_path: path, old_string: 'a', new_string: 'b' },
  resultState: 'received',
});

const WARMUP: AgentEvent = {
  kind: 'tool_use',
  tool: 'Bash',
  detail: 'sleep 90',
  input: { command: 'sleep 90', run_in_background: true },
  resultState: 'received',
  structuredOutput: { backgroundTaskId: 'b1', backgroundOutputPath: OUTPUT },
};

function show(events: AgentEvent[], job: Partial<AgentJob> = {}, laterTurn = false) {
  const onOpenTerminal = vi.fn();
  const onOpenDiff = vi.fn();
  render(
    <LocaleProvider>
      <OutcomeCard
        job={displayJob({
          state: 'cancelled',
          stateNote: 'This response was stopped at your request.',
          sandboxId: 'asbx_1',
          diffFiles: ['wordstats.py'],
          ...job,
        })}
        left={{ events, onOpenTerminal }}
        onOpenDiff={onOpenDiff}
        laterTurn={laterTurn}
      />
    </LocaleProvider>,
  );
  return { onOpenTerminal, onOpenDiff };
}

const card = () => screen.getByText(/^Run (stopped|failed)$/).parentElement!.parentElement!;

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('the edits a stopped run saved', () => {
  it.each([
    [['a.ts'], '1 edit to a.ts was saved.'],
    [
      ['/workspace/ws/wordstats.py', '/workspace/ws/wordstats.py'],
      '2 edits to wordstats.py were saved.',
    ],
    [['a.ts', 'b.ts', 'a.ts'], '3 edits to a.ts and b.ts were saved.'],
    [['a.ts', 'b.ts', 'c.ts', 'd.ts'], '4 edits to a.ts, b.ts, c.ts, and 1 more file were saved.'],
    [
      ['a.ts', 'b.ts', 'c.ts', 'd.ts', 'e.ts'],
      '5 edits to a.ts, b.ts, c.ts, and 2 more files were saved.',
    ],
  ])('says %j', (paths, said) => {
    show(paths.map(edit));
    expect(within(card()).getByText(said)).toBeVisible();
    fireEvent.click(within(card()).getByRole('button', { name: 'About Run stopped' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(NOT_COUNTED);
  });

  it('says it of a failed run too', () => {
    show([edit('a.ts')], { state: 'failed', stateNote: 'Agent exited 1' });
    expect(within(card()).getByText('1 edit to a.ts was saved.')).toBeInTheDocument();
  });

  it.each<[string, AgentEvent[], Partial<AgentJob>, boolean]>([
    ['no edit succeeded', [WARMUP], {}, false],
    ['the sandbox is gone', [edit('a.ts')], { nativeState: 'lost' }, false],
    ['the stop lost the session', [edit('a.ts')], { contextStatus: 'lost' }, false],
    ['the workspace has no changes', [edit('a.ts')], { diffFiles: [] }, false],
    ['a later turn may have changed them', [edit('a.ts')], {}, true],
  ])('says nothing of edits when %s', (_, events, job, laterTurn) => {
    show(events, job, laterTurn);
    expect(card()).not.toHaveTextContent(/saved\./);
  });
});

it.each<Partial<AgentJob>>([
  { workspaceGitMetadataPending: true },
  { workspaceGitMetadataFailed: true },
])('keeps the edits while the workspace’s changes are not known (%j)', (read) => {
  show([edit('a.ts')], { diffFiles: [], ...read });
  expect(card()).toHaveTextContent('1 edit to a.ts was saved.');
});

it('never says that nothing changed of a run that made calls', () => {
  const unread = { sandboxId: undefined, diffFiles: [], workspaceGitMetadataPending: true };
  show([edit('a.ts')], unread);
  expect(card()).toHaveTextContent('1 edit to a.ts was saved.');
  expect(card()).not.toHaveTextContent('stopped before it started');
  cleanup();
  show([], unread);
  expect(card()).toHaveTextContent('stopped before it started, so nothing changed');
});

describe('the commands a stopped run left in the background', () => {
  it('lists them once, in the card, with everything their own note says', () => {
    const { onOpenTerminal, onOpenDiff } = show([edit('a.ts'), WARMUP]);
    const left = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(card()).toContainElement(left);
    expect(left).toHaveTextContent('1 command started in the background');
    expect(within(left).getByText('sleep 90')).toBeInTheDocument();
    expect(within(left).getByText(`Output: ${OUTPUT}`)).toBeInTheDocument();
    expect(left).toHaveTextContent(
      'It ended when the run was stopped. Only the agent can read its output file.',
    );
    fireEvent.click(within(card()).getByRole('button', { name: 'Open terminal' }));
    expect(onOpenTerminal).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: 'View changes' }));
    expect(onOpenDiff).toHaveBeenCalledOnce();
  });

  it('offers no Terminal when nothing was left in the background', () => {
    show([edit('a.ts')]);
    expect(screen.queryByRole('button', { name: 'Open terminal' })).not.toBeInTheDocument();
  });

  it('keeps their own note, and View changes in the row, beside a card about something else', () => {
    show([WARMUP], { state: 'failed', failureCause: 'site_misconfigured' });
    const left = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(within(left).getByRole('button', { name: 'Open terminal' })).toBeInTheDocument();
    expect(screen.getByRole('alert')).not.toContainElement(left);
    expect(screen.getAllByRole('button', { name: 'View changes' })).toHaveLength(1);
  });
});

it('speaks Chinese', async () => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  show([...['a.ts', 'b.ts', 'c.ts', 'd.ts'].map(edit), WARMUP]);
  expect(
    await screen.findByText('运行期间保存了 4 次编辑：a.ts、b.ts、c.ts和另外 1 个文件。'),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /^关于/ }));
  expect(screen.getByRole('dialog')).toHaveTextContent('命令也可能更改过文件。');
  expect(screen.getByRole('button', { name: '打开终端' })).toBeInTheDocument();
});
