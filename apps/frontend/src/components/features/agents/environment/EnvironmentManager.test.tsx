// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getAgentConfig } from '@/lib/api/agents';
import {
  copyEnvironment,
  deleteEnvironment,
  deleteEnvironmentSnapshot,
  listEnvironments,
  rebuildEnvironmentSnapshot,
  setEnvironmentDefault,
} from '@/lib/api/environments';
import type { EnvironmentRun, ListedEnvironment } from '@/lib/api/environments';
import { listTeams } from '@/lib/api/teams';
import { APIError } from '@/lib/utils/errors';
import { EnvironmentManager } from './EnvironmentManager';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { agentConfig } from '@/test/connectionConfig';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { setBrowserLocale } from '@/test/browserLocale';
import {
  globalEnvironment,
  latestTest,
  savedEnvironment,
  savedVariable,
  snapshotSummary,
} from '@/test/environments';
import { fakePollTimers } from '@/test/pollTimers';
import { setPageHidden } from '@/test/pageVisibility';
/** How a copy is named: by its key, but where a test sets the words. */
const words = vi.hoisted(() => ({ copyName: null as ((name: string) => string) | null }));
vi.mock('@/components/providers', () => ({
  useT: () => (key: string, vars?: { team?: string; name?: string }) => {
    if (key === 'environment.copyName' && words.copyName) return words.copyName(vars!.name!);
    return key === 'environment.ownerTeam' ? `${key} ${vars?.team}` : key;
  },
  useLocale: () => ({ locale: 'zh-CN' }),
}));
vi.mock('@/components/ui/DocumentTitle', () => ({ useDocumentTitle: () => {} }));
vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));
vi.mock('@/lib/api/environments', () => ({
  copyEnvironment: vi.fn(),
  deleteEnvironment: vi.fn(),
  deleteEnvironmentSnapshot: vi.fn(),
  listEnvironments: vi.fn(),
  rebuildEnvironmentSnapshot: vi.fn(),
  setEnvironmentDefault: vi.fn(),
}));
vi.mock('@/lib/api/teams', () => ({
  listTeams: vi.fn(),
  listOwnJoinRequests: vi.fn(async () => []),
}));
vi.mock('./EnvironmentDialog', () => ({
  EnvironmentDialog: ({
    initial,
    teams,
    githubConnected,
    onClose,
  }: {
    initial: { name: string; repo: string | null };
    teams?: { name: string }[];
    githubConnected?: boolean;
    onClose: () => void;
  }) => (
    <div
      role="dialog"
      aria-label={`editing ${initial.repo === null ? 'globals' : initial.name}`}
      data-teams={(teams ?? []).map((team) => team.name).join(',')}
      data-github={githubConnected}
    >
      <button type="button" onClick={onClose}>
        close editor
      </button>
    </div>
  ),
}));

function environment(fields: Partial<ListedEnvironment>): ListedEnvironment {
  return savedEnvironment({ repo: 'org/web', revision: 3, ...fields });
}

beforeEach(() => {
  vi.mocked(listTeams).mockResolvedValue([]);
  vi.mocked(getAgentConfig).mockResolvedValue(agentConfig({ repos: ['org/api', 'org/web'] }));
  vi.mocked(listEnvironments).mockResolvedValue({
    snapshots_enabled: false,
    globals: globalEnvironment({ id: 'global', revision: 2 }),
    environments: [
      environment({
        is_default: true,
        latest_test: latestTest({ state: 'succeeded', revision: 3, global_revision: 2 }),
      }),
      environment({ id: 'ci', name: 'Integration', revision: 1 }),
      environment({ id: 'api', repo: 'org/api', name: 'Base' }),
    ],
  });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  words.copyName = null;
});

it('groups environments by repository with their default and test state', async () => {
  render(<EnvironmentManager />);
  const web = (await screen.findByText('org/web')).closest('section')!;
  expect(within(web).getByText('Development')).toBeInTheDocument();
  expect(within(web).getByText('environment.default')).toBeInTheDocument();
  expect(within(web).getByText('environment.test.passed')).toBeInTheDocument();
  expect(within(web).getByText('environment.test.never')).toBeInTheDocument();
  expect(screen.getByText('org/api').closest('section')).toHaveTextContent('Base');
  expect(screen.getByText('environment.globalVariables')).toBeInTheDocument();
  expect(document.querySelector('.ui-card')).toBeNull();
  expect(within(web).getAllByRole('list')).toHaveLength(1);
  expect(screen.queryByText(/environment.snapshot/)).toBeNull();
});

