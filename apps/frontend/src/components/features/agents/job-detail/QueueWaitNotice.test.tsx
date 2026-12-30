// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getQueueStatus } from '@/lib/api/queueStatus';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { DeferredQueueStallNotice } from './DeferredQueueStallNotice';
// Loaded on first use: here before the first test, so that no wait includes it.
import './QueueStallNotice';
import { QUEUE_STATUS_POLL_MS, QueueWaitNotice } from './QueueWaitNotice';

vi.mock('@/lib/api/queueStatus', () => ({ getQueueStatus: vi.fn() }));

beforeEach(() => {
  localStorage.clear();
  vi.mocked(getQueueStatus).mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function notice(waiting: boolean, jobId = 'ajob_1') {
  return (
    <LocaleProvider>
      <QueueWaitNotice jobId={jobId} waiting={waiting} />
    </LocaleProvider>
  );
}

function renderNotice(waiting: boolean) {
  return render(notice(waiting));
}

it('stays a plain waiting line while turns start', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: null,
    at_running_turn_cap: false,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  await waitFor(() => expect(getQueueStatus).toHaveBeenCalledTimes(1));
  expect(getQueueStatus).toHaveBeenCalledWith('ajob_1', expect.any(AbortSignal));
  expect(screen.getByText('Waiting to start')).toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});

it('names an unconfigured deployment and where an administrator fixes it', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: 'execution_unconfigured',
    at_running_turn_cap: false,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  const notice = await screen.findByRole('status');
  expect(notice).toHaveTextContent('Not starting yet.');
  expect(notice).toHaveTextContent('Admin › Settings');
  // One of two secrets may be the missing one, and an owner is told of neither.
  expect(notice).not.toHaveTextContent(/credential|key/i);
});

it('says no server can run the turn', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: 'queued_without_host',
    at_running_turn_cap: false,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  expect(await screen.findByRole('status')).toHaveTextContent('No server that can run this turn');
});

it('says the server of the chat is being updated, before any other reason', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: 'queue_not_starting',
    at_running_turn_cap: false,
    waits_for_server_update: true,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  expect(await screen.findByRole('status')).toHaveTextContent('Its server is being updated.');
});

it.each([
  [null, false],
  [null, true],
  ['queued_without_host', false],
  ['execution_unconfigured', false],
] as const)(
  'names a removed server first, and a new task only where one would start (stalled: %s, at the limit: %s)',
  async (stalled, atLimit) => {
    vi.mocked(getQueueStatus).mockResolvedValue({
      stalled,
      at_running_turn_cap: atLimit,
      waits_for_server_update: false,
      waits_for_removed_server: true,
      waits_for_disk_space: false,
      waits_for_sandbox_storage: false,
      waits_for_server_slot: false,
      sandbox_restore_failed: false,
    });
    renderNotice(true);
    const notice = await screen.findByRole('status');
    expect(notice).toHaveAttribute('data-stall', 'server_removed');
    expect(notice).toHaveTextContent('Its server was removed');
    if (stalled || atLimit) expect(notice).not.toHaveTextContent('new task');
    else expect(notice).toHaveTextContent('back. To go on now, start a new task.');
  },
);

it('says the server has no room for the files of the chat, before the owner limit', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: null,
    at_running_turn_cap: true,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: true,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  const notice = await screen.findByRole('status');
  expect(notice).toHaveAttribute('data-stall', 'disk_full');
  expect(notice).toHaveTextContent('once the server has room to save this chat’s files');
});

it('keeps the reason of a turn that a server took and handed back, and not for another', async () => {
  vi.mocked(getQueueStatus).mockResolvedValueOnce({
    stalled: null,
    at_running_turn_cap: false,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: true,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  const { rerender } = renderNotice(true);
  await screen.findByRole('status');
  // The next reads have not answered yet.
  vi.mocked(getQueueStatus).mockReturnValue(new Promise(() => undefined));

  rerender(notice(false));
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  rerender(notice(true));
  expect(screen.getByRole('status')).toHaveAttribute('data-stall', 'disk_full');
  expect(getQueueStatus).toHaveBeenCalledTimes(2);

  rerender(notice(true, 'ajob_2'));
  expect(screen.getByText('Waiting to start')).toBeInTheDocument();
  expect(getQueueStatus).toHaveBeenLastCalledWith('ajob_2', expect.any(AbortSignal));
});

it('says that the sandbox could not be restored, and that it is tried again', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: null,
    at_running_turn_cap: true,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: true,
  });
  renderNotice(true);
  const notice = await screen.findByRole('status');
  expect(notice).toHaveAttribute('data-stall', 'restore_failed');
  expect(notice).toHaveTextContent('from its saved copy. It is tried again.');
});

it('says that no server has storage for a new sandbox', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: null,
    at_running_turn_cap: false,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: true,
    waits_for_server_slot: false,
    sandbox_restore_failed: true,
  });
  renderNotice(true);
  const notice = await screen.findByRole('status');
  expect(notice).toHaveAttribute('data-stall', 'storage_low');
  expect(notice).toHaveTextContent('short of storage or memory for a new sandbox');
});

it('says in Chinese that the server has no room', async () => {
  await loadDictionary('zh-CN');
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: null,
    at_running_turn_cap: false,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: true,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  expect(await screen.findByText(/服务器有空间保存此对话/)).toBeInTheDocument();
});

