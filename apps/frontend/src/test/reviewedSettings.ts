import { fireEvent, screen, within } from '@testing-library/react';

/**
 * Settings cards are read-only until Edit, and save through a review. These
 * take a test through those steps by the names the buttons give the card.
 */

/** Clicks the card's Edit button, as "Edit CloudLab defaults". */
export function startEditing(card: string): void {
  fireEvent.click(screen.getByRole('button', { name: `Edit ${card}` }));
}

/** Clicks the card's Review changes button and returns the review it opens. */
export function reviewChanges(card: string): HTMLElement {
  fireEvent.click(screen.getByRole('button', { name: `Review ${card} changes` }));
  return screen.getByRole('dialog', { name: 'Review changes' });
}

/** Clicks Apply changes in the open review. */
export function applyChanges(dialog: HTMLElement = screen.getByRole('dialog')): void {
  fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
}

/** Clicks the card's Review changes button, then Apply changes in the review it opens. */
export function reviewAndApply(card: string): HTMLElement {
  const dialog = reviewChanges(card);
  applyChanges(dialog);
  return dialog;
}