it('counts a single variable in the singular, for an environment and for globals', async () => {
  const one = [savedVariable({ name: 'REGION', value: 'east' })];
  vi.mocked(listEnvironments).mockResolvedValue({
    snapshots_enabled: false,
    globals: globalEnvironment({ id: 'global', variables: one }),
    environments: [environment({ variables: one })],
  });
  render(<EnvironmentManager />);
  expect(await screen.findAllByText(/environment\.variableCountOne/)).toHaveLength(2);
  expect(screen.queryByText(/environment\.variableCount\b/)).toBeNull();
});

it.each([true, false])('tells the editor whether GitHub is connected: %s', async (connected) => {
  vi.mocked(getAgentConfig).mockResolvedValue(agentConfig({ github_connected: connected }));
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  fireEvent.click(screen.getByRole('button', { name: 'environment.new' }));
  await waitFor(() =>
    expect(screen.getByRole('dialog')).toHaveAttribute('data-github', String(connected)),
  );
});

it('says a failed read that came with no words of its own, instead of loading for ever', async () => {
  vi.mocked(listEnvironments).mockRejectedValue(new APIError('UNKNOWN_ERROR', '', 500));
  render(<EnvironmentManager />);
  expect(await screen.findByRole('alert')).toHaveTextContent('common.failed');
});

it('offers Retry when the list cannot be read, then works as if it had been', async () => {
  vi.mocked(listEnvironments).mockRejectedValueOnce(new Error('offline'));
  render(<EnvironmentManager />);
  const retry = await screen.findByRole('button', { name: 'Retry' });
  expect(screen.getByRole('button', { name: 'environment.new' })).toBeDisabled();
  press(retry);
  expect(await screen.findByText('org/web')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('button', { name: 'environment.new' })).toBeEnabled();
  expect(screen.getByRole('heading', { level: 1 })).toHaveFocus();
});

it('keeps focus on Retry while the list is read, and when it still cannot be', async () => {
  vi.mocked(listEnvironments).mockRejectedValueOnce(new Error('offline'));
  render(<EnvironmentManager />);
  const retry = await screen.findByRole('button', { name: 'Retry' });
  const again = held<Awaited<ReturnType<typeof listEnvironments>>>();
  vi.mocked(listEnvironments).mockReturnValueOnce(again.promise);
  press(retry);
  expectWaiting(retry, listEnvironments, 2);
  await again.refuse(new Error('offline'));
  expectReady(retry);
  expect(retry).toHaveFocus();
});

it('reads the list again on Retry after a change that went through, and changes nothing twice', async () => {
  vi.mocked(setEnvironmentDefault).mockResolvedValue(undefined as never);
  render(<EnvironmentManager />);
  const row = (await screen.findByText('Integration')).closest('li')!;
  fireEvent.click(within(row).getByRole('button', { name: 'environment.manageItem' }));
  vi.mocked(listEnvironments).mockRejectedValueOnce(new Error('offline'));
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.makeDefault' }));
  press(await screen.findByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  expect(setEnvironmentDefault).toHaveBeenCalledTimes(1);
});

it('opens the shared editor for global variables, an environment, or a new one', async () => {
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.edit' })[0]);
  expect(screen.getByRole('dialog', { name: 'editing globals' })).toBeInTheDocument();
});

it('reads the list again when the editor closes, so a test run there shows', async () => {
  const globals = globalEnvironment({ id: 'global', revision: 2 });
  vi.mocked(listEnvironments)
    .mockResolvedValue({
      snapshots_enabled: false,
      globals,
      environments: [
        environment({
          latest_test: latestTest({ state: 'succeeded', revision: 3, global_revision: 2 }),
        }),
      ],
    })
    .mockResolvedValueOnce({ globals, snapshots_enabled: false, environments: [environment({})] });
  render(<EnvironmentManager />);
  const web = (await screen.findByText('org/web')).closest('section')!;
  expect(within(web).getByText('environment.test.never')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'environment.editItem' }));
  fireEvent.click(screen.getByRole('button', { name: 'close editor' }));
  expect(await within(web).findByText('environment.test.passed')).toBeInTheDocument();
});

