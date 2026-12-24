// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { event } from '@/test/storedEvents';
import { Harness } from '@/test/trajectoryHarness';
import type { StoredEvent } from './trajectorySteps';

// The rows an update draws again, counted where every row says who sent it.
const drawn = vi.hoisted(() => ({ rows: 0 }));
vi.mock('./SteerBadge', async (importOriginal) => {
  const original = await importOriginal<typeof import('./SteerBadge')>();
  return {
    ...original,
    SteerBadge: (props: Parameters<typeof original.SteerBadge>[0]) => {
      drawn.rows += 1;
      return original.SteerBadge(props);
    },
  };
});

const CALLS = 40;
const settled: StoredEvent[] = Array.from({ length: CALLS }, (_, index) => [
  event({
    id: index * 2 + 1,
    event_type: 'tool_use',
    payload: { id: `t${index}`, name: 'Bash', input: { command: `make part-${index}` } },
  }),
  event({
    id: index * 2 + 2,
    event_type: 'tool_result',
    payload: { tool_use_id: `t${index}`, content: `made part ${index}` },
  }),
]).flat();
const piece = (id: number, delta: string) =>
  event({
    id,
    event_type: 'raw',
    payload: { protocol: 'reply-preview', preview_id: 'answer', delta },
  });
const CONTEXT = { isAttemptActive: () => true, inputs: [] };

/** How many rows `change` draws. */
function rowsDrawnBy(change: () => void): number {
  drawn.rows = 0;
  change();
  return drawn.rows;
}

afterEach(cleanup);

it('draws only the rows that changed, for a streamed piece, a selection and a search', () => {
  const started = [...settled, piece(1000, 'The parts ')];
  const view = render(<Harness events={started} context={CONTEXT} />);
  expect(drawn.rows).toBeGreaterThan(CALLS);

  const streamed = [...started, piece(1001, 'are made')];
  // The answer being written.
  expect(rowsDrawnBy(() => view.rerender(<Harness events={streamed} context={CONTEXT} />))).toBe(1);
  expect(screen.getByText(/The parts are made/)).toBeInTheDocument();

  const row = (index: number) => screen.getByText(`make part-${index}`).closest('button')!;
  fireEvent.click(row(3));
  // The step it leaves and the one it reaches.
  expect(rowsDrawnBy(() => fireEvent.click(row(4)))).toBe(2);
  expect(row(4)).toHaveAttribute('aria-current', 'true');
  expect(row(3)).not.toHaveAttribute('aria-current');

  const search = screen.getByLabelText('Search steps');
  // The answer, which does not match and fades.
  expect(rowsDrawnBy(() => fireEvent.change(search, { target: { value: 'make' } }))).toBe(1);
});
