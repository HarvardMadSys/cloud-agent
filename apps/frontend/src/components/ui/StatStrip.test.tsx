// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { Stat, StatStrip } from './StatStrip';

afterEach(cleanup);

it('lists its figures as terms, each with its value and unit, then its note', () => {
  render(
    <StatStrip label="Totals">
      <Stat label="CPU time" value="12" unit="hours" note="this week" />
      <Stat label="Turns" value="3" />
    </StatStrip>,
  );
  const [value, note] = screen.getByText('CPU time').parentElement!.querySelectorAll('dd');
  expect(value).toHaveTextContent('12 hours');
  expect(note).toHaveTextContent('this week');
  expect(note).toHaveAttribute('title', 'this week');
  expect(screen.getByText('Turns').parentElement!.querySelectorAll('dd')).toHaveLength(1);
  expect(screen.getByText('Turns').closest('dl')).toHaveAttribute('data-count', '2');
  expect(screen.getByText('Turns').closest('dl')).toHaveAttribute('aria-label', 'Totals');
});

it('says when its figures are being read again', () => {
  render(
    <StatStrip framed busy>
      <Stat label="Turns" value="3" />
    </StatStrip>,
  );
  expect(screen.getByText('Turns').closest('dl')).toHaveAttribute('aria-busy', 'true');
});
