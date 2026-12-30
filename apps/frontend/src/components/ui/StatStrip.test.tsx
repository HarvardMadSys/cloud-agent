// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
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

it('is one link over all it says where it has a list behind it', () => {
  render(
    <StatStrip>
      <Stat
        label="Turns running"
        value="14"
        unit="of 48"
        note="None waiting"
        href="/admin/activity"
      />
      <Stat label="Tokens" value="24.9M" title="24,900,000 tokens" href="/admin/usage" />
      <Stat label="Turns" value="3" />
    </StatStrip>,
  );
  expect(screen.getByRole('link', { name: 'Turns running 14 of 48' })).toHaveAttribute(
    'href',
    '/admin/activity',
  );
  expect(screen.getByRole('link', { name: 'Tokens 24.9M' })).toHaveAttribute(
    'title',
    '24,900,000 tokens',
  );
  expect(screen.getAllByRole('link')).toHaveLength(2);
});

it('is one button over all it says where it opens a dialog', () => {
  const open = vi.fn();
  render(
    <StatStrip>
      <Stat label="Auto-scaling" value="On" note="3 added" title="All is well." onOpen={open} />
    </StatStrip>,
  );
  const button = screen.getByRole('button', { name: 'Auto-scaling On' });
  expect(button).toHaveAttribute('aria-haspopup', 'dialog');
  expect(button).toHaveAttribute('title', 'All is well.');
  fireEvent.click(button);
  expect(open).toHaveBeenCalledOnce();
});
