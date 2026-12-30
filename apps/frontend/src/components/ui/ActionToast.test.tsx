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
  vi.restoreAllMocks();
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

it('runs its action once for a double click, and not at all once it is leaving', () => {
  const twice = show();
  fireEvent.click(undo()!, { detail: 1 });
  fireEvent.click(undo()!, { detail: 2 });
  expect(twice).toHaveBeenCalledTimes(1);
  pass(2000);

  const late = show();
  pass(8100);
  fireEvent.click(undo()!, { detail: 1 });
  expect(late).not.toHaveBeenCalled();
});

it('gives focus back after its button was used from the keyboard, not after a click', () => {
  const returnFocus = vi.fn();
  const clicked = show({ returnFocus });
  act(() => undo()!.focus());
  fireEvent.click(undo()!, { detail: 1 });
  expect(clicked).toHaveBeenCalledWith(false);
  expect(returnFocus).not.toHaveBeenCalled();
  pass(2000);

  const pressed = show({ returnFocus });
  act(() => undo()!.focus());
  fireEvent.click(undo()!, { detail: 0 });
  expect(pressed).toHaveBeenCalledWith(true);
  expect(returnFocus).toHaveBeenCalledTimes(1);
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

it('takes focus for a notice that replaces one still on its way out', () => {
  show({ message: 'Not archived', action: { label: 'Retry', run: vi.fn() } });
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  show({ takeFocus: true });
  expect(undo()).toHaveFocus();
});

/** The tab is hidden, or shown again. */
function hide(hidden: boolean) {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(hidden);
  fireEvent(document, new Event('visibilitychange'));
}

it.each(['before it came', 'after it came'])(
  'waits while the page is hidden, where that was %s',
  (when) => {
    if (when === 'before it came') hide(true);
    show();
    pass(500);
    if (when === 'after it came') hide(true);
    pass(60_000);
    expect(undo()).toBeInTheDocument();
    hide(false);
    pass(7900);
    expect(undo()).toBeInTheDocument();
    pass(200);
    pass(2000);
    expect(undo()).toBeNull();
  },
);

it('does not stay for good where the page is seen just as it comes', () => {
  hide(true);
  act(() => {
    showActionToast({ id: 'one', message: 'Archived', action: { label: 'Undo', run: vi.fn() } });
    hide(false);
  });
  pass(8100);
  pass(2000);
  expect(undo()).toBeNull();
});

it('still waits for its button’s focus as the page is seen again', () => {
  show({ takeFocus: true });
  hide(true);
  hide(false);
  pass(60_000);
  expect(undo()).toHaveFocus();
});

it('stays away where it was dismissed before the page is seen', () => {
  hide(true);
  show();
  act(() => toast.dismiss('one'));
  pass(2000);
  hide(false);
  expect(undo()).toBeNull();
});

it('says a failure as an alert, which is read out as it enters the page', () => {
  show({ kind: 'error', message: 'Not archived' });
  expect(screen.getByRole('alert')).toHaveTextContent('Not archived');
});
