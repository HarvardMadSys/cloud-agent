// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { createRef, type ComponentProps } from 'react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { stubMedia } from '@/lib/mediaTestSupport';
import { PHONE_QUERY } from '@/lib/phoneQuery';
import { UI_DURATION_ENTER_MS, UI_DURATION_FAST_MS } from '@/lib/motion';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';
import { JobDetailHeader } from './JobDetailHeader';
import type { JobDetailPanels } from './useJobDetailPanels';

// Loaded first: these tests read Chinese synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

// The parts of the panels the header reads; the rest is unused here.
function panelsOn(tab: JobDetailPanels['tab'], wideLayout = true) {
  return {
    tab,
    setTab: vi.fn(),
    openWorkspace: vi.fn(),
    workspaceOpen: false,
    toggleWorkspace: vi.fn(),
    workspaceShortcut: null,
    wideLayout,
  } as unknown as JobDetailPanels;
}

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
  attempts: [],
  turnNo: 1,
  events: [],
  diffFiles: ['src/app.ts'],
};

interface Lists {
  wideLayout?: boolean;
  subagent?: JobDetailPanels['subagent'];
  activity?: Partial<ComponentProps<typeof JobDetailHeader>['activity']>;
  subagentPane?: { count: number };
  sending?: boolean;
}

