// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getEnvironmentActionRun,
  getWorkspaceEnvironment,
  listEnvironments,
  refreshWorkspaceRuntime,
  retryWorkspaceEnvironment,
  skipWorkspaceStart,
  startEnvironmentAction,
  stopEnvironmentAction,
} from '@/lib/api/environments';
import type { ActionRunView, EnvironmentBinding } from '@/lib/api/environments';
import { WorkspaceEnvironment } from './WorkspaceEnvironment';
import { APIError } from '@/lib/utils/errors';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { globalEnvironment, savedEnvironment } from '@/test/environments';
vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
vi.mock('./EnvironmentDialog', () => ({
  EnvironmentDialog: ({ initial }: { initial: { name: string } }) => (
    <div role="dialog" aria-label={`editing ${initial.name}`} />
  ),
}));
vi.mock('@/lib/api/environments', () => ({
  getWorkspaceEnvironment: vi.fn(),
  getGlobalEnvironment: vi.fn(),
  listEnvironments: vi.fn(),
  refreshWorkspaceRuntime: vi.fn(),
  skipWorkspaceStart: vi.fn(),
  getEnvironmentActionRun: vi.fn(),
  retryWorkspaceEnvironment: vi.fn(),
  startEnvironmentAction: vi.fn(),
  stopEnvironmentAction: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('pauses a collapsed workspace and reads fresh state when reopened', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue(binding);
  const view = render(
    <WorkspaceEnvironment jobId="job" repo="org/repo" visible={false} onTerminal={() => {}} />,
  );
  expect(getWorkspaceEnvironment).not.toHaveBeenCalled();
  view.rerender(<WorkspaceEnvironment jobId="job" repo="org/repo" visible onTerminal={() => {}} />);
  await waitFor(() => expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(1));
  expect(await screen.findByText('environment.status.pending')).toBeInTheDocument();
  expect(screen.getByText('environment.pendingHint')).toBeInTheDocument();
});

it('rechecks settled readiness so restarts are still detected', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
      ...binding,
      required: false,
      steps: [],
    });
    render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
    await waitFor(() => expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(5000);
    expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(1);
    vi.mocked(getWorkspaceEnvironment).mockResolvedValue({ ...binding, required: true, steps: [] });
    await vi.advanceTimersByTimeAsync(25000);
    expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(5000);
    expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(3);
  } finally {
    vi.useRealTimers();
  }
});

const binding: EnvironmentBinding = {
  binding_id: 'b',
  environment_id: 'env',
  environment_name: 'Development',
  team: null,
  revision: 2,
  global_revision: 0,
  runtime_revision: 3,
  required: true,
  environment_archived: false,
  has_new_version: false,
  skip_start: false,
  setup_fingerprint: '',
  setup_script: 'original',
  start_script: 'start',
  verify_script: '',
  update_script: '',
  actions: [],
  variables: [],
  runtime_variables: null,
  action_runs: [],
  steps: [],
};

function actionRun(fields: Partial<ActionRunView>): ActionRunView {
  return {
    id: 'run-1',
    user_id: 'user',
    thread_id: 'thread',
    binding_id: 'b',
    action_id: 'serve',
    idempotency_key: 'key',
    terminal_id: null,
    state: 'running',
    exit_code: null,
    output: '',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...fields,
  };
}

/** `run` as the workspace lists it: without its output. */
function listed({ id, action_id, state, terminal_id, exit_code }: ActionRunView) {
  return { id, action_id, state, terminal_id, exit_code, output: '' as const };
}

it('leads with a failed start and arms only one startup recovery', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    steps: [
      { phase: 'setup', state: 'succeeded', output: '', duration_seconds: 4 },
      { phase: 'start', state: 'failed', output: 'redis: not found', exit_code: 127 },
    ],
  });
  vi.mocked(skipWorkspaceStart).mockResolvedValue({ skip_start_next_turn: true });
  vi.mocked(retryWorkspaceEnvironment).mockResolvedValue({});
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  expect(await screen.findByText('environment.status.failed')).toBeInTheDocument();
  expect(screen.getByText('environment.failedStep')).toBeInTheDocument();
  expect(screen.getByText('redis: not found')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'environment.skipStart' }));
  await waitFor(() => expect(skipWorkspaceStart).toHaveBeenCalledWith('job'));
  expect(await screen.findByText('environment.skipArmed')).toBeInTheDocument();
  const skip = screen.getByRole('button', { name: 'environment.skipStart' });
  expect(skip).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(skip);
  expect(skipWorkspaceStart).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'environment.retryPreparation' }));
  await waitFor(() => expect(retryWorkspaceEnvironment).toHaveBeenCalledWith('job'));
});