it('says an owner at their limit waits for another of their tasks, as plain information', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: null,
    at_running_turn_cap: true,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  expect(
    await screen.findByText('Waiting for one of your other tasks to finish'),
  ).toBeInTheDocument();
  expect(screen.queryByText('Waiting to start')).not.toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});

const OWN_SERVER_FULL = {
  stalled: null,
  at_running_turn_cap: false,
  waits_for_server_update: false,
  waits_for_removed_server: false,
  waits_for_disk_space: false,
  waits_for_sandbox_storage: false,
  waits_for_server_slot: true,
  sandbox_restore_failed: false,
};

it.each([
  ['en', 'Waiting for a free place on this task’s server'],
  ['zh-CN', '正在等待此任务所在的服务器空出位置'],
] as const)(
  'says in %s that the server of the task is full, as plain information',
  async (locale, text) => {
    await loadDictionary(locale);
    localStorage.setItem(LOCALE_STORAGE_KEY, locale);
    vi.mocked(getQueueStatus).mockResolvedValue(OWN_SERVER_FULL);
    renderNotice(true);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  },
);

it('stays a plain waiting line for a service of another release', async () => {
  const { waits_for_server_slot: _, ...older } = OWN_SERVER_FULL;
  const newer = { ...OWN_SERVER_FULL, waits_for_server_slot: false, waits_for_the_moon: true };
  for (const answer of [older as typeof OWN_SERVER_FULL, newer]) {
    vi.mocked(getQueueStatus).mockResolvedValue(answer);
    const { unmount } = renderNotice(true);
    await act(async () => {});
    expect(screen.getByText('Waiting to start')).toBeInTheDocument();
    unmount();
  }
});

it('names a stall of the service before the owner limit', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({
    stalled: 'queued_without_host',
    at_running_turn_cap: true,
    waits_for_server_update: false,
    waits_for_removed_server: false,
    waits_for_disk_space: false,
    waits_for_sandbox_storage: false,
    waits_for_server_slot: false,
    sandbox_restore_failed: false,
  });
  renderNotice(true);
  expect(await screen.findByRole('status')).toHaveAttribute('data-stall', 'queued_without_host');
  expect(
    screen.queryByText('Waiting for one of your other tasks to finish'),
  ).not.toBeInTheDocument();
});

it('asks nothing for a turn that is not waiting', () => {
  renderNotice(false);
  expect(getQueueStatus).not.toHaveBeenCalled();
  expect(screen.queryByText('Waiting to start')).not.toBeInTheDocument();
});

it('asks again while waiting and keeps its answer when a read fails', async () => {
  await DeferredQueueStallNotice.load();
  vi.useFakeTimers();
  vi.mocked(getQueueStatus)
    .mockResolvedValueOnce({
      stalled: 'queue_not_starting',
      at_running_turn_cap: false,
      waits_for_server_update: false,
      waits_for_removed_server: false,
      waits_for_disk_space: false,
      waits_for_sandbox_storage: false,
      waits_for_server_slot: false,
      sandbox_restore_failed: false,
    })
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce({
      stalled: null,
      at_running_turn_cap: false,
      waits_for_server_update: false,
      waits_for_removed_server: false,
      waits_for_disk_space: false,
      waits_for_sandbox_storage: false,
      waits_for_server_slot: false,
      sandbox_restore_failed: false,
    });
  renderNotice(true);
  await act(async () => {});
  expect(screen.getByRole('status')).toHaveAttribute('data-stall', 'queue_not_starting');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(QUEUE_STATUS_POLL_MS);
  });
  expect(screen.getByRole('status')).toHaveAttribute('data-stall', 'queue_not_starting');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(QUEUE_STATUS_POLL_MS);
  });
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(getQueueStatus).toHaveBeenCalledTimes(3);
});

it('asks nothing while the page is hidden, and at once when it shows again', async () => {
  vi.useFakeTimers();
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  try {
    vi.mocked(getQueueStatus).mockResolvedValue({
      stalled: null,
      at_running_turn_cap: false,
      waits_for_server_update: false,
      waits_for_removed_server: false,
      waits_for_disk_space: false,
      waits_for_sandbox_storage: false,
      waits_for_server_slot: false,
      sandbox_restore_failed: false,
    });
    renderNotice(true);
    await act(async () => {});
    hidden.mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await act(async () => vi.advanceTimersByTimeAsync(QUEUE_STATUS_POLL_MS * 3));
    expect(getQueueStatus).toHaveBeenCalledTimes(1);
    hidden.mockReturnValue(false);
    await act(async () => document.dispatchEvent(new Event('visibilitychange')));
    expect(getQueueStatus).toHaveBeenCalledTimes(2);
  } finally {
    hidden.mockRestore();
  }
});

it('waits for a slow answer instead of asking again', async () => {
  vi.useFakeTimers();
  vi.mocked(getQueueStatus).mockReturnValue(new Promise(() => {}));
  renderNotice(true);
  await act(async () => vi.advanceTimersByTimeAsync(QUEUE_STATUS_POLL_MS * 3));
  expect(getQueueStatus).toHaveBeenCalledTimes(1);
});
