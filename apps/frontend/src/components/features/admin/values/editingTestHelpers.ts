import { fireEvent, screen, within } from '@testing-library/react';
// Loaded on first use, and both before the review is shown: here before the first test, so that no
// wait includes them.
import './savedMessage';
import './ValueReview';

/** For tests: the bar of unsaved changes, which stays in the page while there are none. */
export const saveBar = () => screen.getByRole('region', { name: 'Unsaved changes', hidden: true });

export async function openReview(): Promise<HTMLElement> {
  fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
  return screen.findByRole('dialog', { name: /^Review \d/ });
}

export const saveIn = (dialog: HTMLElement) =>
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
