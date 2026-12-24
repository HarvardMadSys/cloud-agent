// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { getAgentThreadContext, type ThreadContextApi } from '@/lib/api/agents';
import {
  ThreadContextProvider,
  usePrepareThreadContext,
  useThreadContextData,
  useWatchThreadContext,
} from './threadContextData';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentThreadContext: vi.fn(),
}));

interface Read {
  jobId: string;
  signal: AbortSignal;
  answer: (generatedAt: string) => Promise<void>;
  fail: () => Promise<void>;
}
let reads: Read[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  reads = [];
  vi.mocked(getAgentThreadContext).mockImplementation(
    (jobId, signal) =>
      new Promise((resolve, reject) => {
        reads.push({
          jobId,
          signal: signal!,
          answer: (generated_at) =>
            act(async () => resolve({ generated_at } as unknown as ThreadContextApi)),
          fail: () => act(async () => reject(new Error('offline'))),
        });
      }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

function View() {
  const { view, error } = useThreadContextData();
  return <p>{error ? 'Failed' : (view?.generated_at ?? 'Reading')}</p>;
}

let tabDrawn = 0;
function Tab() {
  tabDrawn += 1;
  return <button onPointerEnter={usePrepareThreadContext()}>Context</button>;
}

/** The view's tab is chosen while `open`; its code is here once `loaded`. */
function Page({ id = 'a', open = false, loaded = true, state = 'done' as 'done' | 'running' }) {
  return (
    <ThreadContextProvider
      job={{ id: `job-${id}`, state, conversationState: 'idle' }}
      onOpen={noop}
    >
      <Tab />
      <Chosen open={open} />
      {open && loaded ? <View /> : null}
    </ThreadContextProvider>
  );
}
function Chosen({ open }: { open: boolean }) {
  useWatchThreadContext(open);
  return null;
}
function noop() {}

const point = () => fireEvent.pointerEnter(screen.getByRole('button', { name: 'Context' }));
const pass = (ms: number) => act(() => void vi.advanceTimersByTime(ms));

it('starts the read when the reader points at the tab, and the view that opens takes it over', async () => {
  const { rerender } = render(<Page />);
  expect(reads).toHaveLength(0);
  point();
  expect(reads).toHaveLength(1);
  // Pointing again, or moving focus there, begins no second one.
  point();
  rerender(<Page open />);
  expect(screen.getByText('Reading')).toBeInTheDocument();
  pass(60_000);
  expect(reads).toHaveLength(1);
  expect(reads[0].signal.aborted).toBe(false);
  await reads[0].answer('10:00');
  expect(screen.getByText('10:00')).toBeInTheDocument();
});

it('opens with an answer that came before the view did', async () => {
  const { rerender } = render(<Page />);
  point();
  const drawn = tabDrawn;
  await reads[0].answer('10:00');
  // What only starts the read is not drawn again with its answer.
  expect(tabDrawn).toBe(drawn);
  rerender(<Page open />);
  expect(screen.getByText('10:00')).toBeInTheDocument();
  expect(reads).toHaveLength(1);
});

it('reads for a chosen tab whose code is still loading', async () => {
  const { rerender } = render(<Page open loaded={false} />);
  expect(reads).toHaveLength(1);
  rerender(<Page open />);
  expect(reads).toHaveLength(1);
  await reads[0].answer('10:00');
  expect(screen.getByText('10:00')).toBeInTheDocument();
});

it('drops a read no opening followed, and reads again at the next one', async () => {
  const { rerender } = render(<Page />);
  point();
  pass(4_000);
  expect(reads[0].signal.aborted).toBe(true);
  rerender(<Page open />);
  expect(reads).toHaveLength(2);
  await reads[1].answer('10:01');
  expect(screen.getByText('10:01')).toBeInTheDocument();

  // Opening it again shows what it had and reads anew, as it always has.
  rerender(<Page />);
  rerender(<Page open />);
  expect(screen.getByText('10:01')).toBeInTheDocument();
  expect(reads).toHaveLength(3);
});

it('refreshes a live conversation from the first read on, and only while it is wanted', async () => {
  const { rerender } = render(<Page state="running" />);
  point();
  await reads[0].answer('10:00');
  pass(3_000);
  rerender(<Page state="running" open />);
  expect(reads).toHaveLength(1);
  pass(2_000);
  expect(reads).toHaveLength(2);

  rerender(<Page state="running" />);
  point();
  expect(reads).toHaveLength(3);
  pass(4_000);
  pass(60_000);
  expect(reads).toHaveLength(3);
});

it('gives up the read when the reader moves to another task, whose view never shows it', async () => {
  const { rerender } = render(<Page />);
  point();
  rerender(<Page key="b" id="b" />);
  expect(reads[0].signal.aborted).toBe(true);
  await reads[0].answer('of task a');
  rerender(<Page key="b" id="b" open />);
  expect(screen.getByText('Reading')).toBeInTheDocument();
  expect(reads.map((read) => read.jobId)).toEqual(['job-a', 'job-b']);
  await reads[1].answer('of task b');
  expect(screen.getByText('of task b')).toBeInTheDocument();
});

it('does not open with the failure of a read made ahead', async () => {
  const { rerender } = render(<Page />);
  point();
  await reads[0].fail();
  rerender(<Page open />);
  expect(screen.getByText('Reading')).toBeInTheDocument();
  expect(reads).toHaveLength(2);
  await reads[1].fail();
  expect(screen.getByText('Failed')).toBeInTheDocument();
});

it('waits for a slow read instead of adding one at every refresh', async () => {
  render(<Page state="running" open />);
  pass(20_000);
  expect(reads).toHaveLength(1);
  expect(reads[0].signal.aborted).toBe(false);
  await reads[0].answer('10:00');
  expect(screen.getByText('10:00')).toBeInTheDocument();
  pass(5_000);
  expect(reads).toHaveLength(2);
  pass(15_000);
  expect(reads).toHaveLength(2);
  // A failed read frees the next refresh too.
  await reads[1].fail();
  pass(5_000);
  expect(reads).toHaveLength(3);
});

it('replaces the read under way when the run settles, whose older answer then changes nothing', async () => {
  const { rerender } = render(<Page state="running" open />);
  await reads[0].answer('10:00');
  pass(5_000);
  rerender(<Page open />);
  expect(reads).toHaveLength(3);
  expect(reads[1].signal.aborted).toBe(true);
  await reads[2].answer('10:06');
  await reads[1].answer('10:05');
  expect(screen.getByText('10:06')).toBeInTheDocument();
});

it('replaces a read left unanswered for 30 seconds, whose answer then changes nothing', async () => {
  render(<Page state="running" open />);
  pass(25_000);
  expect(reads).toHaveLength(1);
  pass(5_000);
  expect(reads).toHaveLength(2);
  expect(reads[0].signal.aborted).toBe(true);
  await reads[0].answer('10:00');
  expect(screen.getByText('Reading')).toBeInTheDocument();
  await reads[1].answer('10:01');
  expect(screen.getByText('10:01')).toBeInTheDocument();
});

it('gives up its read while the page is hidden, and reads again on return', async () => {
  const visibility = vi.spyOn(document, 'visibilityState', 'get');
  const show = (state: DocumentVisibilityState) => {
    visibility.mockReturnValue(state);
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
  };
  try {
    render(<Page open />);
    show('hidden');
    expect(reads[0].signal.aborted).toBe(true);
    pass(60_000);
    expect(reads).toHaveLength(1);
    show('visible');
    expect(reads).toHaveLength(2);
    await reads[1].answer('10:00');
    // Nothing was cut short this time.
    show('hidden');
    show('visible');
    expect(reads).toHaveLength(2);
  } finally {
    visibility.mockRestore();
  }
});
