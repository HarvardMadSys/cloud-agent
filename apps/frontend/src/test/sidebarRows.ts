import { fireEvent, screen, within } from '@testing-library/react';

/**
 * Choose `item` in the More menu of the sidebar row titled `title`. Pin, Unpin
 * and Archive are also buttons of the row, for a mouse; the menu is the way to
 * them that every reader has.
 */
export function chooseRowAction(
  title: string,
  item: 'Pin task' | 'Unpin task' | 'Archive task',
  scope: HTMLElement = document.body,
): void {
  fireEvent.click(within(scope).getByRole('button', { name: `More actions for ${title}` }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

/**
 * Open the sidebar's View options menu and return its button. The button sits
 * in the search panel, beside the field, so the panel is opened first when it
 * is closed.
 */
export function openViewOptions(): HTMLElement {
  if (!screen.queryByRole('button', { name: 'View options' }))
    fireEvent.click(screen.getByRole('button', { name: 'Search and filter tasks' }));
  const trigger = screen.getByRole('button', { name: 'View options' });
  fireEvent.click(trigger);
  return trigger;
}