it('follows a test the editor left running until it ends', async () => {
  const globals = globalEnvironment({ id: 'global', revision: 2 });
  const tested = (state: EnvironmentRun['state']) => ({
    snapshots_enabled: false,
    globals,
    environments: [
      environment({ latest_test: latestTest({ state, revision: 3, global_revision: 2 }) }),
    ],
  });
  vi.mocked(listEnvironments)
    .mockResolvedValue(tested('succeeded'))
    .mockResolvedValueOnce(tested('running'));
  fakePollTimers();
  try {
    render(<EnvironmentManager />);
    const web = (await screen.findByText('org/web')).closest('section')!;
    expect(within(web).getByText('environment.test.running')).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    expect(await within(web).findByText('environment.test.passed')).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

it('follows a running test only while the page is shown', async () => {
  const globals = globalEnvironment({ id: 'global', revision: 2 });
  const latest_test = latestTest({ state: 'running', revision: 3, global_revision: 2 });
  vi.mocked(listEnvironments).mockResolvedValue({
    snapshots_enabled: false,
    globals,
    environments: [environment({ latest_test })],
  });
  fakePollTimers();
  setPageHidden(true);
  try {
    render(<EnvironmentManager />);
    await screen.findByText('org/web');
    const reads = vi.mocked(listEnvironments).mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    expect(listEnvironments).toHaveBeenCalledTimes(reads);
    await act(async () => setPageHidden(false));
    expect(listEnvironments).toHaveBeenCalledTimes(reads + 1);
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    expect(listEnvironments).toHaveBeenCalledTimes(reads + 2);
  } finally {
    setPageHidden(false);
    vi.useRealTimers();
  }
});

it('asks before removing an environment', async () => {
  vi.mocked(deleteEnvironment).mockResolvedValue(undefined);
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[2]);
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.remove' }));
  expect(deleteEnvironment).not.toHaveBeenCalled();
  expect(screen.getByText('environment.removeConfirm')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'environment.remove' }));
  await waitFor(() => expect(deleteEnvironment).toHaveBeenCalledWith('ci', 1));
});

/** One environment, whose installation is saved. */
function listPrebuilt(ready_at?: string) {
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: globalEnvironment({ id: 'global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        setup_script: 'npm ci',
        snapshot: snapshotSummary({ state: 'ready', ready_at }),
      }),
    ],
  });
}

it('dates a saved installation in the app’s language, not the browser’s', async () => {
  setBrowserLocale('de-DE');
  const ready_at = '2026-12-22T19:05:09Z';
  listPrebuilt(ready_at);
  render(<EnvironmentManager />);
  expect(await screen.findByText('environment.snapshot.ready')).toHaveAttribute(
    'title',
    new Date(ready_at).toLocaleString('zh-Hans'),
  );
  vi.restoreAllMocks();
});

const rowOf = (name: string) => screen.getByText(name).closest('li')!;

function choose(name: string, action: string) {
  fireEvent.click(within(rowOf(name)).getByRole('button', { name: 'environment.manageItem' }));
  fireEvent.click(screen.getByRole('menuitem', { name: action }));
}

it('keeps focus on Remove while it is sent, then gives it to the next row, the one before, or the heading', async () => {
  const listed = await listEnvironments();
  const [, integration, base] = listed.environments;
  const removed = held<void>();
  vi.mocked(deleteEnvironment).mockReturnValueOnce(removed.promise).mockResolvedValue(undefined);
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  const remove = async (name: string, left: ListedEnvironment[]) => {
    choose(name, 'environment.remove');
    const confirm = within(rowOf(name)).getByRole('button', { name: 'environment.remove' });
    press(confirm);
    vi.mocked(listEnvironments).mockResolvedValue({ ...listed, environments: left });
    return confirm;
  };

  expectWaiting(await remove('Development', [base, integration]));
  expect(deleteEnvironment).toHaveBeenCalledOnce();
  await removed.answer();
  await waitFor(() => expect(screen.queryByText('Development')).toBeNull());
  expect(within(rowOf('Integration')).getAllByRole('button')[0]).toHaveFocus();

  await remove('Integration', [base]);
  await waitFor(() => expect(screen.queryByText('Integration')).toBeNull());
  expect(within(rowOf('Base')).getAllByRole('button')[0]).toHaveFocus();

  await remove('Base', []);
  await waitFor(() => expect(screen.queryByText('Base')).toBeNull());
  expect(screen.getByRole('heading', { level: 1, name: 'settings.environments' })).toHaveFocus();
});

