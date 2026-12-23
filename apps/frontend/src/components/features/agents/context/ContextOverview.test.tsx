// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { ThreadContextApi } from '@/lib/api/agents';
import { ContextOverview } from './ContextOverview';

afterEach(cleanup);

/** The parts of a view this strip reads, with nothing recorded. */
const EMPTY = {
  requests: [],
  events: [],
  compactions: [],
  event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
};

function show(turnActive: boolean) {
  const point = { index: 1, prompt_tokens: 9_000, turn_no: 2 };
  const view = {
    ...EMPTY,
    latest: { point, compacted_after: false, turn_active: turnActive },
    peak: { index: 0, prompt_tokens: 60_000, turn_no: 1 },
    coverage: { attempts_observed: 1, main_requests: 2, subagent_requests: 0 },
  } as unknown as ThreadContextApi;
  render(
    <LocaleProvider>
      <ContextOverview view={view} />
    </LocaleProvider>,
  );
}

it('says when the provider reported no size, and never shows it as 0', () => {
  const point = { index: 1, prompt_tokens: null, turn_no: 2 };
  const view = {
    ...EMPTY,
    latest: { point, compacted_after: false, turn_active: true },
    peak: null,
    coverage: { attempts_observed: 1, main_requests: 2, subagent_requests: 0 },
  } as unknown as ThreadContextApi;
  render(
    <LocaleProvider>
      <ContextOverview view={view} />
    </LocaleProvider>,
  );
  const figure = (name: string) => screen.getByText(name).parentElement!;
  expect(figure('Latest request')).toHaveTextContent('Size not reported · Run 2');
  expect(figure('Largest request')).toHaveTextContent('Size not reported');
  expect(figure('Model requests')).toHaveTextContent('2');
});

describe('ContextOverview', () => {
  it('names the latest reported request while a run is live, and claims no live occupancy', () => {
    show(true);
    const fact = screen.getByText('Latest request').parentElement!;
    expect(fact).toHaveTextContent('9K · Run 2');
    expect(screen.getByRole('status')).toHaveTextContent(
      'Run in progress; newer requests will appear.',
    );
    expect(screen.queryByText(/occupancy|Not collected/)).not.toBeInTheDocument();
  });

  it('leaves it to the card below once the run is over', () => {
    show(false);
    expect(screen.queryByText('Latest request')).not.toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});

describe('where the context is heading', () => {
  const growing = (sizes: number[], window: number | null, compactedAfter = false) => {
    const requests = sizes.map((size, index) => ({
      index,
      turn_no: 1,
      prompt_tokens: size,
      context_window: window,
      after_compaction: false,
    }));
    const view = {
      ...EMPTY,
      requests,
      latest: { point: requests.at(-1), compacted_after: compactedAfter, turn_active: false },
      peak: requests.at(-1),
      coverage: { attempts_observed: 1, main_requests: sizes.length, subagent_requests: 0 },
    } as unknown as ThreadContextApi;
    render(
      <LocaleProvider>
        <ContextOverview view={view} />
      </LocaleProvider>,
    );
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
