import { act, fireEvent } from '@testing-library/react';
import { expect } from 'vitest';

/** A request the test settles when it chooses; `answer` and `refuse` wait for the page as well. */
export function held<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return {
    promise,
    resolve,
    reject,
    answer: (value: T) => act(async () => resolve(value)),
    refuse: (cause: unknown) => act(async () => reject(cause)),
  };
}

/** Press as a keyboard user would: the control has focus, and it is clicked. */
export function press(control: HTMLElement) {
  act(() => control.focus());
  fireEvent.click(control);
}

/** `control` keeps focus while its request is out, and a second press sends nothing more. */
export function expectWaiting(control: HTMLElement, request?: unknown, calls = 1) {
  expect(control).toHaveAttribute('aria-disabled', 'true');
  expect(control).toBeEnabled();
  expect(control).toHaveFocus();
  fireEvent.click(control);
  if (request) expect(request).toHaveBeenCalledTimes(calls);
}

/** `control` can be pressed: it is not `disabled`, nor held while a request is out. */
export function expectReady(control: HTMLElement) {
  expect(control).toBeEnabled();
  expect(control).not.toHaveAttribute('aria-disabled', 'true');
}
