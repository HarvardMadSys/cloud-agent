// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getThreadContextDna, type ContextPointApi } from '@/lib/api/agents';
import { ContextTrend } from './ContextTrend';
import { swatchOf } from './palette';

vi.mock('@/lib/api/agents', async (original) => ({
  ...(await original<typeof import('@/lib/api/agents')>()),
  getThreadContextDna: vi.fn(async () => ({ requests: [] })),
}));

vi.mock('./palette', async (original) => {
  const actual = await original<typeof import('./palette')>();
  return { ...actual, swatchOf: vi.fn(actual.swatchOf) };
});

afterEach(cleanup);

const SIZES = [20_000, 40_000, 90_000, 30_000, 45_000];

const POINTS = SIZES.map(
  (size, index) =>
    ({
      index,
      job_id: 'j',
      turn_no: index < 3 ? 1 : 2,
      attempt_id: 1,
      seq: index + 1,
      event_id: 100 + index,
      at: null,
      prompt_tokens: size,
      cache_read_tokens: 0,
      cache_write_tokens: 0,
      uncached_input_tokens: size,
      output_tokens: 10,
      context_window: 200_000,
      model: null,
      delta_tokens: index > 0 ? size - SIZES[index - 1] : null,
      after_compaction: index === 3,
      // The step at the compaction is the longest.
      step_ms: index === 3 ? 60_000 : 5_000,
      categories: [size / 2],
    }) as ContextPointApi,
);

function Trend({ points = POINTS }: { points?: ContextPointApi[] }) {
  const [selected, setSelected] = useState<number | null>(points.length - 1);
  return (
    <LocaleProvider>
      <ContextTrend
        jobId="j"
        points={points}
        keys={['tool_results']}
        selected={selected}
        onSelect={setSelected}
        footer={null}
      />
      <button type="button">elsewhere</button>
    </LocaleProvider>
  );
}

const chart = () => screen.getByRole('group', { name: /Context chart/ });
const card = () => document.querySelector('[data-trend-tip]');

/** A press on the first request, as a mouse or a finger ends one. */
function press(pointerType: 'mouse' | 'touch') {
  const plot = chart().querySelector('svg')!;
  const down = new Event('pointerdown', { bubbles: true });
  Object.assign(down, { pointerType });
  fireEvent(plot, down);
  fireEvent.click(plot, { clientX: 0 });
}

describe('the selected request’s numbers', () => {
  it('show beside its column for the arrow keys, until Escape or a press elsewhere', () => {
    render(<Trend />);
    expect(card()).toBeNull();
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    expect(card()).toHaveTextContent('30K');
    expect(card()).toHaveTextContent('Tool results15K');
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    expect(card()).toHaveTextContent('90K');
    fireEvent.keyDown(chart(), { key: 'Escape' });
    expect(card()).toBeNull();
    fireEvent.keyDown(chart(), { key: 'ArrowRight' });
    expect(card()).toHaveTextContent('30K');
    fireEvent.pointerDown(screen.getByRole('button', { name: 'elsewhere' }));
    expect(card()).toBeNull();
  });

  it('take Escape before the page does, whose own Escape stops the run', () => {
    const page = vi.fn();
    window.addEventListener('keydown', page);
    render(<Trend />);
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    page.mockClear();
    fireEvent.keyDown(chart(), { key: 'Escape' });
    expect(card()).toBeNull();
    expect(page).not.toHaveBeenCalled();
    // With no card to put away, the key is the page's again.
    fireEvent.keyDown(chart(), { key: 'Escape' });
    expect(page).toHaveBeenCalledOnce();
    window.removeEventListener('keydown', page);
  });

  it('stay after a tap, which leaves nothing resting on the chart, and not after a click', () => {
    render(<Trend />);
    press('mouse');
    expect(card()).toBeNull();
    press('touch');
    expect(card()).toHaveTextContent('20K');
  });
});

describe('the lane of step times', () => {
  it('is named, and keeps its longest step in Delta, where the drop itself is left out', () => {
    render(<Trend />);
    fireEvent.click(screen.getByRole('button', { name: 'Advanced' }));
    fireEvent.click(screen.getByRole('button', { name: 'Duration' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delta' }));
    expect(screen.getByText('Step time')).toBeInTheDocument();
    const lane = screen.getByTestId('trend-duration');
    expect(lane.querySelector('text')).toHaveTextContent('1m');
    const heights = [...lane.querySelectorAll('rect')].map((bar) =>
      Number(bar.getAttribute('height')),
    );
    expect(Math.max(...heights)).toBe(32);
  });
});

it('names no gap for a request on its own whose parts are all of it', () => {
  const [first] = POINTS;
  const { unmount } = render(<Trend points={[{ ...first, categories: [20_000] }]} />);
  expect(screen.queryByText('Rest of the input, not itemized')).not.toBeInTheDocument();
  unmount();
  render(<Trend points={[first]} />);
  expect(screen.getByText('Rest of the input, not itemized')).toBeInTheDocument();
});

it('draws no band again as the pointer crosses the columns', async () => {
  const items = Array.from({ length: 40 }, (_, item) => [`k${item}`, 'tool_results', 100]);
  vi.mocked(getThreadContextDna).mockResolvedValueOnce({
    requests: POINTS.map(({ index }) => ({ index, folded_tokens: 0, items })),
  } as never);
  render(<Trend />);
  fireEvent.click(screen.getByRole('button', { name: /^Advanced/ }));
  fireEvent.click(screen.getByRole('button', { name: 'DNA' }));
  await act(async () => undefined);
  const plot = chart().querySelector('svg')!;
  expect(plot.querySelectorAll('rect[data-part]')).toHaveLength(POINTS.length * items.length);

  vi.mocked(swatchOf).mockClear();
  fireEvent(plot, Object.assign(new Event('pointermove', { bubbles: true }), { clientX: 0 }));
  expect(card()).toBeInTheDocument();
  // The card and the legend name a few parts; the bands are 200.
  expect(vi.mocked(swatchOf).mock.calls.length).toBeLessThan(items.length);
});
