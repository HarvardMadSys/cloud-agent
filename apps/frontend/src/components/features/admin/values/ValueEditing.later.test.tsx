// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, expect, it, vi } from 'vitest';

import { deferred } from '@/test/deferred';

import { saveBar, saveIn } from './editingTestHelpers';
import { Editor, field, saver } from './editorTestFixture';

const held = vi.hoisted(() => ({ arrives: Promise.resolve() }));
vi.mock('./savedMessage', async (original) => {
  await held.arrives;
  return original();
});

afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

it('offers Save only once the code that offers Undo is there', async () => {
  const code = deferred<void>();
  held.arrives = code.promise;
  const server = saver();
  render(
    <Editor
      fields={[field('turns', 'number', { label: 'Running turns' })]}
      initial={{ turns: 6 }}
      server={server}
    />,
  );
  fireEvent.change(screen.getByRole('textbox', { name: 'Running turns' }), {
    target: { value: '8' },
  });
  fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
  const waiting = screen.getByRole('dialog', { name: 'Review' });
  // The rest of the review is loaded: it would have replaced this by now.
  await act(() => import('./ValueReview').then(() => undefined));
  await act(async () => {});
  expect(waiting).toBeInTheDocument();
  expect(within(waiting).queryByRole('button', { name: 'Save' })).toBeNull();

  code.resolve();
  saveIn(await screen.findByRole('dialog', { name: 'Review 1 change' }));
  expect(await screen.findByRole('button', { name: 'Undo' })).toBeVisible();
  expect(server.sent).toHaveLength(1);
});
