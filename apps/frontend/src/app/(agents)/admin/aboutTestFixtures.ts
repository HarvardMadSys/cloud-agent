import { fireEvent, screen } from '@testing-library/react';

/** For tests: opens the (i) beside `name` and returns the popover with its text. */
export function openAbout(name: string): HTMLElement {
  const label = `About ${name}`;
  fireEvent.click(screen.getByRole('button', { name: label }));
  return screen.getByRole('dialog', { name: label });
}
