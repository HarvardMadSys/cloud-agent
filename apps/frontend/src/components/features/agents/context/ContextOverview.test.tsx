// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { ThreadContextApi } from '@/lib/api/agents';
import { contextEvent, contextPoint, threadContext } from '@/test/threadContext';
import { ContextOverview } from './ContextOverview';

afterEach(cleanup);

function show(view: ThreadContextApi) {
  render(
    <LocaleProvider>
      <ContextOverview view={view} />
    </LocaleProvider>,
  );
}

const REQUESTS = [
  contextPoint(0, { prompt_tokens: 60_000 }),
  contextPoint(1, { prompt_tokens: 9_000, turn_no: 2 }),
];

const figure = (name: string) => screen.getByText(name).parentElement!;

/** `view` while its last run goes on. */
const live = (view: ThreadContextApi) => ({
  ...view,
  latest: { ...view.latest!, turn_active: true },
});

it('says when the provider reported no size, and never shows it as 0', () => {
  show(live(threadContext({ requests: [contextPoint(0), contextPoint(1, { turn_no: 2 })] })));
  expect(figure('Latest request')).toHaveTextContent('Size not reported · Run 2');
  expect(figure('Largest request')).toHaveTextContent('Size not reported');
  expect(figure('Model requests')).toHaveTextContent('2');
});

it('counts the compactions, and names the run of the last one, without those of a failed attempt', () => {
  const compaction = (turn_no: number, superseded = false) =>
    contextEvent({ kind: 'compaction', turn_no, superseded });
  const events = [compaction(1), compaction(2), compaction(3, true)];
  show(threadContext({ requests: REQUESTS, events }));
  expect(figure('Compactions')).toHaveTextContent('Compactions2Last in run 2');
});

describe('ContextOverview', () => {
  it('names the latest reported request while a run is live, and claims no live occupancy', () => {
    show(live(threadContext({ requests: REQUESTS })));
    expect(figure('Latest request')).toHaveTextContent('9K · Run 2');
    expect(screen.getByRole('status')).toHaveTextContent(
      'Run in progress; newer requests will appear.',
    );
    expect(screen.queryByText(/occupancy|Not collected/)).not.toBeInTheDocument();
  });

  it('leaves it to the card below once the run is over', () => {
    show(threadContext({ requests: REQUESTS }));
    expect(screen.queryByText('Latest request')).not.toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});

describe('where the context is heading', () => {
  const growing = (sizes: number[], window: number | null, compactedAfter = false) => {
    const requests = sizes.map((prompt_tokens, index) =>
      contextPoint(index, { prompt_tokens, context_window: window }),
    );
    const view = threadContext({ requests });
    show({ ...view, latest: { ...view.latest!, compacted_after: compactedAfter } });
    return screen.getByText('Recent growth').closest('div')!;
  };

  it('says how fast it grows, and how many more requests like these fit the window', () => {
    const growth = growing([10_000, 12_000, 14_000, 16_000], 40_000);
    expect(growth).toHaveTextContent('+2K per request');
    expect(growth).toHaveTextContent('At this pace, room for 12 more requests');
  });

  it('names no room without a reported window', () => {
    const growth = growing([10_000, 12_000, 14_000, 16_000], null);
    expect(growth).toHaveTextContent('+2K per request');
    expect(growth).toHaveTextContent('Over the last 3 requests');
    expect(growth).not.toHaveTextContent('room');
  });

  it('says nothing from too few requests, or once a compaction made them the past', () => {
    expect(growing([10_000, 12_000], 40_000)).toHaveTextContent('Too few requests to tell');
    cleanup();
    expect(growing([10_000, 12_000, 14_000, 16_000], 40_000, true)).toHaveTextContent(
      'Starts over after the compaction',
    );
  });
});