function header(
  title = 'Fix the issue',
  shown: AgentJob = job,
  run: RunState = 'queued',
  tab: JobDetailPanels['tab'] = 'chat',
  stopping = false,
  onStop: () => void = vi.fn(),
  lists: Lists = {},
) {
  return (
    <LocaleProvider>
      <JobDetailHeader
        panels={{ ...panelsOn(tab, lists.wideLayout), subagent: lists.subagent ?? null }}
        job={shown}
        title={title}
        forkBlocked="fork.blocked.workspace"
        making={null}
        onFork={vi.fn()}
        onRename={vi.fn()}
        presentation={{ mode: 'standard', defaultMode: 'standard', taskOnly: false }}
        onPresentationChange={vi.fn()}
        activity={{
          hasTodos: true,
          // The to-dos' toggle shows on Chat, with or without to-dos.
          todosShown: tab === 'chat',
          hasSubagents: false,
          todosDone: 0,
          todosTotal: 1,
          subagentCount: 0,
          shownKind: null,
          toggleActivity: vi.fn(),
          ...lists.activity,
        }}
        activityToggleRef={createRef()}
        subagentPane={{ count: 2, visible: false, toggle: vi.fn(), ...lists.subagentPane }}
        run={run}
        sending={lists.sending ?? false}
        stopping={stopping}
        onStop={onStop}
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

it('leaves Stop to a phone’s message box, and has it while no message box shows', () => {
  stubMedia((query) => query === PHONE_QUERY);
  const running: AgentJob = { ...job, state: 'running' };
  const { rerender } = render(header(undefined, running, 'thinking'));
  expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
  rerender(header(undefined, { ...running, archivedAt: '2026-01-01T00:00:00Z' }, 'thinking'));
  expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();
  vi.unstubAllGlobals();
});

it('says the run’s state and time in one pill, and offers Stop until the run has ended', () => {
  const startedAt = new Date(Date.now() - 75_000).toISOString();
  const { rerender } = render(
    header(undefined, { ...job, state: 'running', startedAt }, 'finishing'),
  );

  const pill = screen.getByRole('group', { name: 'Run status' });
  expect(pill).toHaveTextContent(/^Finishing 1m 1[56]s$/);
  expect(pill.firstElementChild).toHaveClass('ui-pulse', 'motion-reduce:animate-none');
  const stop = screen.getByRole('button', { name: 'Stop' });
  expect(stop).toHaveClass('ui-button-secondary');
  expect(stop).not.toHaveClass('bg-gray-900');
  expect(stop).toHaveAttribute('title', 'Stop run (Esc)');
  expect(within(stop).getByText('Esc')).toBeInTheDocument();

  const finishedAt = new Date(Date.parse(startedAt) + 123_000).toISOString();
  rerender(header(undefined, { ...job, state: 'needs_review', startedAt, finishedAt }, 'done'));
  expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent(/^Done 2m 3s$/);
  expect(screen.getByRole('group', { name: 'Run status' }).firstElementChild).not.toHaveClass(
    'ui-pulse',
  );
  expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
});

it('gives ticking seconds two digits, and the time of a run that has ended as it is elsewhere', () => {
  vi.useFakeTimers();
  try {
    const startedAt = new Date(Date.now() - 124_000).toISOString();
    const { rerender } = render(
      header(undefined, { ...job, state: 'running', startedAt }, 'thinking'),
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(/^Thinking 2m 04s$/);
    expect(pill).toHaveAttribute('title', 'Thinking · 2m 4s');
    act(() => vi.advanceTimersByTime(6000));
    expect(pill).toHaveTextContent(/^Thinking 2m 10s$/);

    const finishedAt = new Date(Date.parse(startedAt) + 124_000).toISOString();
    rerender(header(undefined, { ...job, state: 'needs_review', startedAt, finishedAt }, 'done'));
    expect(pill).toHaveTextContent(/^Done 2m 4s$/);

    // With no time recorded, the state is all it says.
    rerender(header(undefined, { ...job, state: 'needs_review' }, 'done'));
    expect(pill.textContent).toBe('Done');
  } finally {
    vi.useRealTimers();
  }
});

it('shows the whole title on one line, cut by the width it has, with the title as its tooltip', () => {
  const title = 'Take a look at this rattle-lang.org/…/examples and list what is missing';
  render(header(title));

  const heading = screen.getByRole('heading', { level: 1 });
  expect(heading.textContent).toBe(title);
  expect(heading).toHaveAttribute('title', title);
  expect(heading).toHaveClass('truncate');
});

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

it('shows a dash for the count until a read has answered, and says when it failed', () => {
  const uncounted = { ...job, diffFiles: [] };
  const { rerender } = render(
    header('Fix the issue', { ...uncounted, workspaceGitMetadataPending: true }),
  );

  const changes = screen.getByRole('button', { name: 'Changes' });
  const dash = "before:content-['']";
  expect(changes.textContent).toBe('Changes');
  expect(changes.lastElementChild).toHaveClass(dash, 'min-w-[2ch]');
  expect(changes).toHaveAccessibleDescription('Counting changed files…');

  rerender(header('Fix the issue', { ...uncounted, workspaceGitMetadataFailed: true }));
  expect(changes.textContent).toBe('Changes');
  expect(changes.lastElementChild).toHaveClass(dash, 'min-w-[2ch]');
  expect(changes).toHaveAccessibleDescription('Changed files could not be counted');

  rerender(header('Fix the issue', uncounted));
  expect(changes.textContent).toBe('Changes0');
  expect(changes.lastElementChild).not.toHaveClass(dash);
  expect(changes).toHaveAccessibleDescription('0 changed files');
});

it('gives the count of a list the read left out', () => {
  render(header('Fix the issue', { ...job, diffFiles: [], workspaceChangeCount: 250 }));

  expect(screen.getByRole('button', { name: /^Changes\s*250$/ })).toHaveAccessibleDescription(
    '250 changed files',
  );
});

it('gives a count under a thousand as it is', () => {
  render(header());

  expect(screen.getByRole('button', { name: /^Changes\s*1$/ })).toHaveAccessibleDescription(
    '1 changed file',
  );
});

it('keeps the places of Activity, the to-dos toggle and Stop where none of them applies', () => {
  const { rerender } = render(header(undefined, { ...job, diffFiles: [] }, 'done', 'trajectory'));

  const controls = [/^Activity/, /^Show to-dos/, /^Stop/];
  for (const name of controls) {
    expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    // The control keeps its place, unseen and inert, so the controls beside it do not move.
    const place = screen.getByRole('button', { name, hidden: true }).parentElement!;
    expect(place).toHaveAttribute('aria-hidden', 'true');
    expect(place).toHaveAttribute('inert');
    expect(place).toHaveClass('invisible', 'opacity-0', 'pointer-events-none');
    expect(place.parentElement).toHaveAttribute('data-shown', 'false');
  }

  rerender(header(undefined, job, 'thinking', 'chat'));
  for (const name of controls) {
    const place = screen.getByRole('button', { name }).parentElement!;
    expect(place).not.toHaveAttribute('aria-hidden');
    expect(place).not.toHaveAttribute('inert');
    expect(place).toHaveClass('opacity-100');
    expect(place.parentElement).toHaveAttribute('data-shown', 'true');
  }
});

it('shows a dash while a live turn was read before it had a workspace, and 0 once it has ended', () => {
  const unread = { ...job, diffFiles: [], workspaceGitAvailable: false };
  const { rerender } = render(
    header('Fix the issue', { ...unread, state: 'running' }, 'settingUp'),
  );

  const changes = screen.getByRole('button', { name: 'Changes' });
  expect(changes.textContent).toBe('Changes');
  expect(changes.lastElementChild).toHaveClass("before:content-['']");
  expect(changes).toHaveAccessibleDescription('Changed files have not been counted yet');

  rerender(header('Fix the issue', { ...unread, state: 'done' }));
  expect(changes.textContent).toBe('Changes0');
  expect(changes).toHaveAccessibleDescription('0 changed files');
});

it('shows Changes and the to-dos toggle with a count of zero', () => {
  const none = { activity: { hasTodos: false, todosDone: 0, todosTotal: 0 } };
  const { rerender } = render(
    header(undefined, { ...job, diffFiles: [] }, 'done', 'chat', false, vi.fn(), none),
  );

  const changes = screen.getByRole('button', { name: /^Changes\s*0$/ });
  const todos = screen.getByRole('button', { name: 'Show to-dos' });
  expect(todos).toHaveTextContent('0/0');
  for (const control of [changes, todos]) {
    const place = control.closest('[data-shown]')!;
    expect(place.lastElementChild).not.toHaveAttribute('aria-hidden');
    expect(place.lastElementChild).not.toHaveAttribute('inert');
    expect(place.lastElementChild).toHaveClass('opacity-100');
    // Marked as not shown, which a narrow header reads to give the place no
    // room (`task-header.css`).
    expect(place).toHaveAttribute('data-shown', 'false');
  }

  // Changes belongs to every tab, and shows at zero on each.
  rerender(
    header(undefined, { ...job, diffFiles: [] }, 'done', 'trajectory', false, vi.fn(), none),
  );
  expect(screen.getByRole('button', { name: /^Changes\s*0$/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Show to-dos' })).not.toBeInTheDocument();
});

it('puts the controls that come and go first: subagents, Stop, to-dos, Activity, Changes, workspace', () => {
  render(header(undefined, job, 'thinking'));

  const row = screen.getByRole('button', { name: 'Stop' }).closest('[data-shown]')!.parentElement!;
  const names = within(row)
    .getAllByRole('button')
    .map((button) => button.getAttribute('aria-label') ?? button.textContent);
  expect(names[0]).toMatch(/^Show subagents/);
  expect(names[1]).toMatch(/^Stop/);
  expect(names[2]).toBe('Show to-dos');
  expect(names.at(-2)).toMatch(/^Changes/);
  expect(names.at(-1)).toBe('Open workspace');
});

it('holds Stop’s place for the wider of Stop and Stopping…, and keeps no room beside Changes', () => {
  render(header());

  // Unseen stand-ins share each place's one cell and set its width.
  const standIns = (control: HTMLElement) => [
    ...control.closest('[data-shown]')!.querySelectorAll(':scope > [aria-hidden="true"].invisible'),
  ];
  const stop = standIns(screen.getByRole('button', { name: 'Stop' }));
  expect(stop.map((standIn) => standIn.textContent)).toEqual(['StopEsc', 'Stopping…']);
  expect(stop[1].firstElementChild).toHaveClass('agent-conversation-stopping-size');
  // Room for a longer count showed as a gap before Changes. Its capsule fits two digits instead.
  const changes = screen.getByRole('button', { name: /^Changes/ });
  expect(standIns(changes)).toEqual([]);
  expect(changes.lastElementChild).toHaveClass('min-w-[2ch]', 'box-content', 'tabular-nums');
});

it('keeps the places of the to-dos and subagent toggles, for counts of two digits', () => {
  const none = {
    activity: { hasTodos: false, todosShown: false, hasSubagents: false },
    subagentPane: { count: 0 },
  };
  // On another tab neither toggle shows.
  const { rerender } = render(
    header(undefined, job, 'thinking', 'trajectory', false, vi.fn(), none),
  );
  const places = () => [
    ...screen.getByRole('banner').querySelectorAll<HTMLElement>('.agent-conversation-list-slot'),
  ];
  expect(places()).toHaveLength(2);
  for (const place of places()) {
    expect(place).toHaveAttribute('data-shown', 'false');
    expect(place.lastElementChild).toHaveAttribute('inert');
  }
  const standIn = (place: HTMLElement) =>
    place.querySelector(':scope > [aria-hidden="true"].invisible')!;
  expect(places().map((place) => standIn(place).textContent)).toEqual(['88', '88/88']);
  expect(standIn(places()[0]).firstElementChild).toHaveClass('border');

  const narrow = {
    wideLayout: false,
    activity: { hasTodos: true, todosDone: 1, todosTotal: 3, hasSubagents: true, subagentCount: 4 },
    subagentPane: { count: 0 },
  };
  rerender(header(undefined, job, 'thinking', 'chat', false, vi.fn(), narrow));
  for (const place of places()) expect(place).toHaveAttribute('data-shown', 'true');
  const todos = screen.getByRole('button', { name: 'Show to-dos' });
  const subagents = screen.getByRole('button', { name: 'Show subagents' });
  expect(todos).toHaveTextContent('1/3');
  expect(subagents).toHaveTextContent('4');
  expect(places()[0]).toContainElement(subagents);
  expect(places()[1]).toContainElement(todos);
  expect(subagents).toHaveAttribute('data-activity-toggle', 'subagents');
  expect(subagents).not.toHaveClass('border');
  expect(subagents).toHaveClass('text-secondary');
});

it('leaves the to-dos’ toggle to the message box in a narrow header, unless a subagent hides that box', () => {
  const { rerender } = render(header(undefined, job, 'thinking'));
  const place = () =>
    screen.getByRole('button', { name: 'Show to-dos' }).closest('.agent-conversation-slot');
  // `task-header.css` gives a place with this mark no room below 34rem.
  expect(place()).toHaveAttribute('data-on-composer', 'true');

  const subagent = { jobId: job.id, key: 'agent_1' };
  rerender(header(undefined, job, 'thinking', 'chat', false, vi.fn(), { subagent }));
  expect(place()).not.toHaveAttribute('data-on-composer');
});

it('draws every view tab in the regular weight, the current one too', () => {
  render(header());

  const views = within(screen.getByRole('navigation', { name: 'Run views' })).getAllByRole(
    'button',
  );
  expect(views[0]).toHaveAttribute('aria-current', 'page');
  for (const view of [screen.getByRole('navigation', { name: 'Run views' }), ...views]) {
    expect(view.className).not.toMatch(/font-(medium|semibold|bold)/);
  }
});

it('moves focus from a control as it goes to the next control that shows, not to the page', () => {
  const { rerender } = render(header(undefined, job, 'thinking'));
  const stop = screen.getByRole('button', { name: 'Stop' });
  stop.focus();

  rerender(header(undefined, job, 'done'));

  // Focus left before the place became inert.
  expect(stop.parentElement).toHaveAttribute('inert');
  expect(screen.getByRole('button', { name: 'Show to-dos' })).toHaveFocus();
});

it('passes over a control whose place a narrow header gives no room', () => {
  const none = { activity: { hasTodos: false, todosDone: 0, todosTotal: 0 } };
  const { rerender } = render(header(undefined, job, 'thinking', 'chat', false, vi.fn(), none));
  // As a header below 42rem does with an empty to-dos toggle (`task-header.css`).
  const todos = screen.getByRole('button', { name: 'Show to-dos' });
  todos.closest<HTMLElement>('[data-shown]')!.style.display = 'none';
  screen.getByRole('button', { name: 'Stop' }).focus();

  rerender(header(undefined, job, 'done', 'chat', false, vi.fn(), none));

  expect(todos).not.toHaveFocus();
  expect(document.body).not.toHaveFocus();
  expect(document.activeElement).toHaveAccessibleName(/^Activity/);
});

it('holds Stop while it stops, keeping its focus, and ignores it until Stop goes', () => {
  const onStop = vi.fn();
  const { rerender } = render(header(undefined, job, 'thinking', 'chat', false, onStop));
  const stop = screen.getByRole('button', { name: 'Stop' });
  stop.focus();
  rerender(header(undefined, job, 'stopping', 'chat', true, onStop));

  // Marked, not disabled: a browser takes focus from a disabled control.
  expect(stop).toHaveAccessibleName('Stopping…');
  expect(stop).toHaveAttribute('aria-disabled', 'true');
  expect(stop).toBeEnabled();
  expect(stop).toHaveFocus();
  fireEvent.click(stop);
  expect(onStop).not.toHaveBeenCalled();

  rerender(header(undefined, job, 'stopped', 'chat', false, onStop));
  expect(screen.getByRole('button', { name: 'Show to-dos' })).toHaveFocus();
});

it('gives up the room of Stopping… once Stop has faded', () => {
  vi.useFakeTimers();
  try {
    const { rerender } = render(header(undefined, job, 'stopping', 'chat', true));
    const stop = screen.getByRole('button', { name: 'Stopping…' });
    rerender(header(undefined, job, 'stopped', 'chat', false));
    act(() => vi.advanceTimersByTime(UI_DURATION_FAST_MS));
    expect(stop).toHaveTextContent('Stopping…');
    // On a phone the wider word puts the header's controls on a row of their own.
    act(() => vi.advanceTimersByTime(UI_DURATION_ENTER_MS));
    expect(stop).toHaveTextContent('Stop');
    expect(stop).not.toHaveTextContent('Stopping…');
  } finally {
    vi.useRealTimers();
  }
});

it('keeps saying Stopping… for as long as a late fade still runs', async () => {
  vi.useFakeTimers();
  let end = () => {};
  const finished = new Promise<void>((resolve) => (end = resolve));
  try {
    const { rerender } = render(header(undefined, job, 'stopping', 'chat', true));
    const stop = screen.getByRole('button', { name: 'Stopping…' });
    stop.parentElement!.getAnimations = () => [{ finished } as unknown as Animation];
    rerender(header(undefined, job, 'stopped', 'chat', false));
    await act(() => vi.advanceTimersByTimeAsync(2 * UI_DURATION_ENTER_MS));
    expect(stop).toHaveTextContent('Stopping…');
    await act(async () => end());
    expect(stop).not.toHaveTextContent('Stopping…');
  } finally {
    vi.useRealTimers();
  }
});

it('keeps saying Stopping… while Stop fades, and says Stop for the next run', () => {
  const { container, rerender } = render(header(undefined, job, 'stopping', 'chat', true));
  const stop = screen.getByRole('button', { name: 'Stopping…' });

  // The run is over and nothing is stopping any more, all in one update.
  rerender(header(undefined, job, 'stopped', 'chat', false));
  expect(stop).toHaveTextContent('Stopping…');
  expect(stop).toHaveAttribute('aria-disabled', 'true');
  expect(container).toContainElement(stop);

  rerender(header(undefined, job, 'thinking', 'chat', false));
  expect(screen.getByRole('button', { name: 'Stop' })).toBe(stop);
});

it('leaves focus the reader took elsewhere where it is when a control goes', () => {
  const { rerender } = render(header(undefined, job, 'thinking'));
  screen.getByRole('button', { name: 'Stop' }).focus();
  const trajectory = screen.getByRole('button', { name: 'trajectory' });
  trajectory.focus();
  rerender(header(undefined, job, 'done'));
  expect(trajectory).toHaveFocus();

  // Nor does a click on the page after Stop had focus bring focus back.
  rerender(header(undefined, job, 'thinking'));
  const stop = screen.getByRole('button', { name: 'Stop' });
  stop.focus();
  stop.blur();
  rerender(header(undefined, job, 'done'));
  expect(document.body).toHaveFocus();
});

it('says the next turn is queued while its message is being sent, with nothing to stop yet', () => {
  const done: AgentJob = { ...job, state: 'done', conversationState: 'idle' };
  const { rerender } = render(header('Fix the issue', done, 'done'));
  const pill = screen.getByRole('group', { name: 'Run status' });
  expect(pill).toHaveTextContent(/^Done/);

  rerender(header('Fix the issue', done, 'done', 'chat', false, vi.fn(), { sending: true }));
  expect(pill).toHaveTextContent(/Queued/);
  expect(screen.queryByRole('button', { name: /^Stop/ })).toBeNull();

  rerender(header('Fix the issue', done, 'done'));
  expect(pill).toHaveTextContent(/Done/);
});
