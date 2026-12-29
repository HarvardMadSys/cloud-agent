// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { MODEL_CONNECTIONS_CHANGED } from '@/lib/api/modelConnectionEvents';
import { RETURN_DEDUPE_MS, RETURN_REFRESH_MS, useComposerConfig } from './useComposerConfig';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { REPOSITORIES_RECHECK_MS, SOURCE_CONTROL_RECHECK_MS } from '../sourceControlRecovery';
import { agentConfig } from '@/test/connectionConfig';
import { deferred } from '@/test/deferred';

vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));

/** A config told apart by its one repository. */
function snapshot(model: string): AgentConfigApi {
  return agentConfig({
    repos: [model],
    runtimes: ['codex'],
    github_connected: false,
    github_install_url: null,
  });
}

function useScreen(recheckMs: number | null = null) {
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  const [error, setError] = useState<unknown>(null);
  const reading = useComposerConfig(
    setConfig,
    (cause) => {
      setConfig(null);
      setError(cause);
    },
    recheckMs,
  );
  return { config, error, ...reading };
}

beforeEach(() => {
  vi.mocked(getAgentConfig).mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('a saved connection refresh supersedes the mount response, even when the mount finishes last', async () => {
  const old = deferred<AgentConfigApi>();
  const saved = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig).mockReturnValueOnce(old.promise).mockReturnValueOnce(saved.promise);
  const { result } = renderHook(useScreen);
  act(() => window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED)));
  await act(async () => saved.resolve(snapshot('new-model')));
  expect(result.current.config?.repos).toEqual(['new-model']);
  await act(async () => old.resolve(snapshot('removed-model')));
  expect(result.current.config?.repos).toEqual(['new-model']);
  expect(result.current.loading).toBe(false);
});

it('a late failure cannot erase a newer config from another tab', async () => {
  const old = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig)
    .mockReturnValueOnce(old.promise)
    .mockResolvedValue(snapshot('new-model'));
  const { result } = renderHook(useScreen);
  act(() => window.dispatchEvent(new StorageEvent('storage', { key: MODEL_CONNECTIONS_CHANGED })));
  await waitFor(() => expect(result.current.config?.repos).toEqual(['new-model']));
  await act(async () => old.reject(new Error('old outage')));
  expect(result.current.error).toBeNull();
  expect(result.current.config?.repos).toEqual(['new-model']);
});

function returnToTab() {
  document.dispatchEvent(new Event('visibilitychange'));
  window.dispatchEvent(new Event('focus'));
}

it('returning from provider setup refreshes choices and unmount fences a pending read', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  const next = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig).mockResolvedValueOnce(snapshot('first')).mockReturnValue(next.promise);
  const loaded = vi.fn();
  const { unmount } = renderHook(() => useComposerConfig(loaded, vi.fn()));
  await waitFor(() => expect(loaded).toHaveBeenCalledTimes(1));
  // Setting up a provider elsewhere takes longer than the throttle on returns.
  vi.setSystemTime(Date.now() + RETURN_REFRESH_MS);
  act(() => window.dispatchEvent(new Event('focus')));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  unmount();
  await act(async () => next.resolve(snapshot('late')));
  expect(loaded).toHaveBeenCalledTimes(1);
});

it('one return to the tab reads the choices once, however many events announce it', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('choices'));
  const loaded = vi.fn();
  renderHook(() => useComposerConfig(loaded, vi.fn()));
  await waitFor(() => expect(loaded).toHaveBeenCalledTimes(1));
  vi.setSystemTime(Date.now() + RETURN_REFRESH_MS);
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  await waitFor(() => expect(loaded).toHaveBeenCalledTimes(2));
  // That read answered the return, so switching windows again reads nothing.
  act(() => window.dispatchEvent(new Event('focus')));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
});

