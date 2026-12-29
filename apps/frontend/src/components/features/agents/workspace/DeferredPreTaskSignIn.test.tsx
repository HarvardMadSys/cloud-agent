// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { cancelPreTaskSignIn, startPreTaskSignIn } from '@/lib/api/preTaskSignIn';
import { DeferredPreTaskSignIn } from './DeferredPreTaskSignIn';
// Loaded on first use: here before the first test, so that no wait includes it.
import './PreTaskSignInDialog';

vi.mock('@/lib/api/preTaskSignIn', () => ({
  startPreTaskSignIn: vi.fn(() => new Promise(() => {})),
  streamPreTaskSignIn: vi.fn(),
  sendPreTaskSignInInput: vi.fn(),
  completePreTaskSignIn: vi.fn(),
  cancelPreTaskSignIn: vi.fn(),
}));

afterEach(cleanup);

it('starts the sign-in once a plan is chosen, not when one is offered', async () => {
  const onClose = vi.fn();
  const { rerender } = render(<DeferredPreTaskSignIn offered target={null} onClose={onClose} />);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(startPreTaskSignIn).not.toHaveBeenCalled();

  const target = { runtime: 'grok', agent: 'Grok Build', account: 'Grok' };
  rerender(<DeferredPreTaskSignIn offered target={target} onClose={onClose} />);
  expect(await screen.findByText('Starting Grok Build sign-in…')).toBeVisible();
  expect(screen.getByRole('dialog', { name: 'Sign in to Grok' })).toBeVisible();
  await waitFor(() => expect(startPreTaskSignIn).toHaveBeenCalledExactlyOnceWith('grok'));

  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(onClose).toHaveBeenCalledOnce();
  expect(cancelPreTaskSignIn).not.toHaveBeenCalled();
});
