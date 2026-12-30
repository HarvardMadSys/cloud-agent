// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { useMemo, useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import type { ToldSpan } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { attemptLog, call, text } from '@/test/trajectories';
import { TrajectoryView } from './TrajectoryView';
import { createStepsReader } from './trajectorySteps';

// The rows an update draws again, counted where every row says who sent it.
const drawn = vi.hoisted(() => ({ rows: 0 }));
vi.mock('../SteerBadge', async (importOriginal) => {
  const original = await importOriginal<typeof import('../SteerBadge')>();
  return {
    ...original,
    SteerBadge: (props: Parameters<typeof original.SteerBadge>[0]) => {
      drawn.rows += 1;
      return original.SteerBadge(props);
    },
  };
});

const CALLS = 40;
const settled = Array.from({ length: CALLS }, (_, index) =>
  call('Bash', { command: `make part-${index}` }, `made part ${index}`),
);
/** Calls that are over, and an answer as far as it was written: every span is a new object. */
const writing = (output: string) =>
  attemptLog([...settled, text(output, { state: 'open' })], { status: 'running' });

interface Shown {
  said: string;
  selected?: string;
  query?: string;
}

/** The view over the steps of a page, which reads them again as the answer grows. */
function Page({ said, selected, query = '' }: Shown) {
  const [read] = useState(createStepsReader);
  const steps = useMemo(() => read(withRead(NO_TRAJECTORY, [writing(said)]), []), [read, said]);
  return (
    <TrajectoryView
      jobId="ajob_1"
      steps={steps}
      query={query}
      onQueryChange={vi.fn()}
      filter={null}
      onFilterChange={vi.fn()}
      selectedKey={selected ?? null}
      onSelectStep={vi.fn()}
      onOpenRun={vi.fn()}
    />
  );
}

/** How many rows `change` draws. */
function rowsDrawnBy(change: () => void): number {
  drawn.rows = 0;
  change();
  return drawn.rows;
}

const rowOf = (no: ToldSpan['no']) => document.querySelector(`[data-step-key="1:${no}"]`)!;

afterEach(cleanup);

it('draws only the rows that changed, for a streamed piece, a selection and a search', () => {
  const view = render(<Page said="The parts " />);
  const show = (shown: Shown) => () => view.rerender(<Page {...shown} />);
  expect(drawn.rows).toBeGreaterThan(CALLS);

  const said = 'The parts are made';
  // The answer being written.
  expect(rowsDrawnBy(show({ said }))).toBe(1);
  expect(screen.getByText(said)).toBeInTheDocument();

  show({ said, selected: '1:3' })();
  // The step it leaves and the one it reaches.
  expect(rowsDrawnBy(show({ said, selected: '1:4' }))).toBe(2);
  expect(rowOf(4)).toHaveAttribute('aria-current', 'true');
  expect(rowOf(3)).not.toHaveAttribute('aria-current');

  // The answer, which does not match and fades.
  expect(rowsDrawnBy(show({ said, selected: '1:4', query: 'make' }))).toBe(1);
});