it('a return soon after a read waits for the window, while a changed connection or a refresh reads at once', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('choices'));
  const { result } = renderHook(() => useScreen());
  await waitFor(() => expect(result.current.loading).toBe(false));
  vi.setSystemTime(Date.now() + RETURN_REFRESH_MS - 1);
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(1);
  act(() => window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED)));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  await waitFor(() => expect(result.current.refreshing).toBe(false));
  await act(async () => {
    await result.current.refresh({ fresh: true });
  });
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
  vi.setSystemTime(Date.now() + RETURN_REFRESH_MS);
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(4);
});

it('after a failed read, the next return reads again at once', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.mocked(getAgentConfig)
    .mockRejectedValueOnce(new Error('outage'))
    .mockResolvedValue(snapshot('recovered'));
  const { result } = renderHook(() => useScreen());
  await waitFor(() => expect(result.current.error).not.toBeNull());
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  await waitFor(() => expect(result.current.config?.repos).toEqual(['recovered']));
});

it('after a later read fails, a return inside the window reads again', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.mocked(getAgentConfig)
    .mockResolvedValueOnce(snapshot('choices'))
    .mockRejectedValueOnce(new Error('outage'))
    .mockResolvedValue(snapshot('recovered'));
  const { result } = renderHook(() => useScreen());
  await waitFor(() => expect(result.current.config?.repos).toEqual(['choices']));
  vi.setSystemTime(Date.now() + 5_000);
  act(() => window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED)));
  // Like the composers, this screen clears its choices when that read fails.
  await waitFor(() => expect(result.current.error).not.toBeNull());
  expect(result.current.config).toBeNull();
  vi.setSystemTime(Date.now() + 5_000);
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
  await waitFor(() => expect(result.current.config?.repos).toEqual(['recovered']));
});

it('visibilitychange and then focus make one read while focus comes within RETURN_DEDUPE_MS, and a later return reads again', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.mocked(getAgentConfig)
    .mockResolvedValueOnce(snapshot('choices'))
    .mockReturnValueOnce(deferred<AgentConfigApi>().promise)
    .mockResolvedValue(snapshot('next'));
  const { result } = renderHook(() => useScreen());
  await waitFor(() => expect(result.current.config?.repos).toEqual(['choices']));
  vi.setSystemTime(Date.now() + RETURN_REFRESH_MS);
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  // On a busy or just-woken machine, focus can trail visibilitychange.
  vi.setSystemTime(Date.now() + RETURN_DEDUPE_MS - 1);
  act(() => window.dispatchEvent(new Event('focus')));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  // Past the dedupe window, a return replaces the read still on its way.
  vi.setSystemTime(Date.now() + 1);
  act(() => window.dispatchEvent(new Event('focus')));
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
  await waitFor(() => expect(result.current.config?.repos).toEqual(['next']));
});

/**
 * A good read, then a read for a connection saved in another tab that does not
 * answer, and the owner back RETURN_DEDUPE_MS later: inside the 30 s window.
 */
async function returnWhileAReadHangs() {
  vi.useFakeTimers({ toFake: ['Date'] });
  const hung = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig)
    .mockResolvedValueOnce(snapshot('choices'))
    .mockReturnValueOnce(hung.promise)
    .mockResolvedValue(snapshot('current'));
  const { result } = renderHook(() => useScreen());
  await waitFor(() => expect(result.current.config?.repos).toEqual(['choices']));
  vi.setSystemTime(Date.now() + 5_000);
  act(() => window.dispatchEvent(new StorageEvent('storage', { key: MODEL_CONNECTIONS_CHANGED })));
  vi.setSystemTime(Date.now() + RETURN_DEDUPE_MS);
  act(returnToTab);
  return { hung, result };
}

