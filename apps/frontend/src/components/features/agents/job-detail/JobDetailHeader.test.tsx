// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';
import { JobDetailHeader } from './JobDetailHeader';
import type { JobDetailPanels } from './useJobDetailPanels';

// Chinese loads on demand, and these tests read it synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

// The parts of the panels the header reads; the rest is unused here.
const panels = {
  tab: 'chat',
  setTab: vi.fn(),
  openWorkspace: vi.fn(),
  workspaceOpen: false,
  toggleWorkspace: vi.fn(),
  workspaceShortcut: null,
} as unknown as JobDetailPanels;

/** A queued first turn, so the header offers Stop, with one changed file. */
const job: AgentJob = {
  id: 'job-a',
  threadId: 'thread-a',
  title: 'Fix the issue',
  repo: 'owner/repository',
  state: 'queued',
  conversationState: 'queued',
  archivedAt: null,
  baseSha: 'abcdef1',
  branch: 'agent/task',
  runtime: 'claude-code',
  model: 'qwen-test',
  sandbox: 'container',
  attempts: [],
  turnNo: 1,
  events: [],
  diffFiles: ['src/app.ts'],
  gates: [],
};

function header(title = 'Fix the issue', shown: AgentJob = job, run: RunState = 'queued') {
  return (
    <LocaleProvider>
      <JobDetailHeader
        panels={panels}
        job={shown}
        title={title}
        forkBlocked="fork.blocked.workspace"
        forking={false}
        onFork={vi.fn()}
        onRename={vi.fn()}
        presentation={{ mode: 'standard', defaultMode: 'standard', taskOnly: false }}
        onPresentationChange={vi.fn()}
        activity={{
          hasTodos: true,
          hasSubagents: false,
          todosDone: 0,
          todosTotal: 1,
          subagentCount: 0,
          shownKind: null,
          toggleActivity: vi.fn(),
        }}
        activityToggleRef={createRef()}
        subagentPane={{ count: 2, visible: false, toggle: vi.fn() }}
        run={run}
        stopping={false}
        onStop={vi.fn()}
      />
    </LocaleProvider>
  );
}

beforeEach(() => localStorage.clear());
afterEach(cleanup);

it('names the views, Stop, the workspace toggle and Changes in Chinese', async () => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  render(header());

  const views = await screen.findByRole('navigation', { name: '运行视图' });
  expect(
    within(views)
      .getAllByRole('button')
      .map((button) => button.textContent),
  ).toEqual(['聊天', '轨迹', '上下文']);
  expect(screen.getByRole('button', { name: '停止' })).toHaveAttribute('title', '停止运行（Esc）');
  expect(screen.getByRole('button', { name: '打开工作区' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '显示待办' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '显示子 Agent（2）' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  expect(screen.getByRole('button', { name: /更改/ })).toBeInTheDocument();
  expect(screen.getByRole('group', { name: '运行状态' })).toHaveTextContent('排队中');
});

it('says the run’s state and time in one pill, and offers Stop until the run has ended', () => {
  const startedAt = new Date(Date.now() - 75_000).toISOString();
  const { rerender } = render(
    header(undefined, { ...job, state: 'running', startedAt }, 'finishing'),
  );

  const pill = screen.getByRole('group', { name: 'Run status' });
  expect(pill).toHaveTextContent(/^Finishing·1m 1[56]s$/);
  // A pulse while live, which reduced motion turns off.
  expect(pill.firstElementChild).toHaveClass('ui-pulse', 'motion-reduce:animate-none');
  // Stop is a secondary button with a square for its icon, and keeps its Esc hint.
  const stop = screen.getByRole('button', { name: 'Stop' });
  expect(stop).toHaveClass('ui-button-secondary');
  expect(stop).not.toHaveClass('bg-gray-900');
  expect(stop).toHaveAttribute('title', 'Stop run (Esc)');
  expect(within(stop).getByText('Esc')).toBeInTheDocument();

  const finishedAt = new Date(Date.parse(startedAt) + 123_000).toISOString();
  rerender(header(undefined, { ...job, state: 'needs_review', startedAt, finishedAt }, 'done'));
  expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent(/^Done·2m 3s$/);
  expect(screen.getByRole('group', { name: 'Run status' }).firstElementChild).not.toHaveClass(
    'ui-pulse',
  );
  expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
});

it('shows the whole title on one line, cut by the width it has, with the title as its tooltip', () => {
  // An automatic title is up to 80 characters; the header has room for most of it.
  const title = 'Take a look at this rattle-lang.org/…/examples and list what is missing';
  render(header(title));

  const heading = screen.getByRole('heading', { level: 1 });
  expect(heading.textContent).toBe(title);
  expect(heading).toHaveAttribute('title', title);
  // Tailwind's `truncate`: one line, hidden overflow and an ellipsis, so the
  // width decides where the title is cut rather than a character count.
  expect(heading).toHaveClass('truncate');
});

// A workspace whose Git lists generated files can change thousands of them.
it('rounds a count of thousands of changes, and gives the exact count as its description', async () => {
  const many = { ...job, diffFiles: Array.from({ length: 2464 }, (_, index) => `log/${index}`) };
  render(header('Fix the issue', many));

  const changes = screen.getByRole('button', { name: /^Changes\s*2\.4K\+$/ });
  expect(changes).toHaveAccessibleDescription('2,464 changed files');

  cleanup();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  render(header('Fix the issue', many));

  expect(
    await screen.findByRole('button', { name: /^更改\s*2400\+$/ }),
  ).toHaveAccessibleDescription('2,464 个改动文件');
});

it('gives a count under a thousand as it is', () => {
  render(header());

  expect(screen.getByRole('button', { name: /^Changes\s*1$/ })).toHaveAccessibleDescription(
    '1 changed file',
  );
});
