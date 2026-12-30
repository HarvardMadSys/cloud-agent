// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHostPool } from '@/lib/api/admin';
import { chooseOption } from '@/components/ui/__tests__/select';
import { typeServerName } from '@/test/compute';
import { deferred } from '@/test/deferred';

import {
  answerPool,
  capacity,
  history,
  historyPoint,
  host,
  inventory,
  mocked,
  pool,
  resetCalls,
  RUNNER_A_EPOCH,
  setDocumentHidden,
} from '../poolTestFixtures';
import { chooseAction, openServer, serverShown } from './serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: async () => (await import('@/test/settings')).configurationOf(),
}));
vi.mock('@/lib/api/compute', { spy: true });

describe('capacity panel', () => {
  beforeEach(() => {
    resetCalls();
    answerPool(pool([host({ capacity: capacity() })]));
  });

  afterEach(() => {
    cleanup();
    setDocumentHidden(false);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("reads only the open server's history", async () => {
    answerPool(
      pool([
        host({ host: 'runner-a', labels: { physical_host: 'box-a' }, capacity: capacity() }),
        host({ host: 'runner-b', labels: { physical_host: 'box-b' }, capacity: capacity() }),
      ]),
    );
    openServer('runner-b');

    await serverShown('box-b');
    expect(screen.queryByText('box-a')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('runner-b', '1h', expect.anything()),
    );
    expect(mocked.history).not.toHaveBeenCalledWith('runner-a', '1h', expect.anything());
  });

  it('opens on one hour of history and switches window on request', async () => {
    openServer();
    await serverShown();

    // A healthy single-source sandbox count is not repeated under the curves.
    expect(within(screen.getByLabelText('Work')).getByText('3 running · 7 stopped')).toBeVisible();
    expect(screen.getByText('Sandbox containers')).not.toBeVisible();
    expect(screen.getByText('example-agent-kata')).not.toBeVisible();

    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('runner-a', '1h', expect.anything()),
    );
    expect(await screen.findByRole('img', { name: 'CPU usage (%)' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Memory usage (%)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Last 1h' })).toHaveAttribute('aria-pressed', 'true');
    // Sampling implementation details stay out of the charts' surroundings.
    expect(screen.queryByText(/^Oldest observation:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Bucket:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Each point is one observation/)).not.toBeInTheDocument();
    expect(screen.queryByText(/CPU averages the interval/)).not.toBeInTheDocument();
    // A control plane that defines no runtime settings offers no settings section.
    expect(screen.queryByRole('heading', { name: 'Sandbox' })).not.toBeInTheDocument();

    mocked.history.mockResolvedValue(
      history({ points: [historyPoint(0, 88), historyPoint(1, 89)] }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Last 6h' }));

    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('runner-a', '6h', expect.anything()),
    );
    // Only the CPU curve reached 89; the memory fixture stays where it was.
    expect((await screen.findAllByText(/Highest observed in range: 89.0%/)).length).toBe(1);
  });

  it('says once that the figures of a silent server are old', async () => {
    answerPool(
      pool([
        host({
          status: 'offline',
          seconds_since_seen: 600,
          capacity: capacity({ sample_age_seconds: 600, freshness: 'stale' }),
        }),
      ]),
    );
    openServer();
    await serverShown();
    expect(screen.getByText('Last reported 10m ago')).toBeVisible();
    // The last count stays, and says on hover that it is the last.
    const last = within(screen.getByLabelText('Work')).getByText('3 running · 7 stopped');
    expect(last.title).toMatch(/last reported, not the current count/);
    expect(screen.getByText('Sandbox containers')).not.toBeVisible();
    const old = screen
      .getAllByText(/stale|expired|excluded/i)
      .filter((it) => it.closest('[hidden]') === null);
    expect(old.map((it) => it.textContent)).toEqual([
      'The last observation is stale, so the curve stops before now.',
    ]);
  });

  it('lets an operator read the other enrollment behind one physical server', async () => {
    // A physical row can be two deployments, and they are never added: each
    // keeps its own curve, and the operator says which one they meant.
    answerPool(
      pool([
        host({
          host: 'gpu-box-kata',
          labels: { physical_host: 'gpu-box' },
          capacity: capacity({ sample_age_seconds: 5 }),
        }),
        host({
          host: 'gpu-box-runc',
          labels: { physical_host: 'gpu-box' },
          sandbox_runtime: 'runc',
          capacity_epoch: '33333333-3333-4333-8333-333333333333',
          capacity: capacity({
            sample_age_seconds: 400,
            freshness: 'stale',
            cpu_percent: 95,
            inventory: inventory({ namespace: 'example-agent-runc', running: 1, stopped: 2 }),
          }),
        }),
      ]),
    );
    openServer('gpu-box-kata');
    await serverShown('gpu-box');

    // Why the count is partial is on the page, since a phone has nothing to point with.
    expect(
      screen.getByText(/^Expired observations are excluded from the total: gpu-box-runc\./),
    ).toBeVisible();

    // The default is the enrollment the row's own numbers came from.
    const switcher = await screen.findByLabelText('Curve source');
    expect(switcher).toHaveTextContent('gpu-box-kata');
    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('gpu-box-kata', '1h', expect.anything()),
    );

    mocked.history.mockClear();
    mocked.history.mockResolvedValue(
      history({ host: 'gpu-box-runc', capacity_epoch: '33333333-3333-4333-8333-333333333333' }),
    );
    chooseOption(switcher, 'gpu-box-runc');

    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('gpu-box-runc', '1h', expect.anything()),
    );
    // Switching sources is not a re-enrollment.
    expect(screen.queryByText(/re-enrolled/)).not.toBeInTheDocument();
    // The curve is drawn under the window and generation it was asked for.
    expect((await screen.findAllByRole('img', { name: 'CPU usage (%)' })).length).toBeGreaterThan(
      0,
    );
  });

  it('leaves a slow history read to answer, and says that it loads until then', async () => {
    vi.useFakeTimers();
    const slow = deferred<never>();
    mocked.history.mockReturnValue(slow.promise);
    openServer();
    await serverShown();
    await act(() => vi.advanceTimersByTimeAsync(45_000));
    expect(mocked.history).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Loading history…')).toBeVisible();
    await act(async () => slow.reject(new Error('History unavailable')));
    expect(screen.getByText(/History unavailable/)).toBeVisible();
    expect(screen.queryByText('Loading history…')).not.toBeInTheDocument();
  });

  it('discards a history answer that no longer matches the open panel', async () => {
    // A response for the previous window, carrying the previous generation,
    // lands after the operator has moved on. Drawing it would put one
    // machine's curve under another's title.
    mocked.history.mockImplementation(async (_host: string) =>
      history({ capacity_epoch: '22222222-2222-4222-8222-222222222222' }),
    );
    openServer();
    await serverShown();

    await waitFor(() => expect(mocked.history).toHaveBeenCalled());
    // Nothing that arrived is shown, because nothing that arrived matches.
    await waitFor(() =>
      expect(screen.queryByText(/Highest observed in range/)).not.toBeInTheDocument(),
    );
    expect(
      await screen.findByText(/No history is available for this server yet/),
    ).toBeInTheDocument();
  });

  it('drops the cached curve and says so when the host re-enrolls', async () => {
    vi.useFakeTimers();
    let epoch = RUNNER_A_EPOCH;
    let cpu = 10;
    mocked.history.mockImplementation(async () =>
      history({
        capacity_epoch: epoch,
        points: [historyPoint(0, cpu), historyPoint(1, cpu)],
      }),
    );
    openServer();
    await serverShown();
    await vi.waitFor(() =>
      expect(screen.getAllByText(/Highest observed in range: 10.0%/).length).toBe(1),
    );

    epoch = '33333333-3333-4333-8333-333333333333';
    cpu = 90;
    answerPool(pool([host({ capacity_epoch: epoch, capacity: capacity() })]));
    await vi.advanceTimersByTimeAsync(30_000);

    await vi.waitFor(() =>
      expect(screen.getByText(/history restarts from the new enrollment/)).toBeInTheDocument(),
    );
    await vi.waitFor(() =>
      expect(screen.getAllByText(/Highest observed in range: 90.0%/).length).toBe(1),
    );
  });

  it('polls the curves, pauses both channels while the page is hidden, and stops on another tab', async () => {
    vi.useFakeTimers();
    const { showTab } = openServer();
    await serverShown();
    await vi.waitFor(() => expect(mocked.history).toHaveBeenCalledTimes(1));
    const poolCalls = mocked.list.mock.calls.length;

    setDocumentHidden(true);
    await vi.advanceTimersByTimeAsync(90_000);
    expect(mocked.history).toHaveBeenCalledTimes(1);
    expect(mocked.list).toHaveBeenCalledTimes(poolCalls);

    // Becoming visible again refreshes immediately rather than waiting out the
    // rest of an interval that ran while nobody was looking.
    setDocumentHidden(false);
    fireEvent(document, new Event('visibilitychange'));
    await vi.waitFor(() => expect(mocked.history).toHaveBeenCalledTimes(2));
    expect(mocked.list.mock.calls.length).toBeGreaterThan(poolCalls);

    // Another tab of the server does not poll its history.
    showTab('settings');
    await vi.advanceTimersByTimeAsync(90_000);
    expect(mocked.history).toHaveBeenCalledTimes(2);

    // Back on it, the curves are read again behind the ones that show.
    mocked.history.mockReturnValue(new Promise(() => {}));
    showTab('overview');
    await vi.waitFor(() => expect(mocked.history).toHaveBeenCalledTimes(3));
    expect(screen.queryByText('Refreshing history…')).not.toBeInTheDocument();
  });

  it('keeps the enrollment it fell back to when nothing was measured yet', async () => {
    // Neither enrollment has reported capacity, so the panel opens on the
    // representative one. When the other starts reporting, the curve must not
    // follow it: the operator opened a server, not "whichever machine answers
    // next".
    vi.useFakeTimers();
    const onBox = (name: string, epoch: string, measured: boolean) =>
      host({
        host: name,
        labels: { physical_host: 'box' },
        capacity_epoch: epoch,
        capacity: measured ? capacity() : null,
      });
    answerPool(pool([onBox('box-a', 'epoch-a', false), onBox('box-b', 'epoch-b', false)]));
    mocked.history.mockImplementation(async (name: string) =>
      history({ host: name, capacity_epoch: name === 'box-b' ? 'epoch-b' : 'epoch-a' }),
    );
    openServer('box-a');
    await serverShown('box');
    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything()),
    );

    // box-b is the first to report; the choice made at open still stands.
    mocked.history.mockClear();
    answerPool(pool([onBox('box-a', 'epoch-a', false), onBox('box-b', 'epoch-b', true)]));
    await act(async () => vi.advanceTimersByTimeAsync(30_000));

    expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
    expect(mocked.history).not.toHaveBeenCalledWith('box-b', '1h', expect.anything());
  });

  it('does not offer a removed enrollment as a curve source', async () => {
    // One live environment and one that has been removed, sharing a physical
    // name. The retired row is not an alternative to switch to: showing it is
    // what turned this control into the server's own name with a suffix.
    answerPool(
      pool([
        host({
          host: 'rtx6000b-kata',
          labels: { physical_host: 'rtx6000b' },
          capacity: capacity(),
        }),
        host({
          host: 'rtx6000b',
          labels: { physical_host: 'rtx6000b' },
          status: 'disabled',
          capacity: null,
        }),
      ]),
    );
    openServer('rtx6000b-kata');

    await serverShown('rtx6000b');

    // One enrollment is not a choice, so neither the control nor the identity
    // is shown: the heading above already names the server, and the enrollment
    // name differs from it only by a suffix.
    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('rtx6000b-kata', '1h', expect.anything()),
    );
    expect(screen.queryByLabelText('Curve source')).not.toBeInTheDocument();
    expect(screen.queryByText(/^Curve:/)).not.toBeInTheDocument();
  });

  it('moves off a source that is removed while the panel is open', async () => {
    // The operator had selected the second environment; it is removed a poll
    // later. The panel must fall back to a live one rather than keep asking
    // for the history of an enrollment it no longer offers.
    vi.useFakeTimers();
    const onBox = (name: string, status: string, sampledAt: string) =>
      host({
        host: name,
        labels: { physical_host: 'box' },
        status,
        capacity: capacity({ sampled_at: sampledAt }),
      });
    answerPool(
      pool([
        onBox('box-a', 'online', '2026-09-11T12:34:30Z'),
        onBox('box-b', 'online', '2026-09-11T12:34:00Z'),
      ]),
    );
    mocked.history.mockImplementation(async (name: string) => history({ host: name }));
    openServer('box-a');

    await serverShown('box');
    await vi.waitFor(() => expect(screen.getByLabelText('Curve source')).toBeInTheDocument());
    chooseOption(screen.getByLabelText('Curve source'), 'box-b');
    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('box-b', '1h', expect.anything()),
    );
    // A read that has not been drawn counts as under way, and the poll waits for it.
    await act(async () => {});

    mocked.history.mockClear();
    answerPool(
      pool([
        onBox('box-a', 'online', '2026-09-11T12:34:30Z'),
        host({
          host: 'box-b',
          labels: { physical_host: 'box' },
          status: 'disabled',
          capacity: null,
        }),
      ]),
    );
    await act(() => vi.advanceTimersByTimeAsync(30_000));

    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything()),
    );
    await act(async () => {});
    // The history is read as often as the list, so the read due with this answer may still name
    // the removed source. The next one does not.
    mocked.history.mockClear();
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
    expect(mocked.history).not.toHaveBeenCalledWith('box-b', '1h', expect.anything());
    expect(screen.queryByLabelText('Curve source')).not.toBeInTheDocument();
  });
});

