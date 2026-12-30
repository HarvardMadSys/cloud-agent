// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { Editor, field, saver } from './editorTestFixture';

const loaded = vi.hoisted(() => vi.fn());
vi.mock('./savedMessage', (original) => {
  loaded();
  return original();
});

afterEach(cleanup);

it('loads what offers Undo with the first change, and not with the save', async () => {
  const server = saver();
  render(
    <Editor
      fields={[field('turns', 'number', { label: 'Running turns' })]}
      initial={{ turns: 6 }}
      server={server}
    />,
  );
  expect(loaded).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole('textbox', { name: 'Running turns' }), {
    target: { value: '8' },
  });
  await waitFor(() => expect(loaded).toHaveBeenCalled());
  expect(server.save).not.toHaveBeenCalled();
});
