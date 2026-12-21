import { fireEvent, screen, within } from '@testing-library/react';

/**
 * Choose `item` in the More menu of the sidebar row titled `title`. A row's
 * Pin, Unpin and Archive are items of that menu, not buttons of the row.
 */
export function chooseRowAction(
  title: string,
  item: 'Pin task' | 'Unpin task' | 'Archive task',
  scope: HTMLElement = document.body,
): void {
  fireEvent.click(within(scope).getByRole('button', { name: `More actions for ${title}` }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}
