// @vitest-environment jsdom
// What stays open and on screen while a live run lists new requests, and while
// the dashboard changes its layout.
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  cancelAgentJob,
  getRequestComposition,
  getThreadContextDna,
  getThreadContextTiming,
  type ContextPointApi,
  type RequestCompositionApi,
  type ThreadContextApi,
} from '@/lib/api/agents';
import {
  compositionCategory,
  contextPoint,
  requestComposition,
  threadContext,
} from '@/test/threadContext';
import type { AgentJob } from '../../types';
import { useJobRunActions } from '../../job-detail/useJobRunActions';
import { ContextDashboard } from './ContextDashboard';

const TREND_REF = { current: null };

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('../../mcp/McpSessionPanel', () => ({ McpSessionPanel: () => <p>Tools</p> }));
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  getRequestComposition: vi.fn(),
  getThreadContextTiming: vi.fn(),
  getThreadContextDna: vi.fn(),
}));

const JOB = { id: 'j', threadId: 't', state: 'running' } as AgentJob;

function point(index: number, overrides: Partial<ContextPointApi> = {}): ContextPointApi {
  return contextPoint(index, {
    prompt_tokens: 1000 * (index + 1),
    categories: [100 * (index + 1)],
    ...overrides,
  });
}

const first = (count: number) => Array.from({ length: count }, (_, index) => point(index));

function view(requests: ContextPointApi[], compactedAfter = false): ThreadContextApi {
  return threadContext({
    generated_at: `2026-10-29T12:00:0${requests.length}Z`,
    latest: { point: requests.at(-1)!, compacted_after: compactedAfter, turn_active: true },
    requests,
    category_keys: ['tool_results'],
  });
}

function composition(spanId: string): RequestCompositionApi {
  const request = point(Number(spanId.split(':')[1]) - 1);
  return requestComposition(request, [], {
    reconstructed: { categories: [compositionCategory('tool_results', request.categories[0])] },
  });
}

/** The dashboard on a page whose Escape stops the run. */
function LivePage({ data, job }: { data: ThreadContextApi; job: AgentJob }) {
  useJobRunActions({ job: JOB, onError: vi.fn() });
  return (
    <ContextDashboard
      job={job}
      view={data}
      nowMs={Date.parse(data.generated_at)}
      selected={null}
      onSelect={vi.fn()}
      onOpenPoint={vi.fn()}
      onOpenTurn={vi.fn()}
      stats={null}
      statsStatus="ready"
      runUsage={null}
      trendRef={TREND_REF}
    />
  );
}

function page(data: ThreadContextApi, job = JOB) {
  return (
    <LocaleProvider>
      <LivePage data={data} job={job} />
    </LocaleProvider>
  );
}

function card(title: string): HTMLElement {
  return screen.getByRole('heading', { name: title }).closest('section')!;
}

function escape() {
  fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
}

/** Holds the read of every request after the first two until it is answered. */
function holdNewReads() {
  const waiting = new Map<string, () => void>();
  vi.mocked(getRequestComposition).mockImplementation((_job, spanId) =>
    ['1:1', '1:2'].includes(spanId)
      ? Promise.resolve(composition(spanId))
      : new Promise((resolve) => waiting.set(spanId, () => resolve(composition(spanId)))),
  );
  return async (spanId: string) => {
    await act(async () => waiting.get(spanId)!());
  };
}

let resize: (width: number) => void;

