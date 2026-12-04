// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { streamAgentChanges, type StreamAgentChangesOptions } from '@/lib/api/agentChanges';
import { listMcpInvocations } from '@/lib/api/mcp';
import { setPageHidden } from '@/test/pageVisibility';
import { McpApprovalNotice } from './McpApprovalNotice';
import {
  PUSH_BATCH_MS,
  PUSH_LIVE_GRACE_MS,
  receiveHint,
  resetAgentPush,
  setAgentPushLive,
  useAgentChangeStream,
} from '../agentPush';

vi.mock('@/lib/api/agentChanges', () => ({ streamAgentChanges: vi.fn() }));
vi.mock('@/lib/api/mcp', () => ({ listMcpInvocations: vi.fn() }));
const list = vi.mocked(listMcpInvocations);

beforeEach(() => {
  vi.useFakeTimers();
  list.mockReset();
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  setPageHidden(false);
  vi.useRealTimers();
});

it('shows a pending approval beside the conversation and opens its tools pane', async () => {
  list.mockResolvedValue({
    invocations: [{ status: 'pending' }],
    has_more: false,
    next_before_id: null,
  } as Awaited<ReturnType<typeof list>>);
  const onReview = vi.fn();
  await act(async () => {
    render(<McpApprovalNotice jobId="job-1" active onReview={onReview} />);
  });
  expect(screen.getByRole('status')).toHaveTextContent('A tool call needs your approval.');
  expect(list).toHaveBeenCalledWith({
    jobId: 'job-1',
    pendingOnly: true,
    signal: expect.any(AbortSignal),
  });
  fireEvent.click(screen.getByRole('button', { name: 'Review tools' }));
  expect(onReview).toHaveBeenCalledOnce();
  list.mockResolvedValue({ invocations: [], has_more: false, next_before_id: null });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3000);
  });
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});

it('does not show a stale decision after switching jobs', async () => {
  let finish!: (value: Awaited<ReturnType<typeof list>>) => void;
  list.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  const { rerender } = render(<McpApprovalNotice jobId="old-job" active onReview={() => {}} />);
  list.mockResolvedValue({ invocations: [], has_more: false, next_before_id: null });
  await act(async () => {
    rerender(<McpApprovalNotice jobId="new-job" active onReview={() => {}} />);
  });
  await act(async () => {
    finish({
      invocations: [{ status: 'pending' }],
      has_more: false,
      next_before_id: null,
    } as Awaited<ReturnType<typeof list>>);
  });
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});

it('stops polling when the job is no longer active', async () => {
  list.mockResolvedValue({ invocations: [], has_more: false, next_before_id: null });
  const { rerender } = render(<McpApprovalNotice jobId="job-1" active onReview={() => {}} />);
  await act(async () => {
    rerender(<McpApprovalNotice jobId="job-1" active={false} onReview={() => {}} />);
  });
  list.mockClear();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(9000);
  });
  expect(list).not.toHaveBeenCalled();
});

it('shows a call held for approval as soon as it is pushed, not at the next poll', async () => {
  list.mockResolvedValue({ invocations: [], has_more: false, next_before_id: null });
  act(() => setAgentPushLive(true));
  await act(async () => {
    render(<McpApprovalNotice jobId="job-1" active onReview={() => {}} />);
  });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3000);
  });
  expect(list).toHaveBeenCalledTimes(1);

  list.mockResolvedValue({
    invocations: [{ status: 'pending' }],
    has_more: false,
    next_before_id: null,
  } as Awaited<ReturnType<typeof list>>);
  await act(async () => {
    receiveHint('mcp', 'job-1');
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });
  expect(list).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('status')).toHaveTextContent('A tool call needs your approval.');
});

it('reads nothing while the page is hidden, then once when it returns', async () => {
  list.mockResolvedValue({ invocations: [], has_more: false, next_before_id: null });
  await act(async () => {
    render(<McpApprovalNotice jobId="job-1" active onReview={() => {}} />);
  });
  expect(list).toHaveBeenCalledTimes(1);
  act(() => setPageHidden(true));
  await act(async () => {
    receiveHint('mcp', 'job-1');
    await vi.advanceTimersByTimeAsync(60_000);
  });
  expect(list).toHaveBeenCalledTimes(1);
  await act(async () => setPageHidden(false));
  expect(list).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(2_999));
  expect(list).toHaveBeenCalledTimes(2);
});

const onePending = {
  invocations: [{ status: 'pending' }],
  has_more: false,
  next_before_id: null,
} as Awaited<ReturnType<typeof list>>;

it('cancels the read the page is hidden during, and reads once when it returns', async () => {
  const signals: (AbortSignal | undefined)[] = [];
  list.mockImplementationOnce(
    ({ signal }) =>
      new Promise((_resolve, reject) => {
        signals.push(signal);
        signal?.addEventListener('abort', () => reject(new DOMException('', 'AbortError')));
      }),
  );
  render(<McpApprovalNotice jobId="job-1" active onReview={() => {}} />);
  act(() => setPageHidden(true));
  expect(signals.map((signal) => signal?.aborted)).toEqual([true]);
  list.mockResolvedValue(onePending);
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(list).toHaveBeenCalledOnce();
  await act(async () => setPageHidden(false));
  expect(list).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('status')).toHaveTextContent('A tool call needs your approval.');
  await act(async () => vi.advanceTimersByTimeAsync(2_999));
  expect(list).toHaveBeenCalledTimes(2);
});

// The owner's stream ends at its cap about every 14 minutes, and the tab says
// hello again a second later: its resync is the one read that reconnect needs.
it('reads once for a reconnect of the owner stream within the grace', async () => {
  let stream!: StreamAgentChangesOptions;
  vi.mocked(streamAgentChanges).mockImplementation((opts) => {
    stream = opts;
    return new Promise(() => undefined);
  });
  list.mockResolvedValue({ invocations: [], has_more: false, next_before_id: null });
  function Conversation() {
    useAgentChangeStream('owner');
    return <McpApprovalNotice jobId="job-1" active onReview={() => {}} />;
  }
  await act(async () => {
    render(<Conversation />);
  });
  act(() => stream.onSync(true));
  await act(async () => vi.advanceTimersByTimeAsync(PUSH_BATCH_MS));
  list.mockClear();

  act(() => stream.onDisconnect());
  await act(async () => vi.advanceTimersByTimeAsync(1_000));
  act(() => stream.onSync(true));
  await act(async () => vi.advanceTimersByTimeAsync(PUSH_LIVE_GRACE_MS));
  expect(list).toHaveBeenCalledOnce();
});

it('drops a late answer to a read the page was hidden during, and reads once more', async () => {
  const answers: ((value: Awaited<ReturnType<typeof list>>) => void)[] = [];
  list.mockImplementation(() => new Promise((resolve) => answers.push(resolve)));
  render(<McpApprovalNotice jobId="job-1" active onReview={() => {}} />);
  act(() => setPageHidden(true));
  act(() => setPageHidden(false));
  expect(list).toHaveBeenCalledOnce();
  await act(async () => answers[0](onePending));
  expect(list).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  await act(async () => answers[1](onePending));
  expect(screen.getByRole('status')).toHaveTextContent('A tool call needs your approval.');
  await act(async () => vi.advanceTimersByTimeAsync(2_999));
  expect(list).toHaveBeenCalledTimes(2);
});