it('updates runtime variables by their version', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    steps: [{ phase: 'setup', state: 'succeeded', output: '' }],
  });
  vi.mocked(refreshWorkspaceRuntime).mockResolvedValue({ runtime_revision: 4 });
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  expect(await screen.findByText('environment.status.ready')).toBeInTheDocument();
  fireEvent.click(screen.getByText('environment.configuration'));
  fireEvent.click(screen.getByRole('button', { name: 'environment.refreshRuntime' }));
  await waitFor(() => expect(refreshWorkspaceRuntime).toHaveBeenCalledWith('job', 3));
});

it('starts a task on a newer version inside the app', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({ ...binding, has_new_version: true });
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  expect(await screen.findByRole('link', { name: 'environment.newWorkspace' })).toHaveAttribute(
    'href',
    '/?repo=org%2Frepo',
  );
});

it.each([
  ['its environment', {}, 'environment.newVersionAvailable', 'environment.newWorkspace'],
  [
    'the global variables, without an environment',
    { environment_id: null, environment_name: null, revision: 0 },
    'environment.newGlobalsAvailable',
    'environment.newWorkspaceValues',
  ],
])('says what was saved since the task started: %s', async (_, bound, said, link) => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    ...bound,
    has_new_version: true,
  });
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  expect(await screen.findByRole('link', { name: link })).toBeInTheDocument();
  expect(screen.getAllByText(/environment\.new.*Available/)).toHaveLength(1);
  expect(screen.getByText(said)).toBeInTheDocument();
});

it('opens the saved environment as it is now in the shared editor', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue(binding);
  vi.mocked(listEnvironments).mockResolvedValue({
    snapshots_enabled: false,
    globals: globalEnvironment(),
    environments: [savedEnvironment({ revision: 5 })],
  });
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'environment.editSaved' }));
  expect(await screen.findByRole('dialog', { name: 'editing Development' })).toBeInTheDocument();
  expect(listEnvironments).toHaveBeenCalledWith('org/repo');
});

it('keeps focus on the button that opens the editor while the editor loads', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue(binding);
  const listed = held<Awaited<ReturnType<typeof listEnvironments>>>();
  vi.mocked(listEnvironments).mockReturnValueOnce(listed.promise);
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  const edit = await screen.findByRole('button', { name: 'environment.editSaved' });
  press(edit);
  expectWaiting(edit, listEnvironments);
  await listed.answer({
    snapshots_enabled: false,
    globals: globalEnvironment(),
    environments: [savedEnvironment({ revision: 5 })],
  });
  expect(screen.getByRole('dialog', { name: 'editing Development' })).toBeInTheDocument();
  expect(edit).toHaveAttribute('aria-disabled', 'false');
  expect(edit).toHaveFocus();
});

it('keeps focus on Skip and Retry while they are sent, then gives it to the name once retried', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    steps: [{ phase: 'start', state: 'failed', output: '', exit_code: 1 }],
  });
  const skipped = held<Awaited<ReturnType<typeof skipWorkspaceStart>>>();
  const retried = held<Awaited<ReturnType<typeof retryWorkspaceEnvironment>>>();
  vi.mocked(skipWorkspaceStart).mockReturnValueOnce(skipped.promise);
  vi.mocked(retryWorkspaceEnvironment).mockReturnValueOnce(retried.promise);
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  const skip = await screen.findByRole('button', { name: 'environment.skipStart' });
  press(skip);
  expectWaiting(skip);
  await skipped.answer({ skip_start_next_turn: true });
  expectWaiting(skip);
  expect(skipWorkspaceStart).toHaveBeenCalledOnce();

  const retry = screen.getByRole('button', { name: 'environment.retryPreparation' });
  press(retry);
  expectWaiting(retry);
  expect(retryWorkspaceEnvironment).toHaveBeenCalledOnce();
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    steps: [{ phase: 'setup', state: 'running', output: '' }],
  });
  await retried.answer({});
  await waitFor(() => expect(retry).not.toBeInTheDocument());
  expect(screen.getByRole('heading', { name: 'Development' })).toHaveFocus();
});