describe('polling and actions', () => {
  beforeEach(() => {
    resetCalls();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('keeps the last good pool when refreshes fail, and expires its reading locally', async () => {
    vi.useFakeTimers();
    const clock = { ms: 1_000 };
    const spy = vi.spyOn(performance, 'now').mockImplementation(() => clock.ms);
    try {
      mocked.list.mockResolvedValueOnce(
        pool([host({ capacity: capacity({ sample_age_seconds: 12, freshness: 'fresh' }) })]),
      );
      openServer();
      await serverShown();
      expect(screen.queryByText(/The last observation is stale/)).not.toBeInTheDocument();

      mocked.list.mockRejectedValue(new Error('gateway down'));
      clock.ms += 30_000;
      await vi.advanceTimersByTimeAsync(30_000);

      // Stale numbers are a smaller lie than an empty page — but unlabelled
      // stale numbers are the lie, so the failure is stated.
      await serverShown();
      expect(screen.getByText('37%')).toBeInTheDocument();
      expect(screen.queryByText('gateway down')).not.toBeInTheDocument();
      expect(screen.getByText(/Refresh failed/)).toBeInTheDocument();

      // The server's `freshness` describes the moment it answered. Two minutes
      // of failing polls later the reading is 132 seconds old, and the page must
      // stop presenting it as current even though it no longer shows a live age.
      clock.ms += 90_000;
      await vi.advanceTimersByTimeAsync(90_000);

      expect(screen.getByText(/The last observation is stale/)).toBeInTheDocument();
    } finally {
      spy.mockRestore();
    }
  });

  it('keeps the error and its Retry while polls fail with no pool to show', async () => {
    vi.useFakeTimers();
    // The first poll replaces a first read that never answers.
    mocked.list.mockReturnValueOnce(new Promise(() => {}));
    mocked.list.mockRejectedValue(new Error('gateway down'));
    openServer();
    for (let poll = 0; poll < 2; poll += 1) {
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(screen.getByText('gateway down')).toBeInTheDocument();
      expect(screen.queryByText(/Refresh failed/)).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Loading server')).not.toBeInTheDocument();
    }
    answerPool(pool([host()]));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await act(() => vi.advanceTimersByTimeAsync(0));
    await serverShown();
    expect(screen.queryByText('gateway down')).not.toBeInTheDocument();
  });

  it('pins the curve source when the panel opens rather than following the newest reporter', async () => {
    // Two environments behind one physical name, both reporting. Left to pick
    // the newest fresh observation on every poll, the curve would swap between
    // them whenever they alternated — under one title, with no operator action
    // — and the epoch check would call the swap a re-enrollment.
    vi.useFakeTimers();
    // The source the row shows is the one sampled most recently, so the two
    // polls below swap which environment that is.
    const onBoxAt = (name: string, sampledAt: string, cpu: number) =>
      host({
        host: name,
        labels: { physical_host: 'box' },
        capacity: capacity({ sample_age_seconds: 5, cpu_percent: cpu, sampled_at: sampledAt }),
      });
    answerPool(
      pool([
        onBoxAt('box-a', '2026-09-11T12:34:30Z', 11),
        onBoxAt('box-b', '2026-09-11T12:34:00Z', 22),
      ]),
    );
    mocked.history.mockImplementation(async (name: string) => history({ host: name }));
    openServer('box-a');
    await serverShown('box');
    await vi.waitFor(() => {
      expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
      expect(screen.getByLabelText('Curve source')).toHaveTextContent('box-a');
    });

    // box-b becomes the newest reporter on the next poll.
    mocked.history.mockClear();
    answerPool(
      pool([
        onBoxAt('box-a', '2026-09-11T12:30:00Z', 11),
        onBoxAt('box-b', '2026-09-11T12:34:30Z', 22),
      ]),
    );
    await act(async () => vi.advanceTimersByTimeAsync(30_000));

    expect(screen.getByLabelText('Curve source')).toHaveTextContent('box-a');
    expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
    expect(mocked.history).not.toHaveBeenCalledWith('box-b', '1h', expect.anything());
  });

  it('does not let a poll issued before an action overwrite the action result', async () => {
    vi.useFakeTimers();
    mocked.list.mockResolvedValueOnce(pool([host()]));
    openServer();
    await serverShown();

    // A poll starts and hangs.
    let landPoll: (value: AgentRunnerHostPool) => void = () => {};
    mocked.list.mockImplementationOnce(
      () =>
        new Promise<AgentRunnerHostPool>((resolve) => {
          landPoll = resolve;
        }),
    );
    await vi.advanceTimersByTimeAsync(30_000);

    // The action answers first.
    mocked.remove.mockResolvedValue(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 1 })]),
    );
    await chooseAction('Remove server');
    typeServerName(screen.getByRole('dialog'), 'runner-a');
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await vi.waitFor(() =>
      expect(screen.getByRole('button', { name: 'Keep server' })).toBeInTheDocument(),
    );

    // The older read lands afterwards and must be discarded.
    landPoll(pool([host()]));
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByRole('button', { name: 'Keep server' })).toBeInTheDocument();
  });
});
