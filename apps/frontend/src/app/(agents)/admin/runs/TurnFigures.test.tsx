// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AdminSessionStatistics } from '@/lib/api/adminRuns';

import { TurnFigures } from './TurnFigures';

afterEach(cleanup);

describe('the figures of a turn', () => {
  it('are its time, its estimates with where they come from, and its speed', () => {
    render(
      <TurnFigures
        started="2026-09-10T08:00:00Z"
        finished="2026-09-10T08:02:05Z"
        statistics={{
          model_seconds: 1667,
          tool_seconds: 6490,
          first_output_seconds: 96,
          // To three decimals, as the server sends it.
          output_tokens_per_second: 4734.848,
        }}
      />,
    );

    const section = within(screen.getByLabelText('Figures'));
    expect(section.getByText('27m 47s')).toBeVisible();
    expect(section.getByText('1h 48m').closest('dd')).toHaveTextContent(/^1h 48m 10s$/);
    expect(section.getByText('1m 36s')).toBeVisible();
    expect(section.getByText('4,735')).toBeVisible();
    expect(section.getByText('Time taken').parentElement).toHaveTextContent(
      'Time taken2m 5sWith startup',
    );
    expect(section.getAllByText('Estimated')).toHaveLength(2);
    expect(section.getByText('Model time')).toHaveAttribute(
      'title',
      expect.stringMatching(/overhead.*leaves out startup/),
    );
    expect(section.getByText('Tool time')).toHaveAttribute(
      'title',
      expect.stringContaining('Overlapping intervals are counted once'),
    );
    expect(section.getByText('First output')).toHaveAttribute(
      'title',
      expect.stringMatching(
        /including sandbox, workspace and agent startup.*Not time to first token/,
      ),
    );
    expect(section.getByText('Output speed')).toHaveAttribute(
      'title',
      expect.stringContaining('Runtime-reported output tokens'),
    );
  });

  it('keeps a decimal of a speed so low that it matters', () => {
    const statistics = {
      model_seconds: 40,
      tool_seconds: 0,
      first_output_seconds: 2,
      output_tokens_per_second: 0.448,
    };
    render(<TurnFigures started={null} finished={null} statistics={statistics} />);
    expect(screen.getByText('0.4')).toBeVisible();
  });

  it.each([
    null,
    {
      model_seconds: null,
      tool_seconds: null,
      first_output_seconds: null,
      output_tokens_per_second: null,
    } satisfies AdminSessionStatistics,
  ])('does not turn absent statistics into zero: %j', (statistics) => {
    render(
      <TurnFigures
        started="2026-09-10T08:00:00Z"
        finished="2026-09-10T08:00:03Z"
        statistics={statistics}
      />,
    );
    expect(screen.getByText(/^The turn recorded no agent activity/)).toBeVisible();
    // How long it took is known without them.
    expect(screen.getByText('3s')).toBeVisible();
    expect(screen.queryByText('Unavailable')).not.toBeInTheDocument();
    expect(screen.queryByText('Model time')).not.toBeInTheDocument();
    expect(screen.queryByText('0ms')).not.toBeInTheDocument();
    expect(screen.queryByText('0')).not.toBeInTheDocument();
  });

  it('preserves measured zero and subsecond values when other metrics are missing', () => {
    render(
      <TurnFigures
        started="2026-09-10T08:00:00Z"
        finished="2026-09-10T08:02:05Z"
        statistics={{
          model_seconds: null,
          tool_seconds: 0,
          first_output_seconds: 0.25,
          output_tokens_per_second: 0,
        }}
      />,
    );
    expect(screen.getAllByText('Unavailable')).toHaveLength(1);
    expect(screen.getByText('0ms')).toBeVisible();
    expect(screen.getByText('250ms')).toBeVisible();
    expect(screen.getByText('0')).toBeVisible();
  });

  it('counts on while the turn runs, and has no figures before it starts', () => {
    vi.useFakeTimers({ now: Date.parse('2026-09-10T08:01:00Z') });
    const { container, rerender } = render(
      <TurnFigures started="2026-09-10T08:00:00Z" finished={null} statistics={null} />,
    );
    expect(screen.getByText('1m')).toBeVisible();
    expect(screen.getByText('So far')).toBeVisible();
    rerender(<TurnFigures started={undefined} finished={null} statistics={null} />);
    expect(container).toBeEmptyDOMElement();
    vi.useRealTimers();
  });
});
