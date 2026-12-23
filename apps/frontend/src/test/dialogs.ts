import { fireEvent } from '@testing-library/react';
import { onTestFinished, vi } from 'vitest';

/** Presses the page behind the dialog on top. */
export function pressOutsideDialog(): void {
  const scrims = document.querySelectorAll('[data-dialog-scrim]');
  const scrim = scrims[scrims.length - 1]!;
  fireEvent.pointerDown(scrim);
  fireEvent.click(scrim);
}

/** The ways to say no to the confirmation on screen. */
export const REFUSALS: [name: string, refuse: () => void][] = [
  ['Cancel', sayNo],
  ['Escape', () => fireEvent.keyDown(document.activeElement!, { key: 'Escape' })],
  ['a press outside', pressOutsideDialog],
];

/** Says no to the confirmation on screen; useConfirm.test.tsx tries every way. */
export function sayNo(): void {
  fireEvent.click(document.querySelector('button[data-cancel]')!);
}

/** Says yes to the confirmation on screen, twice as fast as anyone can. */
export function sayYesTwice(): void {
  const yes = document.querySelector('button[data-confirm]')!;
  fireEvent.click(yes);
  fireEvent.click(yes);
}

/**
 * Answers every confirmation as it opens, through its own buttons, with what the returned mock
 * returns; the mock is called with the question's whole text. Watching ends with the test,
 * or with `stop`.
 */
export function answerConfirmations(yes = true) {
  const answer = vi.fn<(question: string) => boolean>(() => yes);
  const seen = new WeakSet<Element>();
  const observer = new MutationObserver(() => {
    const confirm = document.querySelector('[role="dialog"] button[data-confirm]');
    const dialog = confirm?.closest('[role="dialog"]');
    if (!confirm || !dialog || seen.has(dialog)) return;
    seen.add(dialog);
    const text = document.getElementById(dialog.getAttribute('aria-describedby') ?? '');
    fireEvent.click(
      answer(text?.textContent ?? '') ? confirm : dialog.querySelector('button[data-cancel]')!,
    );
  });
  observer.observe(document.body, { childList: true, subtree: true });
  const stop = () => observer.disconnect();
  onTestFinished(stop);
  return Object.assign(answer, { stop });
}