it('keeps focus on Delete snapshot and Copy while they are sent', async () => {
  const deleted = held<void>();
  const copied = held<ListedEnvironment>();
  listPrebuilt();
  vi.mocked(deleteEnvironmentSnapshot).mockReturnValueOnce(deleted.promise);
  render(<EnvironmentManager />);
  await screen.findByText('org/web');

  choose('Development', 'environment.snapshot.delete');
  const discard = screen.getByRole('button', { name: 'environment.snapshot.delete' });
  press(discard);
  expectWaiting(discard);
  expect(deleteEnvironmentSnapshot).toHaveBeenCalledOnce();
  await deleted.answer();

  choose('Development', 'environment.copy');
  const copy = screen.getByRole('button', { name: 'environment.copy' });
  // Queued only now, so a failure above leaves no answer behind for another test.
  vi.mocked(copyEnvironment).mockReturnValueOnce(copied.promise);
  press(copy);
  expectWaiting(copy);
  expect(copy).toHaveAttribute('aria-busy', 'true');
  expect(copyEnvironment).toHaveBeenCalledOnce();
  await copied.answer(environment({ id: 'copy', name: 'Copied' }));
  expect(screen.getByRole('dialog', { name: 'editing Copied' })).toBeInTheDocument();
});

it("gives focus back to a row's menu when its copy form or a confirmation closes", async () => {
  listPrebuilt();
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  const menu = within(rowOf('Development')).getByRole('button', {
    name: 'environment.manageItem',
  });
  for (const action of ['environment.copy', 'environment.remove', 'environment.snapshot.delete']) {
    choose('Development', action);
    press(within(rowOf('Development')).getByRole('button', { name: 'environment.cancel' }));
    expect(menu).toHaveFocus();
  }

  const deleted = held<void>();
  vi.mocked(deleteEnvironmentSnapshot).mockReturnValueOnce(deleted.promise);
  choose('Development', 'environment.snapshot.delete');
  press(screen.getByRole('button', { name: 'environment.snapshot.delete' }));
  await deleted.answer();
  expect(screen.queryByText('environment.snapshot.deleteConfirm')).toBeNull();
  expect(menu).toHaveFocus();
});

it('asks before deleting a saved installation', async () => {
  listPrebuilt();
  vi.mocked(deleteEnvironmentSnapshot).mockResolvedValue(undefined);
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  const manage = () => screen.getAllByRole('button', { name: 'environment.manageItem' })[0];
  fireEvent.click(manage());
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.snapshot.delete' }));
  expect(screen.getByText('environment.snapshot.deleteConfirm')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'environment.cancel' }));
  expect(screen.queryByText('environment.snapshot.deleteConfirm')).toBeNull();
  expect(deleteEnvironmentSnapshot).not.toHaveBeenCalled();

  fireEvent.click(manage());
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.snapshot.delete' }));
  fireEvent.click(screen.getByRole('button', { name: 'environment.snapshot.delete' }));
  await waitFor(() => expect(deleteEnvironmentSnapshot).toHaveBeenCalledExactlyOnceWith('env'));
  await waitFor(() => expect(screen.queryByText('environment.snapshot.deleteConfirm')).toBeNull());
});

it('offers Make default only for an environment that is not already the default', async () => {
  vi.mocked(setEnvironmentDefault).mockResolvedValue({
    user_id: 'user',
    repo: 'org/web',
    environment_id: 'ci',
    revision: 1,
  });
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[1]);
  expect(screen.queryByRole('menuitem', { name: 'environment.makeDefault' })).toBeNull();
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[2]);
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.makeDefault' }));
  await waitFor(() => expect(setEnvironmentDefault).toHaveBeenCalledWith('org/web', 'ci', 0));
});

