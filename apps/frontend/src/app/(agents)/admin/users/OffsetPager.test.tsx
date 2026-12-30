// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { OffsetPager } from './OffsetPager';

const move = vi.fn();
const pager = (offset: number, total: number, busy = false) => (
  <OffsetPager
    offset={offset}
    size={50}
    total={total}
    busy={busy}
    label="adminAccounts.mail.page"
    onMove={move}
  />
);
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

afterEach(() => {
  cleanup();
  move.mockClear();
});

it('is not there for a list on one page, but is on a later page that has emptied', () => {
  const { container, rerender } = render(pager(0, 50));
  expect(container).toBeEmptyDOMElement();
  rerender(pager(50, 50));
  expect(screen.getByText('50–50 of 50')).toBeVisible();
  press('Next');
  expect(move).not.toHaveBeenCalled();
  press('Previous');
  expect(move).toHaveBeenLastCalledWith(0);
});

it('says which rows are on screen, and moves by a page within the list', () => {
  const { rerender } = render(pager(0, 120));
  expect(screen.getByText('1–50 of 120')).toBeVisible();
  press('Previous');
  expect(move).not.toHaveBeenCalled();
  press('Next');
  expect(move).toHaveBeenLastCalledWith(50);

  rerender(pager(100, 120));
  expect(screen.getByText('101–120 of 120')).toBeVisible();
  move.mockClear();
  press('Next');
  expect(move).not.toHaveBeenCalled();
});

it('does not move while a page is read, and keeps the focus', () => {
  const { rerender } = render(pager(50, 120));
  const next = screen.getByRole('button', { name: 'Next' });
  next.focus();
  rerender(pager(50, 120, true));
  press('Next');
  press('Previous');
  expect(move).not.toHaveBeenCalled();
  expect(next).toHaveFocus();
});