it.each(['answer', 'failure'] as const)(
  "the replaced read's late %s changes nothing, and leaves the window as the new read set it",
  async (outcome) => {
    const { hung, result } = await returnWhileAReadHangs();
    // The return replaces the hung read, even inside the 30 s window.
    expect(getAgentConfig).toHaveBeenCalledTimes(3);
    // The composer stops refreshing (TaskComposer disables Run meanwhile)
    // before the hung read answers.
    await waitFor(() => expect(result.current.config?.repos).toEqual(['current']));
    expect(result.current.refreshing).toBe(false);
    await act(async () => {
      if (outcome === 'answer') hung.resolve(snapshot('stale'));
      else hung.reject(new Error('gave up at last'));
    });
    expect(result.current.config?.repos).toEqual(['current']);
    expect(result.current.error).toBeNull();
    expect(result.current.refreshing).toBe(false);
    // Only a failure of the latest read reopens the window.
    vi.setSystemTime(Date.now() + 5_000);
    act(returnToTab);
    expect(getAgentConfig).toHaveBeenCalledTimes(3);
  },
);

it('the window counts from when the good read was sent, not from when its answer came', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  const slow = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig).mockReturnValueOnce(slow.promise).mockResolvedValue(snapshot('next'));
  const { result } = renderHook(() => useScreen());
  const sent = Date.now();
  vi.setSystemTime(sent + 20_000);
  await act(async () => slow.resolve(snapshot('slow')));
  expect(result.current.config?.repos).toEqual(['slow']);
  vi.setSystemTime(sent + RETURN_REFRESH_MS - 1);
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(1);
  // Its choices are 30 s old now, though they arrived only 10 s ago.
  vi.setSystemTime(sent + RETURN_REFRESH_MS);
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  await waitFor(() => expect(result.current.config?.repos).toEqual(['next']));
});

it('waits for a slow recovery poll across timer ticks and applies its successful response', async () => {
  vi.useFakeTimers();
  const mount = deferred<AgentConfigApi>();
  const slow = deferred<AgentConfigApi>();
  const next = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig)
    .mockReturnValueOnce(mount.promise)
    .mockReturnValueOnce(slow.promise)
    .mockReturnValue(next.promise);
  const { result } = renderHook(() => useScreen(SOURCE_CONTROL_RECHECK_MS));
  await act(async () => mount.resolve(snapshot('before-recovery')));
  await act(async () => vi.advanceTimersByTimeAsync(SOURCE_CONTROL_RECHECK_MS));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(SOURCE_CONTROL_RECHECK_MS * 3));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  expect(result.current.refreshing).toBe(true);
  await act(async () => slow.resolve(snapshot('recovered')));
  expect(result.current.config?.repos).toEqual(['recovered']);
  expect(result.current.refreshing).toBe(false);
  await act(async () => vi.advanceTimersByTimeAsync(SOURCE_CONTROL_RECHECK_MS));
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
});

it('connection change supersedes a pending recovery poll without letting its stale completion unblock another poll', async () => {
  vi.useFakeTimers();
  const mount = deferred<AgentConfigApi>();
  const slow = deferred<AgentConfigApi>();
  const changed = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig)
    .mockReturnValueOnce(mount.promise)
    .mockReturnValueOnce(slow.promise)
    .mockReturnValue(changed.promise);
  const { result } = renderHook(() => useScreen(SOURCE_CONTROL_RECHECK_MS));
  await act(async () => mount.resolve(snapshot('before-change')));
  await act(async () => vi.advanceTimersByTimeAsync(SOURCE_CONTROL_RECHECK_MS));
  act(() => window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED)));
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
  await act(async () => slow.resolve(snapshot('stale-model')));
  await act(async () => vi.advanceTimersByTimeAsync(SOURCE_CONTROL_RECHECK_MS * 2));
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
  expect(result.current.config?.repos).toEqual(['before-change']);
  expect(result.current.refreshing).toBe(true);
  await act(async () => changed.resolve(snapshot('changed-model')));
  expect(result.current.config?.repos).toEqual(['changed-model']);
  expect(result.current.refreshing).toBe(false);
});