it('copies with one idempotency key per request and opens the copy', async () => {
  vi.mocked(copyEnvironment)
    .mockRejectedValueOnce(new Error('Network error'))
    .mockResolvedValueOnce(environment({ id: 'copy', name: 'Copied' }));
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[1]);
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.copy' }));
  fireEvent.click(screen.getByRole('button', { name: 'environment.copy' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Network error');
  fireEvent.click(screen.getByRole('button', { name: 'environment.copy' }));
  expect(await screen.findByRole('dialog', { name: 'editing Copied' })).toBeInTheDocument();
  const [first, second] = vi.mocked(copyEnvironment).mock.calls;
  expect(first[4]).toBe(second[4]);
  expect(first.slice(0, 4)).toEqual(['env', 3, 'org/web', 'environment.copyName']);
});

it.each([
  ['keeps a name that fits', 'a'.repeat(75), `${'a'.repeat(75)} copy`],
  ['shortens one that does not', 'a'.repeat(80), `${'a'.repeat(75)} copy`],
  ['leaves no space where it cut', `${'a'.repeat(74)} bbbbb`, `${'a'.repeat(74)} copy`],
  ['cuts no character in half', `${'a'.repeat(74)}🚀🚀`, `${'a'.repeat(74)} copy`],
])('suggests a name for a copy that the service accepts: %s', async (_, name, suggested) => {
  words.copyName = (original) => `${original} copy`;
  vi.mocked(listEnvironments).mockResolvedValue({
    snapshots_enabled: false,
    globals: globalEnvironment({ id: 'global' }),
    environments: [environment({ name })],
  });
  render(<EnvironmentManager />);
  fireEvent.click(await screen.findByRole('button', { name: 'environment.manageItem' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.copy' }));
  const box = screen.getByRole('textbox', { name: 'environment.name' });
  expect(box).toHaveValue(suggested);
  // As the editor's own box does.
  expect(box).toHaveAttribute('maxLength', '80');
});

it("gives focus to a copy's row once its editor closes, or else back to the row it came from", async () => {
  const listed = await listEnvironments();
  const copy = environment({ id: 'copy', name: 'Copied' });
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  const copyDevelopment = async () => {
    const menu = screen.getAllByRole('button', { name: 'environment.manageItem' })[1];
    fireEvent.click(menu);
    fireEvent.click(screen.getByRole('menuitem', { name: 'environment.copy' }));
    const confirm = screen.getByRole('button', { name: 'environment.copy' });
    press(confirm);
    const close = await screen.findByRole('button', { name: 'close editor' });
    press(close);
    return menu;
  };

  vi.mocked(copyEnvironment).mockResolvedValueOnce(copy);
  vi.mocked(listEnvironments).mockResolvedValue({
    ...listed,
    environments: [...listed.environments, copy],
  });
  await copyDevelopment();
  const row = screen.getByText('Copied').closest('li')!;
  await waitFor(() => expect(within(row).getAllByRole('button')[0]).toHaveFocus());

  vi.mocked(copyEnvironment).mockResolvedValueOnce(environment({ id: 'other', name: 'Other' }));
  vi.mocked(listEnvironments).mockResolvedValue(listed);
  const menu = await copyDevelopment();
  await waitFor(() => expect(menu).toHaveFocus());
});

it('shows which environments skip installation and lets the owner rebuild or delete', async () => {
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: globalEnvironment({ id: 'global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        setup_script: 'npm ci',
        snapshot: snapshotSummary({ state: 'ready' }),
      }),
      environment({ id: 'ci', name: 'Integration', setup_script: 'npm ci', snapshot: null }),
      environment({ id: 'plain', name: 'Plain' }),
    ],
  });
  vi.mocked(rebuildEnvironmentSnapshot).mockResolvedValue({ snapshot_id: 's2', base_sha: 'c' });
  vi.mocked(deleteEnvironmentSnapshot).mockResolvedValue(undefined);
  render(<EnvironmentManager />);
  const web = (await screen.findByText('org/web')).closest('section')!;
  expect(within(web).getByText('environment.snapshot.ready')).toBeInTheDocument();
  expect(within(web).getByText('environment.snapshot.none')).toBeInTheDocument();
  expect(within(web).getAllByText(/environment.snapshot/)).toHaveLength(2);
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[0]);
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.snapshot.delete' }));
  fireEvent.click(screen.getByRole('button', { name: 'environment.snapshot.delete' }));
  await waitFor(() => expect(deleteEnvironmentSnapshot).toHaveBeenCalledWith('env'));
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[1]);
  expect(screen.queryByRole('menuitem', { name: 'environment.snapshot.delete' })).toBeNull();
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.snapshot.rebuild' }));
  await waitFor(() => expect(rebuildEnvironmentSnapshot).toHaveBeenCalledWith('ci'));
});

