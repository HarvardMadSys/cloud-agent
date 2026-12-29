// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { Badge } from './Badge';
import { StatusText, type StatusTone } from './StatusText';

const DOTS: Record<StatusTone, string> = {
  success: 'bg-status-success-mark',
  info: 'bg-status-info-mark',
  warning: 'bg-status-warning-mark',
  error: 'bg-status-error-mark',
  neutral: 'bg-border-strong',
};

afterEach(cleanup);

it.each(Object.entries(DOTS))('a %s state is words with a hidden dot', (tone, ink) => {
  render(<StatusText tone={tone as StatusTone}>Running</StatusText>);
  const dot = screen.getByText('Running').querySelector('span')!;
  expect(dot).toHaveAttribute('aria-hidden', 'true');
  expect(dot).toHaveClass(ink);
});

it('a state can go without its dot', () => {
  render(<StatusText dot={false}>Member</StatusText>);
  expect(screen.getByText('Member').querySelector('span')).toBeNull();
});

it('a badge has a dot only for a state, and takes an id to describe a row by', () => {
  render(
    <>
      <Badge id="tag" tone="accent">
        New
      </Badge>
      <Badge dot tone="info">
        Running
      </Badge>
    </>,
  );
  expect(screen.getByText('New')).toHaveAttribute('id', 'tag');
  expect(screen.getByText('New').querySelector('span')).toBeNull();
  const running = screen.getByText('Running');
  expect(running).toHaveClass('text-status-info');
  expect(running.querySelector('span')).toHaveAttribute('aria-hidden', 'true');
});