it('a poll for more repositories holds no control, and leaves a failure to the next one', async () => {
  vi.useFakeTimers();
  const poll = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig)
    .mockResolvedValueOnce(snapshot('kept'))
    .mockReturnValueOnce(poll.promise)
    .mockResolvedValue(snapshot('now'));
  const { result } = renderHook(() => useScreen(REPOSITORIES_RECHECK_MS));
  await act(async () => vi.advanceTimersByTimeAsync(REPOSITORIES_RECHECK_MS));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  expect(result.current.refreshing).toBe(false);
  await act(async () => poll.reject(new Error('down')));
  expect(result.current.error).toBeNull();
  expect(result.current.config?.repos).toEqual(['kept']);
  await act(async () => vi.advanceTimersByTimeAsync(REPOSITORIES_RECHECK_MS));
  expect(result.current.config?.repos).toEqual(['now']);
});

it('says so once a list still being read fails to load again and again, and stops', async () => {
  vi.useFakeTimers();
  vi.mocked(getAgentConfig)
    .mockResolvedValueOnce(snapshot('kept'))
    .mockRejectedValue(new Error('down'));
  const { result, rerender } = renderHook(({ paceMs }) => useScreen(paceMs), {
    initialProps: { paceMs: REPOSITORIES_RECHECK_MS as number | null },
  });
  const poll = () => act(async () => vi.advanceTimersByTimeAsync(REPOSITORIES_RECHECK_MS));
  await poll();
  await poll();
  expect(result.current.error).toBeNull();
  // A read that succeeds starts the count again.
  vi.mocked(getAgentConfig).mockResolvedValueOnce(snapshot('kept'));
  await poll();
  await poll();
  await poll();
  expect(result.current.config?.repos).toEqual(['kept']);
  await poll();
  expect(result.current.error).toEqual(new Error('down'));
  expect(result.current.config).toBeNull();
  rerender({ paceMs: null });
  await poll();
  expect(getAgentConfig).toHaveBeenCalledTimes(7);
});

it('a return to the tab asks again a GitHub that failed, and a poll does not', async () => {
  vi.useFakeTimers();
  vi.mocked(getAgentConfig).mockResolvedValue({
    ...snapshot('kept'),
    github_connected: true,
    repos_incomplete: true,
  });
  renderHook(() => useScreen(REPOSITORIES_RECHECK_MS));
  await act(async () => vi.advanceTimersByTimeAsync(REPOSITORIES_RECHECK_MS));
  expect(getAgentConfig).toHaveBeenLastCalledWith({});
  await act(async () => vi.advanceTimersByTimeAsync(RETURN_DEDUPE_MS));
  act(returnToTab);
  expect(getAgentConfig).toHaveBeenLastCalledWith({ retry: true });
});

function useReusingScreen(account = 'acct_1') {
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  const reading = useComposerConfig(setConfig, () => setConfig(null), null, account);
  return { config, ...reading };
}

it('a composer that mounts soon after another takes its answer without reading', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('kept'));
  const first = renderHook(useReusingScreen);
  await waitFor(() => expect(first.result.current.config?.repos).toEqual(['kept']));
  first.unmount();

  const second = renderHook(useReusingScreen);

  expect(second.result.current.config?.repos).toEqual(['kept']);
  expect(second.result.current.loading).toBe(false);
  expect(getAgentConfig).toHaveBeenCalledOnce();
});

it('a composer that did not ask to reuse an answer reads on mount', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('kept'));
  const first = renderHook(useReusingScreen);
  await waitFor(() => expect(first.result.current.config).not.toBeNull());
  first.unmount();

  renderHook(useScreen);

  expect(getAgentConfig).toHaveBeenCalledTimes(2);
});

it('reads again once the kept answer is older than a return to the tab allows', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('kept'));
  const first = renderHook(useReusingScreen);
  await waitFor(() => expect(first.result.current.config).not.toBeNull());
  first.unmount();
  vi.setSystemTime(Date.now() + RETURN_REFRESH_MS + 1);

  renderHook(useReusingScreen);

  expect(getAgentConfig).toHaveBeenCalledTimes(2);
});

