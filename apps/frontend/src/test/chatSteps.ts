import { fireEvent, screen, within } from '@testing-library/react';

/** The toggle of the row whose words start with `title`, or match it. */
export function stepToggle(title: string | RegExp, root: HTMLElement = document.body) {
  const name =
    typeof title === 'string'
      ? new RegExp(`^(Call failed)?\\s*${title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`)
      : title;
  return within(root).getByRole('button', { name });
}

/** That row, with what it opens. */
export function stepRow(title: string | RegExp, root?: HTMLElement): HTMLElement {
  return stepToggle(title, root).closest<HTMLElement>('[data-block-key]')!;
}

/** The way from an opened row to its step in Trajectory. */
export function trajectoryLink(title: string | RegExp, root?: HTMLElement): HTMLElement {
  if (stepToggle(title, root).getAttribute('aria-expanded') === 'false') {
    fireEvent.click(stepToggle(title, root));
  }
  return within(stepRow(title, root)).getByRole('button', { name: /Trajectory|轨迹/ });
}

/** What each step row says it did, in order. */
export function stepTitles(root: HTMLElement = document.body): string[] {
  return [...root.querySelectorAll('[data-block-key] button[aria-expanded] > .font-medium')].map(
    (title) => title.textContent ?? '',
  );
}

/** What the row says came of its step. */
export function stepResult(title: string | RegExp, root?: HTMLElement): HTMLElement | null {
  return stepToggle(title, root).querySelector<HTMLElement>('[data-step-result]');
}

/** The one line Compact draws for a stretch of work. */
export function workLine(name: string | RegExp): HTMLElement {
  return screen.getByRole('button', { name });
}

/** How many times each of a transcript's events is a place to read from. */
export function anchorCount(key: string): number {
  return document.querySelectorAll(`[data-block-key="${key}"]`).length;
}
