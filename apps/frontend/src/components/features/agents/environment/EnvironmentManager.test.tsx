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
import type { SavedEnvironment } from '@/lib/api/environments';
import { listTeams } from '@/lib/api/teams';
import { APIError } from '@/lib/utils/errors';
import { EnvironmentManager } from './EnvironmentManager';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { agentConfig } from '@/test/connectionConfig';
vi.mock('@/components/providers', () => ({
  // A team choice names its team, so the copy targets can be told apart.
  useT: () => (key: string, vars?: { team?: string }) =>
    key === 'environment.ownerTeam' ? `${key} ${vars?.team}` : key,
}));
// The page names the tab through providers this test does not mount.
vi.mock('@/components/DocumentTitle', () => ({ useDocumentTitle: () => {} }));
vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));
vi.mock('@/lib/api/environments', () => ({
  copyEnvironment: vi.fn(),
  deleteEnvironment: vi.fn(),
  deleteEnvironmentSnapshot: vi.fn(),
  listEnvironments: vi.fn(),
  rebuildEnvironmentSnapshot: vi.fn(),
  setEnvironmentDefault: vi.fn(),
}));
vi.mock('@/lib/api/teams', () => ({ listTeams: vi.fn() }));
vi.mock('./EnvironmentDialog', () => ({
  EnvironmentDialog: ({
    initial,
    teams,
    onClose,
  }: {
    initial: { name: string; repo: string | null };
    teams?: { name: string }[];
    onClose: () => void;
  }) => (
    <div
      role="dialog"
      aria-label={`editing ${initial.repo === null ? 'globals' : initial.name}`}
      data-teams={(teams ?? []).map((team) => team.name).join(',')}
    >
      <button type="button" onClick={onClose}>
        close editor
      </button>
    </div>
  ),
}));

function environment(fields: Partial<SavedEnvironment>): SavedEnvironment {
  return {
    id: 'env',
    repo: 'org/web',
    name: 'Development',
    revision: 3,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
    ...fields,
  };
}

beforeEach(() => {
  vi.mocked(listTeams).mockResolvedValue([]);
  vi.mocked(getAgentConfig).mockResolvedValue(agentConfig({ repos: ['org/api', 'org/web'] }));
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: environment({ id: 'global', repo: null, name: 'Global', revision: 2 }),
    environments: [
      environment({
        is_default: true,
        latest_test: { id: 'run', state: 'succeeded', revision: 3, global_revision: 2 },
      }),
      environment({ id: 'ci', name: 'Integration', revision: 1 }),
      environment({ id: 'api', repo: 'org/api', name: 'Base' }),
    ],
  });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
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
  // One bordered group per section, and no card around the page.
  expect(document.querySelector('.ui-card')).toBeNull();
  expect(within(web).getAllByRole('list')).toHaveLength(1);
  // Nothing about snapshots where the deployment keeps none.
  expect(screen.queryByText(/environment.snapshot/)).toBeNull();
});

it('counts a single variable in the singular, for an environment and for globals', async () => {
  const one = [{ name: 'REGION', secret: false, phase: 'both' as const, value: 'east' }];
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: environment({ id: 'global', repo: null, name: 'Global', variables: one }),
    environments: [environment({ variables: one })],
  });
  render(<EnvironmentManager />);
  expect(await screen.findAllByText(/environment\.variableCountOne/)).toHaveLength(2);
  expect(screen.queryByText(/environment\.variableCount\b/)).toBeNull();
});

it('says a failed read that came with no words of its own, instead of loading for ever', async () => {
  // An error body without a message: shown as its text, the page stayed on Loading.
  vi.mocked(listEnvironments).mockRejectedValue(new APIError('UNKNOWN_ERROR', '', 500));
  render(<EnvironmentManager />);
  expect(await screen.findByRole('alert')).toHaveTextContent('common.failed');
});

it('opens the shared editor for global variables, an environment, or a new one', async () => {
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.edit' })[0]);
  expect(screen.getByRole('dialog', { name: 'editing globals' })).toBeInTheDocument();
});

