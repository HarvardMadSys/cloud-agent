import { fireEvent, screen } from '@testing-library/react';
import { vi } from 'vitest';

const MENU = /^(Change access|More actions for .+)$/;

/** For tests: opens the menu at the head of an account and names what it offers. */
export function offered(): string[] {
  fireEvent.click(screen.getByRole('button', { name: MENU }));
  return screen.getAllByRole('menuitem').map((item) => item.textContent ?? '');
}

/** For tests: asks for `action` at the head of an account, and returns its question. */
export function ask(action: string): HTMLElement {
  const button = screen.queryByRole('button', {
    name: action === 'Decline application' ? 'Decline' : action,
  });
  if (button) fireEvent.click(button);
  else {
    offered();
    fireEvent.click(screen.getByRole('menuitem', { name: action }));
  }
  return screen.getByRole('dialog', { name: action });
}

/** For tests: what the head of somebody else's account is given beside it. */
export const heard = () => ({
  own: false,
  onDone: vi.fn(),
  onChanged: vi.fn(),
  onErased: vi.fn(),
  onClosed: vi.fn(),
});
