// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import toast, { Toaster } from 'react-hot-toast';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { showActionToast } from './ActionToast';

const undo = () => screen.queryByRole('button', { name: 'Undo' });

beforeEach(() => {
  // The toaster asks it about reduced motion.
  vi.stubGlobal('matchMedia', () => ({ matches: true }));
  vi.useFakeTimers();
  render(<Toaster />);
});

afterEach(() => {
  act(() => toast.remove());
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function show(options: Partial<Parameters<typeof showActionToast>[0]> = {}) {
  const run = vi.fn();
  act(() =>
    showActionToast({
      id: 'one',
      message: 'Task archived',
      action: { label: 'Undo', run },
      ...options,
    }),
  );
  return run;
}

const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

it('stays for 8 seconds, runs its action once and closes', () => {
  const run = show();
  pass(7900);
  expect(undo()).toBeInTheDocument();
  fireEvent.click(undo()!);
  expect(run).toHaveBeenCalledTimes(1);
  pass(2000);
  expect(undo()).toBeNull();

  show();
  pass(8100);
  // Dismissed, it is drawn leaving for a moment more.
  pass(2000);
  expect(undo()).toBeNull();
});

it('waits while its button has focus, and Escape closes it and gives focus back', () => {
  const returnFocus = vi.fn();
  show({ takeFocus: true, returnFocus });
  expect(undo()).toHaveFocus();
  pass(60_000);
  expect(undo()).toHaveFocus();
  fireEvent.keyDown(undo()!, { key: 'Escape' });
  expect(returnFocus).toHaveBeenCalledTimes(1);
  act(() => undo()?.blur());
  pass(2000);
  expect(undo()).toBeNull();
});

it('waits while the pointer is on it', () => {
  show();
  pass(4000);
  fireEvent.mouseEnter(screen.getByRole('status'));
  pass(60_000);
  expect(undo()).toBeInTheDocument();
  // The time left goes on from there.
  fireEvent.mouseLeave(screen.getByRole('status'));
  pass(3500);
  expect(undo()).toBeInTheDocument();
  pass(1000);
  pass(2000);
  expect(undo()).toBeNull();
});

it('starts its time again when focus leaves, and does not take focus from elsewhere', () => {
  const field = document.createElement('input');
  document.body.append(field);
  field.focus();
  show({ takeFocus: true });
  expect(field).toHaveFocus();
  act(() => undo()!.focus());
  pass(20_000);
  act(() => field.focus());
  pass(7900);
  expect(undo()).toBeInTheDocument();
  pass(200);
  pass(2000);
  expect(undo()).toBeNull();
  field.remove();
});