it('reads the list again when the editor closes, so a test run there shows', async () => {
  const globals = environment({ id: 'global', repo: null, name: 'Global', revision: 2 });
  vi.mocked(listEnvironments)
    .mockResolvedValue({
      globals,
      environments: [
        environment({
          latest_test: { id: 'run', state: 'succeeded', revision: 3, global_revision: 2 },
        }),
      ],
    })
    .mockResolvedValueOnce({ globals, environments: [environment({})] });
  render(<EnvironmentManager />);
  const web = (await screen.findByText('org/web')).closest('section')!;
  expect(within(web).getByText('environment.test.never')).toBeInTheDocument();
  // A test of the saved version saves nothing, so only closing tells the list.
  fireEvent.click(screen.getByRole('button', { name: 'environment.editItem' }));
  fireEvent.click(screen.getByRole('button', { name: 'close editor' }));
  expect(await within(web).findByText('environment.test.passed')).toBeInTheDocument();
});

it('follows a test the editor left running until it ends', async () => {
  const globals = environment({ id: 'global', repo: null, name: 'Global', revision: 2 });
  const tested = (state: string) => ({
    globals,
    environments: [
      environment({ latest_test: { id: 'run', state, revision: 3, global_revision: 2 } }),
    ],
  });
  vi.mocked(listEnvironments)
    .mockResolvedValue(tested('succeeded'))
    .mockResolvedValueOnce(tested('running'));
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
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
  const globals = environment({ id: 'global', repo: null, name: 'Global', revision: 2 });
  const latest_test = { id: 'run', state: 'running', revision: 3, global_revision: 2 };
  vi.mocked(listEnvironments).mockResolvedValue({
    globals,
    environments: [environment({ latest_test })],
  });
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  try {
    render(<EnvironmentManager />);
    await screen.findByText('org/web');
    const reads = vi.mocked(listEnvironments).mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    expect(listEnvironments).toHaveBeenCalledTimes(reads);
    hidden.mockReturnValue(false);
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    expect(listEnvironments).toHaveBeenCalledTimes(reads + 1);
  } finally {
    hidden.mockRestore();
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

/** A promise the test settles when it chooses. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

/** Press `control` as a keyboard user would: it has focus, and it is clicked. */
function press(control: HTMLElement) {
  control.focus();
  fireEvent.click(control);
}

/** `control` keeps focus while its request is out, and a second press sends nothing. */
function expectHeld(control: HTMLElement) {
  expect(control).toHaveAttribute('aria-disabled', 'true');
  expect(control).toBeEnabled();
  expect(control).toHaveFocus();
  fireEvent.click(control);
}

/** The list item of the environment named `name`. */
const rowOf = (name: string) => screen.getByText(name).closest('li')!;

/** Choose `action` from the menu of `name`'s row. */
function choose(name: string, action: string) {
  fireEvent.click(within(rowOf(name)).getByRole('button', { name: 'environment.manageItem' }));
  fireEvent.click(screen.getByRole('menuitem', { name: action }));
}

it('keeps focus on Remove while it is sent, then gives it to the next row, the one before, or the heading', async () => {
  const listed = await listEnvironments();
  const [, integration, base] = listed.environments;
  const removed = deferred<void>();
  vi.mocked(deleteEnvironment).mockReturnValueOnce(removed.promise).mockResolvedValue(undefined);
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  // Rows show by repository: Base (org/api), then Development and Integration.
  const remove = async (name: string, left: SavedEnvironment[]) => {
    choose(name, 'environment.remove');
    const confirm = within(rowOf(name)).getByRole('button', { name: 'environment.remove' });
    press(confirm);
    vi.mocked(listEnvironments).mockResolvedValue({ ...listed, environments: left });
    return confirm;
  };

  expectHeld(await remove('Development', [base, integration]));
  expect(deleteEnvironment).toHaveBeenCalledOnce();
  await act(async () => removed.resolve());
  await waitFor(() => expect(screen.queryByText('Development')).toBeNull());
  expect(within(rowOf('Integration')).getAllByRole('button')[0]).toHaveFocus();

  // The last row: the one before it takes focus.
  await remove('Integration', [base]);
  await waitFor(() => expect(screen.queryByText('Integration')).toBeNull());
  expect(within(rowOf('Base')).getAllByRole('button')[0]).toHaveFocus();

  // No row left: the page's heading takes it.
  await remove('Base', []);
  await waitFor(() => expect(screen.queryByText('Base')).toBeNull());
  expect(screen.getByRole('heading', { level: 1, name: 'settings.environments' })).toHaveFocus();
});

it('keeps focus on Delete snapshot and Copy while they are sent', async () => {
  const deleted = deferred<void>();
  const copied = deferred<SavedEnvironment>();
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: environment({ id: 'global', repo: null, name: 'Global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        setup_script: 'npm ci',
        snapshot: { id: 's', state: 'ready', created_at: '2026-10-15T00:00:00Z' },
      }),
    ],
  });
  vi.mocked(deleteEnvironmentSnapshot).mockReturnValueOnce(deleted.promise);
  render(<EnvironmentManager />);
  await screen.findByText('org/web');

  choose('Development', 'environment.snapshot.delete');
  const discard = screen.getByRole('button', { name: 'environment.snapshot.delete' });
  press(discard);
  expectHeld(discard);
  expect(deleteEnvironmentSnapshot).toHaveBeenCalledOnce();
  await act(async () => deleted.resolve());

  choose('Development', 'environment.copy');
  const copy = screen.getByRole('button', { name: 'environment.copy' });
  // Queued only now, so a failure above leaves no answer behind for another test.
  vi.mocked(copyEnvironment).mockReturnValueOnce(copied.promise);
  press(copy);
  expectHeld(copy);
  expect(copyEnvironment).toHaveBeenCalledOnce();
  await act(async () => copied.resolve(environment({ id: 'copy', name: 'Copied' })));
  expect(screen.getByRole('dialog', { name: 'editing Copied' })).toBeInTheDocument();
});

