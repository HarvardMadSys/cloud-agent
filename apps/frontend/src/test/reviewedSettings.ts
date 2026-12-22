import { fireEvent, screen, within } from '@testing-library/react';

export function startEditing(card: string): void {
  fireEvent.click(screen.getByRole('button', { name: `Edit ${card}` }));
}

export function reviewChanges(card: string): HTMLElement {
  fireEvent.click(screen.getByRole('button', { name: `Review ${card} changes` }));
  return screen.getByRole('dialog', { name: 'Review changes' });
}

export function applyChanges(dialog: HTMLElement = screen.getByRole('dialog')): void {
  fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
}

export function reviewAndApply(card: string): HTMLElement {
  const dialog = reviewChanges(card);
  applyChanges(dialog);
  return dialog;
}
