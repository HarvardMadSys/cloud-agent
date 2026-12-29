// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { PhoneMessageActions } from './PhoneMessageActions';

afterEach(cleanup);

function show(props: Partial<ComponentProps<typeof PhoneMessageActions>> = {}) {
  render(
    <PhoneMessageActions
      live={false}
      stopping={false}
      onStop={() => {}}
      drafted={false}
      label="Send"
      disabled={false}
      busy={false}
      {...props}
    />,
  );
  return screen.queryAllByRole('button').map((button) => button.getAttribute('aria-label'));
}

it.each([
  [{}, []],
  [{ drafted: true }, ['Send']],
  [{ live: true }, ['Stop']],
  [{ live: true, drafted: true, label: 'Queue' }, ['Stop', 'Queue']],
  // The box empties as its message goes, and Send says that it is on its way.
  [{ busy: true }, ['Send']],
])('offers what the box is ready for: %o', (props, names) => {
  expect(show(props)).toEqual(names);
});

it('stops the run once, and keeps the focus while it stops', () => {
  const onStop = vi.fn();
  show({ live: true, stopping: true, onStop });
  const stop = screen.getByRole('button', { name: 'Stopping…' });
  fireEvent.click(stop);
  expect(onStop).not.toHaveBeenCalled();
  expect(stop).toHaveAttribute('aria-disabled', 'true');
  expect(stop).toBeEnabled();
});

it('does not stop the run for a second tap on the Send that Stop took the place of', () => {
  vi.useFakeTimers();
  try {
    const onStop = vi.fn();
    const box = (props: Partial<ComponentProps<typeof PhoneMessageActions>>) => (
      <PhoneMessageActions
        live={false}
        stopping={false}
        onStop={onStop}
        drafted={false}
        label="Send"
        disabled={false}
        busy={false}
        {...props}
      />
    );
    const { rerender } = render(box({ busy: true }));
    rerender(box({ live: true }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(onStop).not.toHaveBeenCalled();
    vi.advanceTimersByTime(500);
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(onStop).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});