it("gives focus back to a row's menu when its copy form or a confirmation closes", async () => {
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: environment({ id: 'global', repo: null, name: 'Global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        setup_script: 'npm ci',
        snapshot: { id: 's', state: 'ready', created_at: '2026-10-15T00:00:00Z' },
      }),
    ],
  });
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

  // A saved installation's confirmation also closes once it is deleted.
  const deleted = deferred<void>();
  vi.mocked(deleteEnvironmentSnapshot).mockReturnValueOnce(deleted.promise);
  choose('Development', 'environment.snapshot.delete');
  press(screen.getByRole('button', { name: 'environment.snapshot.delete' }));
  await act(async () => deleted.resolve());
  expect(screen.queryByText('environment.snapshot.deleteConfirm')).toBeNull();
  expect(menu).toHaveFocus();
});

it('asks before deleting a saved installation', async () => {
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: environment({ id: 'global', repo: null, name: 'Global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        setup_script: 'npm ci',
        snapshot: { id: 's', state: 'ready', created_at: '2026-10-15T00:00:00Z' },
      }),
    ],
  });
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
  vi.mocked(setEnvironmentDefault).mockResolvedValue({});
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

it("gives focus to a copy's row once its editor closes, or else back to the row it came from", async () => {
  const listed = await listEnvironments();
  const copy = environment({ id: 'copy', name: 'Copied' });
  render(<EnvironmentManager />);
  await screen.findByText('org/web');
  // Copy Development, as a keyboard user would, and close the copy's editor.
  const copyDevelopment = async () => {
    const menu = screen.getAllByRole('button', { name: 'environment.manageItem' })[1];
    fireEvent.click(menu);
    fireEvent.click(screen.getByRole('menuitem', { name: 'environment.copy' }));
    const confirm = screen.getByRole('button', { name: 'environment.copy' });
    confirm.focus();
    fireEvent.click(confirm);
    const close = await screen.findByRole('button', { name: 'close editor' });
    close.focus();
    fireEvent.click(close);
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

  // A copy the list does not show yet: focus goes back to the row it came from.
  vi.mocked(copyEnvironment).mockResolvedValueOnce(environment({ id: 'other', name: 'Other' }));
  vi.mocked(listEnvironments).mockResolvedValue(listed);
  const menu = await copyDevelopment();
  await waitFor(() => expect(menu).toHaveFocus());
});

it('shows which environments skip installation and lets the owner rebuild or delete', async () => {
  vi.mocked(listEnvironments).mockResolvedValue({
    globals: environment({ id: 'global', repo: null, name: 'Global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        setup_script: 'npm ci',
        snapshot: { id: 's', state: 'ready', created_at: '2026-10-15T00:00:00Z' },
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
  // An environment with nothing to install has nothing to prebuild.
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
  const globals = environment({ id: 'global', repo: null, name: 'Global', revision: 2 });
  const building = environment({
    setup_script: 'npm ci',
    snapshot: { id: 's', state: 'building', created_at: '2026-10-15T00:00:00Z' },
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
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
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
    globals: environment({ id: 'global', repo: null, name: 'Global', revision: 2 }),
    snapshots_enabled: true,
    environments: [
      environment({
        id: 'shared',
        name: 'Shared',
        team: { id: 'team-1', name: 'Platform' },
        can_edit: false,
        setup_script: 'npm ci',
        snapshot: { id: 's', state: 'ready', created_at: '2026-10-15T00:00:00Z' },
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
  // A member who administers no team copies only to themselves.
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