it('a changed connection drops the kept answer, with no composer mounted', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('kept'));
  const first = renderHook(useReusingScreen);
  await waitFor(() => expect(first.result.current.config).not.toBeNull());
  first.unmount();
  window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED));

  renderHook(useReusingScreen);

  expect(getAgentConfig).toHaveBeenCalledTimes(2);
});

it('a failed read is not kept for the next composer', async () => {
  vi.mocked(getAgentConfig)
    .mockResolvedValueOnce(snapshot('kept'))
    .mockRejectedValueOnce(new Error('down'))
    .mockResolvedValue(snapshot('again'));
  const first = renderHook(useReusingScreen);
  await waitFor(() => expect(first.result.current.config).not.toBeNull());
  await act(async () => {
    await first.result.current.refresh();
  });
  first.unmount();

  const second = renderHook(useReusingScreen);

  await waitFor(() => expect(second.result.current.config?.repos).toEqual(['again']));
  expect(getAgentConfig).toHaveBeenCalledTimes(3);
});

it('never hands one account the answer kept for another', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('kept'));
  const first = renderHook(() => useReusingScreen('acct_1'));
  await waitFor(() => expect(first.result.current.config).not.toBeNull());
  first.unmount();

  const second = renderHook(() => useReusingScreen('acct_2'));

  expect(second.result.current.config).toBeNull();
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
});

/** The new-task page's reading, with everything `onLoaded` was told, in order. */
function useConfirmingScreen(account = 'acct_1') {
  const [loads, setLoads] = useState<[repos: string[], provisional: boolean][]>([]);
  const reading = useComposerConfig(
    (config, provisional) => setLoads((before) => [...before, [config.repos, provisional]]),
    () => undefined,
    null,
    account,
    true,
  );
  return { loads, ...reading };
}

async function keepAnswer(repo: string) {
  vi.mocked(getAgentConfig).mockResolvedValueOnce(snapshot(repo));
  const first = renderHook(() => useReusingScreen());
  await waitFor(() => expect(first.result.current.config).not.toBeNull());
  first.unmount();
}

it('confirming takes the last answer at once, however old, and reads behind it', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  await keepAnswer('kept');
  vi.setSystemTime(Date.now() + 60 * RETURN_REFRESH_MS);
  const now = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig).mockReturnValue(now.promise);

  const { result } = renderHook(() => useConfirmingScreen());

  expect(result.current.loads).toEqual([[['kept'], true]]);
  expect(result.current.loading).toBe(false);
  expect(result.current.refreshing).toBe(true);
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
  await act(async () => now.resolve(snapshot('now')));
  expect(result.current.loads).toEqual([
    [['kept'], true],
    [['now'], false],
  ]);
  expect(result.current.refreshing).toBe(false);
});

it('confirming reads behind an answer of a moment ago too', async () => {
  await keepAnswer('kept');
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('now'));
  const { result } = renderHook(() => useConfirmingScreen());
  await waitFor(() => expect(result.current.loads.at(-1)).toEqual([['now'], false]));
  expect(getAgentConfig).toHaveBeenCalledTimes(2);
});

it('waits for its own answer once the session has ended or changed', async () => {
  await keepAnswer('kept');
  clearAccountResources();
  vi.mocked(getAgentConfig).mockResolvedValue(snapshot('now'));
  const { result } = renderHook(() => useConfirmingScreen());
  expect(result.current.loads).toEqual([]);
  expect(result.current.loading).toBe(true);
  await waitFor(() => expect(result.current.loads).toEqual([[['now'], false]]));
});

it('does not keep an answer given while GitHub could not be loaded', async () => {
  vi.mocked(getAgentConfig).mockResolvedValueOnce(
    agentConfig({ ...snapshot('kept'), github_load_status: 'unavailable' }),
  );
  const first = renderHook(() => useReusingScreen());
  await waitFor(() => expect(first.result.current.config).not.toBeNull());
  first.unmount();
  vi.mocked(getAgentConfig).mockReturnValue(deferred<AgentConfigApi>().promise);
  const { result } = renderHook(() => useConfirmingScreen());
  expect(result.current.loads).toEqual([]);
});
