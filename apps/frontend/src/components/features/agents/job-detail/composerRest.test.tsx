// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createPortal } from 'react-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { composerBox, useComposerRest } from './composerRest';

/** A composer's box with a menu it opened in a portal, and something else on the page. */
function Composer({
  view = 'trajectory',
  draft = '',
  attachments = 0,
  optionsOpen = false,
}: {
  view?: string;
  draft?: string;
  attachments?: number;
  optionsOpen?: boolean;
}) {
  const rest = useComposerRest({ view, draft, attachments, optionsOpen });
  return (
    <>
      <div
        data-testid="box"
        data-resting={rest.resting}
        onFocus={rest.onFocus}
        onBlur={rest.onBlur}
      >
        <textarea aria-label="Message" />
        {createPortal(<button type="button">Model option</button>, document.body)}
      </div>
      <button type="button">A step</button>
    </>
  );
}

const resting = () => screen.getByTestId('box').getAttribute('data-resting') === 'true';

async function settle() {
  await act(() => vi.advanceTimersByTimeAsync(0));
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('useComposerRest', () => {
  it('rests on the Trajectory and Context tabs only, with nothing written, attached or opened', () => {
    const { rerender } = render(<Composer />);
    expect(resting()).toBe(true);
    rerender(<Composer view="context" />);
    expect(resting()).toBe(true);
    rerender(<Composer view="chat" />);
    expect(resting()).toBe(false);
    rerender(<Composer draft="Look at the failing test" />);
    expect(resting()).toBe(false);
    rerender(<Composer attachments={1} />);
    expect(resting()).toBe(false);
    rerender(<Composer optionsOpen />);
    expect(resting()).toBe(false);
  });

  it('opens while focus is in it, a portalled menu included, and rests once focus leaves', async () => {
    render(<Composer />);
    act(() => screen.getByLabelText('Message').focus());
    expect(resting()).toBe(false);

    // The model menu is portalled out of the box, but is part of it.
    act(() => screen.getByRole('button', { name: 'Model option' }).focus());
    await settle();
    expect(resting()).toBe(false);

    act(() => screen.getByRole('button', { name: 'A step' }).focus());
    expect(resting()).toBe(false);
    await settle();
    expect(resting()).toBe(true);
  });

  it('waits for a press elsewhere to end, so the row under it does not move first', async () => {
    render(<Composer />);
    act(() => screen.getByLabelText('Message').focus());
    const step = screen.getByRole('button', { name: 'A step' });

    fireEvent.pointerDown(step);
    act(() => step.focus());
    await settle();
    expect(resting()).toBe(false);

    fireEvent.pointerUp(step);
    fireEvent.click(step);
    await settle();
    expect(resting()).toBe(true);
  });

  it('keeps one set of listeners for the end of a press, and drops it on unmount', async () => {
    // Calls through: only the signals each wait was given are read.
    const add = vi.spyOn(window, 'addEventListener');
    const signals = () =>
      add.mock.calls.flatMap(([type, , options]) =>
        type === 'pointerup' && typeof options === 'object' && options.signal
          ? [options.signal]
          : [],
      );
    const { unmount } = render(<Composer />);
    const box = screen.getByLabelText('Message');
    const step = screen.getByRole('button', { name: 'A step' });
    act(() => box.focus());

    // Focus leaves twice during one press: the first wait is dropped.
    fireEvent.pointerDown(step);
    act(() => step.focus());
    await settle();
    act(() => box.focus());
    act(() => step.focus());
    await settle();
    expect(signals().map((signal) => signal.aborted)).toEqual([true, false]);

    // Gone before the press ends: nothing is left listening for it.
    unmount();
    expect(signals().map((signal) => signal.aborted)).toEqual([true, true]);
    add.mockRestore();
  });

  it('keeps focus that the window takes away, and comes back to it', async () => {
    render(<Composer />);
    const box = screen.getByLabelText('Message');
    act(() => box.focus());
    // The window lost focus: the box is still the active element.
    fireEvent.blur(box);
    fireEvent.focusOut(box);
    await settle();
    expect(resting()).toBe(false);
  });
});

describe('composerBox', () => {
  // Open, it starts at one line too and grows with the draft (useAutoGrow.ts).
  it('is one row with no controls while resting, and one row with them open', () => {
    expect(composerBox(true)).toMatchObject({ rows: 1, controls: 'hidden' });
    expect(composerBox(false)).toMatchObject({ rows: 1, controls: 'flex' });
    // Neither has the browser's resize grip or a fixed least height.
    for (const resting of [true, false]) {
      expect(composerBox(resting).className).not.toMatch(/resize-y|min-h-/);
    }
  });
});
