// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { AddWorkspace } from './AddWorkspace';

// The New project panel whose code could not be downloaded.

vi.mock('./WorkspaceChoices', () => {
  throw new Error('offline');
});

afterEach(cleanup);

it('takes the focus, so that Tab reaches Retry', async () => {
  render(
    <LocaleProvider>
      <AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />
    </LocaleProvider>,
  );
  const trigger = screen.getByRole('button', { name: 'New project' });
  trigger.focus();
  fireEvent.click(trigger);
  const panel = screen.getByRole('dialog', { name: 'New project' });
  expect(panel).toHaveFocus();
  const retry = await screen.findByRole('button', { name: 'Retry' });

  // Tab goes on to the buttons, and from the last of them out of the panel.
  expect(fireEvent.keyDown(panel, { key: 'Tab' })).toBe(true);
  expect(panel).toBeInTheDocument();
  retry.focus();
  fireEvent.keyDown(retry, { key: 'Tab' });
  expect(panel).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();

  // Shift+Tab from the panel itself goes back to its button.
  fireEvent.click(trigger);
  const again = screen.getByRole('dialog', { name: 'New project' });
  expect(fireEvent.keyDown(again, { key: 'Tab', shiftKey: true })).toBe(false);
  expect(trigger).toHaveFocus();
});