it('keeps focus on Refresh while the runtime variables are sent', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    steps: [{ phase: 'setup', state: 'succeeded', output: '' }],
  });
  const refreshed = held<Awaited<ReturnType<typeof refreshWorkspaceRuntime>>>();
  vi.mocked(refreshWorkspaceRuntime).mockReturnValueOnce(refreshed.promise);
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  fireEvent.click(await screen.findByText('environment.configuration'));
  const refresh = screen.getByRole('button', { name: 'environment.refreshRuntime' });
  press(refresh);
  expectWaiting(refresh);
  expect(refreshWorkspaceRuntime).toHaveBeenCalledOnce();
  await refreshed.answer({ runtime_revision: 4 });
  expect(refresh).toHaveFocus();
});

it('clears a failed read of the environment once a later read succeeds', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    vi.mocked(getWorkspaceEnvironment)
      .mockRejectedValueOnce(new Error('Temporarily unavailable'))
      .mockResolvedValue({ ...binding, runtime_revision: 1, setup_script: '', start_script: '' });
    render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Temporarily unavailable');
    await vi.advanceTimersByTimeAsync(5000);
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  } finally {
    vi.useRealTimers();
  }
});

it('names the team whose environment the workspace uses, and opens it to view', async () => {
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    team: { id: 'team-1', name: 'Platform' },
  });
  vi.mocked(listEnvironments).mockResolvedValue({
    snapshots_enabled: false,
    globals: globalEnvironment(),
    environments: [
      savedEnvironment({ revision: 2, team: { id: 'team-1', name: 'Platform' }, can_edit: false }),
    ],
  });
  render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
  expect(await screen.findByText('environment.teamBadge')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'environment.openTeamSaved' }));
  expect(await screen.findByRole('dialog', { name: 'editing Development' })).toBeInTheDocument();
});

