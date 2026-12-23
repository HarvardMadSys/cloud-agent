// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { ThreadContextApi } from '@/lib/api/agents';
import { ContextOverview } from './ContextOverview';

afterEach(cleanup);

function show(turnActive: boolean) {
  const point = { index: 1, prompt_tokens: 9_000, turn_no: 2 };
  const view = {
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