beforeEach(() => {
  const observers = new Set<ResizeObserverCallback>();
  resize = (width) =>
    act(() =>
      observers.forEach((notify) =>
        notify([{ contentRect: { width } } as ResizeObserverEntry], {} as ResizeObserver),
      ),
    );
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(private readonly callback: ResizeObserverCallback) {}
      observe() {
        observers.add(this.callback);
      }
      unobserve() {}
      disconnect() {
        observers.delete(this.callback);
      }
    },
  );
  vi.mocked(getRequestComposition).mockImplementation(async (_job, id) => composition(id));
  vi.mocked(getThreadContextTiming).mockResolvedValue(null);
  vi.mocked(getThreadContextDna).mockResolvedValue(null);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('the Context dashboard when a new request arrives', () => {
  it('keeps the parts last read, under their own request, until the new ones are read', async () => {
    const answer = holdNewReads();
    const { rerender } = render(page(view(first(2))));
    await within(card('Context browser')).findByText(/^Parts, estimated/);
    rerender(page(view(first(3))));

    const now = card('What the agent sees now');
    const browser = card('Context browser');
    expect(within(now).getByText('3K')).toBeInTheDocument();
    expect(within(now).getByText('Parts of request 2 · run 1, estimated')).toBeInTheDocument();
    expect(within(browser).getByText('Request 2 · run 1')).toBeInTheDocument();
    expect(screen.queryByText('Reading this request…')).not.toBeInTheDocument();
    // The note compares them with that request's own 2K, not with the new one's 3K.
    fireEvent.click(within(now).getByRole('button', { name: /^About/ }));
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'They add up to 200, estimated from the text’s size. The provider reported 2K for the whole request.',
    );

    await answer('1:3');
    expect(within(now).getByText('Parts, estimated')).toBeInTheDocument();
    expect(within(browser).getByText('Request 3 · run 1')).toBeInTheDocument();
  });

  it('keeps the Tool permissions dialog open', async () => {
    const answer = holdNewReads();
    const { rerender } = render(page(view(first(2))));
    fireEvent.click(await screen.findByRole('button', { name: 'Tool permissions' }));
    const dialog = screen.getByRole('dialog', { name: 'Tool permissions' });
    rerender(page(view(first(3))));
    expect(dialog).toBeInTheDocument();
    await answer('1:3');
    expect(dialog).toBeInTheDocument();
    escape();
    expect(dialog).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tool permissions' })).toHaveFocus();
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('keeps the browser’s notes open, so that Escape closes them and not the run', async () => {
    holdNewReads();
    const { rerender } = render(page(view(first(2))));
    const button = await screen.findByRole('button', { name: 'About Context browser' });
    fireEvent.click(button);
    rerender(page(view(first(3))));
    escape();
    expect(cancelAgentJob).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    escape();
    expect(cancelAgentJob).toHaveBeenCalledTimes(1);
  });

  it.each(['Context browser', 'Timing stats'])(
    'keeps the (i) of %s when its read fails',
    async (title) => {
      vi.mocked(getRequestComposition).mockRejectedValue(new Error('offline'));
      vi.mocked(getThreadContextTiming).mockRejectedValue(new Error('offline'));
      render(page(view(first(2))));
      await within(card('Context browser')).findByText(
        'Could not read this request’s composition.',
      );
      expect(screen.getByRole('button', { name: `About ${title}` })).toBeInTheDocument();
    },
  );
});

describe('the Context dashboard when its layout changes', () => {
  it('keeps the Tool permissions dialog open', async () => {
    render(page(view(first(2))));
    resize(900);
    fireEvent.click(await screen.findByRole('button', { name: 'Tool permissions' }));
    resize(700);
    expect(screen.getByRole('dialog', { name: 'Tool permissions' })).toBeInTheDocument();
  });

  it.each(['What the agent sees now', 'Context trend'])(
    'keeps the notes of %s open, so that Escape closes them and not the run',
    async (title) => {
      render(page(view(first(2))));
      resize(900);
      const button = await screen.findByRole('button', { name: `About ${title}` });
      fireEvent.click(button);
      resize(700);
      escape();
      expect(cancelAgentJob).not.toHaveBeenCalled();
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(button).toHaveFocus();
    },
  );
});

describe('what the Context dashboard says and offers', () => {
  it('does not call a request the agent compacted after what it sees now', () => {
    render(page(view(first(2), true)));
    expect(
      screen.getByRole('heading', { name: 'Last request before the compaction' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('What the agent sees now')).not.toBeInTheDocument();
  });

  it('says beside the reported size that the parts are estimated, on each card that lists them', async () => {
    render(page(view(first(2))));
    const trend = card('Context trend');
    const reported = within(trend).getByText(/Request 2 · run 1 · observed 2K$/);
    expect(reported.nextElementSibling).toHaveTextContent(/^Parts, estimated Tool results 200$/);
    for (const title of ['What the agent sees now', 'Context browser']) {
      const label = await within(card(title)).findByText(/^Parts, estimated/);
      expect(label).toHaveTextContent(/^Parts, estimated 200$/);
    }
  });

  it('names every window shown in the trend, and the ones above its scale', () => {
    const requests = [
      point(0, { prompt_tokens: 40_000, context_window: 200_000 }),
      point(1, { prompt_tokens: 50_000, context_window: 1_000_000 }),
      point(2, { prompt_tokens: 60_000, context_window: 128_000 }),
    ];
    render(page(view(requests)));
    const legend = within(card('Context trend'))
      .getAllByText(/^Context window/)
      .map((item) => item.textContent);
    expect(legend).toEqual([
      'Context window200K',
      'Context window, above this scale1M',
      'Context window128K',
    ]);
  });

  it.each([
    ['archived', { archivedAt: '2026-10-29T12:00:00Z' }],
    ['whose session is lost', { nativeState: 'lost' }],
    ['that lost its context', { contextStatus: 'lost' }],
  ] as const)('offers no Tool permissions on a task %s', async (_name, state) => {
    render(page(view(first(2)), { ...JOB, ...state } as AgentJob));
    const browser = card('Context browser');
    expect(await within(browser).findByText('Tool schemas')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tool permissions' })).not.toBeInTheDocument();
  });
});