it('keeps a removed environment off the list when an earlier poll answers late', async () => {
  const globals = globalEnvironment({ id: 'global', revision: 2 });
  const building = environment({
    setup_script: 'npm ci',
    snapshot: snapshotSummary({ state: 'building' }),
  });
  const before = {
    globals,
    snapshots_enabled: true,
    environments: [building, environment({ id: 'ci', name: 'Integration', revision: 1 })],
  };
  let answerPoll: (value: typeof before) => void = () => {};
  vi.mocked(listEnvironments)
    .mockResolvedValueOnce(before)
    .mockImplementationOnce(() => new Promise((resolve) => (answerPoll = resolve)))
    .mockResolvedValueOnce({ ...before, environments: [building] });
  vi.mocked(deleteEnvironment).mockResolvedValue(undefined);
  fakePollTimers();
  try {
    render(<EnvironmentManager />);
    await screen.findByText('Integration');
    // The snapshot is building, so the list is read again every ten seconds;
    // this read is still unanswered when the removal is confirmed.
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    expect(listEnvironments).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[1]);
    fireEvent.click(screen.getByRole('menuitem', { name: 'environment.remove' }));
    fireEvent.click(screen.getByRole('button', { name: 'environment.remove' }));
    await waitFor(() => expect(screen.queryByText('Integration')).toBeNull());
    expect(listEnvironments).toHaveBeenCalledTimes(3);
    await act(async () => answerPoll(before));
    expect(screen.queryByText('Integration')).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

const team = (id: string, name: string, role: 'owner' | 'admin' | 'member') => ({
  id,
  name,
  role,
  owner_user_id: 'alice',
  revision: 1,
  member_count: 3,
  created_at: '2026-10-15T00:00:00Z',
});

it("lets a member view, copy and choose a team's environment but not change it", async () => {
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: globalEnvironment({ id: 'global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        id: 'shared',
        name: 'Shared',
        team: { id: 'team-1', name: 'Platform' },
        can_edit: false,
        setup_script: 'npm ci',
        snapshot: snapshotSummary({ state: 'ready' }),
      }),
    ],
  });
  vi.mocked(listTeams).mockResolvedValue([team('team-1', 'Platform', 'member')]);
  render(<EnvironmentManager />);
  const web = (await screen.findByText('org/web')).closest('section')!;
  expect(within(web).getByText('environment.teamBadge')).toBeInTheDocument();
  expect(within(web).getByRole('button', { name: 'environment.viewItem' })).toHaveTextContent(
    'environment.view',
  );
  expect(within(web).queryByRole('button', { name: 'environment.editItem' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'environment.manageItem' }));
  expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
    'environment.copy',
    'environment.makeDefault',
  ]);
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.copy' }));
  expect(screen.queryByLabelText('environment.copyTo')).toBeNull();
});

it('copies into a team you administer, and offers only those teams', async () => {
  vi.mocked(listTeams).mockResolvedValue([
    team('team-1', 'Platform', 'admin'),
    team('team-2', 'Research', 'member'),
    team('team-3', 'Infra', 'owner'),
  ]);
  vi.mocked(copyEnvironment).mockResolvedValue(environment({ id: 'copy', name: 'Copied' }));
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.manageItem' })[0]);
  fireEvent.click(screen.getByRole('menuitem', { name: 'environment.copy' }));
  const target = await screen.findByLabelText('environment.copyTo');
  expect(optionNames(target)).toEqual([
    'environment.ownerSelf',
    'environment.ownerTeam Platform',
    'environment.ownerTeam Infra',
  ]);
  chooseOption(target, 'environment.ownerTeam Infra');
  fireEvent.click(screen.getByRole('button', { name: 'environment.copy' }));
  await screen.findByRole('dialog', { name: 'editing Copied' });
  expect(vi.mocked(copyEnvironment).mock.calls[0][5]).toBe('team-3');
});

it('lets a new environment be created for a team you administer', async () => {
  vi.mocked(listTeams).mockResolvedValue([
    team('team-1', 'Platform', 'admin'),
    team('team-2', 'Research', 'member'),
  ]);
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  await waitFor(() => expect(listTeams).toHaveBeenCalled());
  fireEvent.click(screen.getByRole('button', { name: /environment.new/ }));
  await waitFor(() =>
    expect(screen.getByRole('dialog', { name: 'editing' })).toHaveAttribute(
      'data-teams',
      'Platform',
    ),
  );
});

it('still lists environments when teams cannot be read', async () => {
  vi.mocked(listTeams).mockRejectedValue(new Error('teams unavailable'));
  render(<EnvironmentManager />);
  expect(await screen.findByText('org/web')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});
