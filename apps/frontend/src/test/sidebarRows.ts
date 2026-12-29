import { fireEvent, screen, within } from '@testing-library/react';
// Loaded on first use: here before the first test, so that no wait includes it.
import '@/components/features/agents/sidebar/WorkspaceChoices';

export function chooseRowAction(
  title: string,
  item: 'Pin task' | 'Unpin task' | 'Archive task',
  scope: HTMLElement = document.body,
): void {
  fireEvent.click(within(scope).getByRole('button', { name: `More actions for ${title}` }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

export function openViewOptions(): HTMLElement {
  if (!screen.queryByRole('button', { name: 'View options' }))
    fireEvent.click(screen.getByRole('button', { name: 'Search and filter tasks' }));
  const trigger = screen.getByRole('button', { name: 'View options' });
  fireEvent.click(trigger);
  return trigger;
}