describe('an action outliving its panel', () => {
  const withAction = {
    ...binding,
    steps: [{ phase: 'setup' as const, state: 'succeeded', output: '' }],
    actions: [{ id: 'serve', name: 'Serve', command: 'npm start', cwd: '' }],
  };

  it('offers Stop, not a second Run, when the panel is opened again mid-run', async () => {
    const running = actionRun({ id: 'run-1', state: 'running', output: 'listening' });
    vi.mocked(getWorkspaceEnvironment).mockResolvedValue({ ...withAction, action_runs: [] });
    vi.mocked(startEnvironmentAction).mockResolvedValue(running);
    vi.mocked(getEnvironmentActionRun).mockResolvedValue(running);
    const first = render(
      <WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'environment.run' }));
    expect(await screen.findByRole('button', { name: 'environment.stop' })).toBeInTheDocument();
    first.unmount();
    vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
      ...withAction,
      action_runs: [listed(running)],
    });
    render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
    expect(await screen.findByRole('button', { name: 'environment.stop' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'environment.run' })).not.toBeInTheDocument();
    expect(startEnvironmentAction).toHaveBeenCalledTimes(1);
  });

  it('keeps focus on Run, and on the Stop that takes its place, while each is sent', async () => {
    const running = actionRun({ id: 'run-1', state: 'running' });
    const stopped = { ...running, state: 'stopped' };
    const started = held<typeof running>();
    const stopping = held<typeof running>();
    vi.mocked(getWorkspaceEnvironment).mockResolvedValue({ ...withAction, action_runs: [] });
    vi.mocked(startEnvironmentAction).mockReturnValueOnce(started.promise);
    vi.mocked(stopEnvironmentAction).mockReturnValueOnce(stopping.promise);
    vi.mocked(getEnvironmentActionRun).mockResolvedValue(running);
    render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
    const button = await screen.findByRole('button', { name: 'environment.run' });
    press(button);
    expectWaiting(button);
    expect(startEnvironmentAction).toHaveBeenCalledOnce();
    await started.answer(running);
    expect(button).toHaveTextContent('environment.stop');
    press(button);
    expectWaiting(button);
    expect(stopEnvironmentAction).toHaveBeenCalledOnce();
    vi.mocked(getEnvironmentActionRun).mockResolvedValue(stopped);
    await stopping.answer(stopped);
    expect(button).toHaveTextContent('environment.run');
    expect(button).toHaveFocus();
  });

  it('shows the last finished run with its output, and adopts a newer run from another tab without remounting the panel', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const done = actionRun({ id: 'run-1', state: 'succeeded' });
      const running = actionRun({ id: 'run-2', state: 'running' });
      vi.mocked(getWorkspaceEnvironment)
        .mockResolvedValueOnce({ ...withAction, action_runs: [listed(done)] })
        .mockResolvedValue({ ...withAction, action_runs: [listed(running)] });
      vi.mocked(getEnvironmentActionRun).mockResolvedValue({ ...done, output: 'served' });
      render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
      expect(await screen.findByRole('button', { name: 'environment.run' })).toBeInTheDocument();
      expect(await screen.findByText('served')).toBeInTheDocument();
      expect(getEnvironmentActionRun).toHaveBeenCalledWith('run-1', expect.any(AbortSignal));

      await act(async () => vi.advanceTimersByTimeAsync(30_000));

      expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(2);
      expect(screen.getByRole('button', { name: 'environment.stop' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'environment.run' })).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps a local start newer than a workspace read already in flight', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const done = actionRun({ id: 'run-1', state: 'succeeded' });
      const running = actionRun({ id: 'run-2', state: 'running', output: 'new run' });
      const stale = held<EnvironmentBinding>();
      vi.mocked(getWorkspaceEnvironment)
        .mockResolvedValueOnce({ ...withAction, action_runs: [listed(done)] })
        .mockReturnValueOnce(stale.promise);
      vi.mocked(getEnvironmentActionRun).mockResolvedValue({ ...done, output: 'served' });
      vi.mocked(startEnvironmentAction).mockResolvedValue(running);
      render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
      const runButton = await screen.findByRole('button', { name: 'environment.run' });
      await act(async () => vi.advanceTimersByTimeAsync(30_000));
      expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(2);

      fireEvent.click(runButton);
      expect(await screen.findByText('new run')).toBeInTheDocument();
      await stale.answer({ ...withAction, action_runs: [listed(done)] });

      expect(screen.getByRole('button', { name: 'environment.stop' })).toBeInTheDocument();
      expect(screen.getByText('new run')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not let an older run poll replace a newer listed run', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const first = actionRun({ id: 'run-1', state: 'running' });
      const second = actionRun({ id: 'run-2', state: 'running' });
      const stale = held<typeof first>();
      vi.mocked(getWorkspaceEnvironment)
        .mockResolvedValueOnce({ ...withAction, action_runs: [listed(first)] })
        .mockResolvedValue({ ...withAction, action_runs: [listed(second)] });
      vi.mocked(getEnvironmentActionRun).mockReturnValue(stale.promise);
      vi.mocked(stopEnvironmentAction).mockResolvedValue({ ...second, state: 'stopped' });
      render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
      expect(await screen.findByRole('button', { name: 'environment.stop' })).toBeInTheDocument();
      await act(async () => vi.advanceTimersByTimeAsync(1500));
      expect(getEnvironmentActionRun).toHaveBeenCalledWith('run-1', expect.any(AbortSignal));
      await act(async () => vi.advanceTimersByTimeAsync(3500));
      expect(getWorkspaceEnvironment).toHaveBeenCalledTimes(2);
      await stale.answer({ ...first, state: 'succeeded' });

      fireEvent.click(screen.getByRole('button', { name: 'environment.stop' }));
      await waitFor(() => expect(stopEnvironmentAction).toHaveBeenCalledWith('run-2'));
    } finally {
      vi.useRealTimers();
    }
  });

  it('resends an unanswered start under its key after the panel is opened again', async () => {
    vi.mocked(getWorkspaceEnvironment).mockResolvedValue({ ...withAction, action_runs: [] });
    vi.mocked(startEnvironmentAction)
      .mockReturnValueOnce(new Promise(() => {}))
      .mockResolvedValue(actionRun({ id: 'run-1', state: 'running' }));
    const first = render(
      <WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'environment.run' }));
    await waitFor(() => expect(startEnvironmentAction).toHaveBeenCalledTimes(1));
    first.unmount();
    render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'environment.run' }));
    await waitFor(() => expect(startEnvironmentAction).toHaveBeenCalledTimes(2));
    const [firstKey, secondKey] = vi
      .mocked(startEnvironmentAction)
      .mock.calls.map((call) => call[2]);
    expect(secondKey).toBe(firstKey);
  });

  it('shows why an action did not start, and starts a new run when Run is pressed again', async () => {
    vi.mocked(getWorkspaceEnvironment).mockResolvedValue({ ...withAction, action_runs: [] });
    vi.mocked(startEnvironmentAction)
      .mockResolvedValueOnce(
        actionRun({ id: 'run-1', state: 'failed', output: 'workspace terminal limit reached' }),
      )
      .mockResolvedValue(actionRun({ id: 'run-2', state: 'running' }));
    render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'environment.run' }));
    expect(await screen.findByText('workspace terminal limit reached')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'environment.run' }));
    await waitFor(() => expect(startEnvironmentAction).toHaveBeenCalledTimes(2));
    const keys = vi.mocked(startEnvironmentAction).mock.calls.map((call) => call[2]);
    expect(keys[1]).not.toBe(keys[0]);
  });
});

