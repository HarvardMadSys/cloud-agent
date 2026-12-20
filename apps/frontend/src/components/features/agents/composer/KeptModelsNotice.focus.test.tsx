// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { listKeptModels, type KeptModelOffer } from '@/lib/api/modelConnections';
import { agentConfig } from '@/test/connectionConfig';

import { NEW_TASK_PROMPT_ID } from '../firstRun';
import { KeptModelsNotice } from './KeptModelsNotice';

// Not now takes the whole line away, and a browser gives the focus it had to
// the page: the new-task box takes it. Where focus goes in the list the line
// opens is `NewModelsPopover.test.tsx`'s; in Settings → Models it is
// `ModelConnectionCard.focus.test.tsx`'s.

vi.mock('@/lib/api/modelConnections', () => ({
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
}));

const OFFER: KeptModelOffer = {
  connection_id: 'mconn_1',
  connection_name: 'Example Inference',
  models: ['kept-b', 'kept-c', 'kept-d'],
  room: 14,
};

/** The line where tasks start, below the new-task box. */
function renderNotice() {
  const config = agentConfig({ model_connections_enabled: true, kept_models: true });
  render(
    <>
      <textarea id={NEW_TASK_PROMPT_ID} aria-label="New task" />
      <KeptModelsNotice config={config} />
      <button type="button">Elsewhere</button>
    </>,
  );
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(listKeptModels).mockResolvedValue([OFFER]);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('gives focus to the new-task box once Not now sets the models aside and the line goes', async () => {
  renderNotice();
  const notNow = await screen.findByRole('button', { name: 'Not now' });
  act(() => notNow.focus());
  fireEvent.click(notNow);
  expect(screen.queryByRole('button', { name: /new models? available/ })).toBeNull();
  expect(screen.getByRole('textbox', { name: 'New task' })).toHaveFocus();
});

it('leaves focus where it is when the line did not have it', async () => {
  renderNotice();
  const notNow = await screen.findByRole('button', { name: 'Not now' });
  const elsewhere = screen.getByRole('button', { name: 'Elsewhere' });
  act(() => elsewhere.focus());
  // A click that does not move focus, as Safari's on a button does not.
  fireEvent.click(notNow);
  expect(screen.queryByRole('button', { name: /new models? available/ })).toBeNull();
  expect(elsewhere).toHaveFocus();
});