type StepState = EnvironmentBinding['steps'][number]['state'];
const prepares = (state: StepState) =>
  vi.mocked(getWorkspaceEnvironment).mockResolvedValue({
    ...binding,
    steps: [{ phase: 'setup', state, output: '' }],
  });
const retryButton = () => screen.findByRole('button', { name: 'environment.retryPreparation' });
const later = () => act(() => vi.advanceTimersByTimeAsync(5_000));

describe('a retry', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    prepares('failed');
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  const lost = new APIError('NETWORK_ERROR', 'Connection lost');

  async function retry() {
    render(<WorkspaceEnvironment jobId="job" repo="org/repo" onTerminal={() => {}} />);
    fireEvent.click(await retryButton());
  }

  it('that lost its connection is followed, and shows no failure once it has worked', async () => {
    vi.mocked(retryWorkspaceEnvironment).mockImplementation(async () => {
      prepares('running');
      throw lost;
    });
    await retry();
    // Read again at once, not at the next poll.
    expect(await screen.findByText('environment.status.preparing')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    prepares('succeeded');
    await later();
    expect(screen.getByText('environment.status.ready')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    // Nor when the steps fail later, for a reason of their own.
    prepares('failed');
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(await retryButton()).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each<StepState>(['failed', 'succeeded'])(
    'that the service refused after the steps ran says so when they have %s',
    async (ended) => {
      const answer = held<Awaited<ReturnType<typeof retryWorkspaceEnvironment>>>();
      vi.mocked(retryWorkspaceEnvironment).mockReturnValue(
        answer.promise.then(() => {
          throw new APIError('UNKNOWN_ERROR', 'The host lost its lease', 503);
        }),
      );
      await retry();
      prepares('running');
      await later();
      expect(screen.getByText('environment.status.preparing')).toBeInTheDocument();
      prepares(ended);
      await answer.answer({});
      expect(await screen.findByRole('alert')).toHaveTextContent('The host lost its lease');
      await later();
      expect(screen.getByRole('alert')).toBeInTheDocument();
    },
  );

  it('that is out is read every five seconds, sent once, and holds no other button', async () => {
    vi.mocked(retryWorkspaceEnvironment).mockReturnValue(new Promise(() => {}));
    await retry();
    const reads = () => vi.mocked(getWorkspaceEnvironment).mock.calls.length;
    for (const state of ['running', 'failed', 'succeeded'] as const) {
      prepares(state);
      const before = reads();
      await later();
      expect(reads()).toBeGreaterThan(before);
      expect(screen.getByRole('button', { name: 'environment.editSaved' })).toHaveAttribute(
        'aria-disabled',
        'false',
      );
      if (state !== 'failed') continue;
      // The steps failed again before the answer arrived.
      expect(await retryButton()).toHaveAttribute('aria-disabled', 'true');
      fireEvent.click(await retryButton());
    }
    expect(retryWorkspaceEnvironment).toHaveBeenCalledOnce();
  });
});
