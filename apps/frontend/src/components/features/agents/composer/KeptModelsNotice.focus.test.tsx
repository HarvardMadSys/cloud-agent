// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  addConnectionModel,
  listKeptModels,
  type KeptModelOffer,
  type ModelConnection,
} from '@/lib/api/modelConnections';
import { agentConfig } from '@/test/connectionConfig';

import { NEW_TASK_PROMPT_ID } from '../firstRun';
import { KeptModelsNotice } from './KeptModelsNotice';

// An added model's Add goes with it, and a browser gives focus to the page:
// the next model's Add takes it, else one before it, else the new-task box.
// Not now takes the whole notice away, so the new-task box takes it then.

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

/** The notice where tasks start, above the new-task box. */
function renderNotice() {
  const config = agentConfig({ model_connections_enabled: true, kept_models: true });
  render(
    <>
      <KeptModelsNotice config={config} />
      <textarea id={NEW_TASK_PROMPT_ID} aria-label="New task" />
    </>,
  );
}

/** Each add held open until the test answers it. */
function heldAdds() {
  const answers: Array<() => void> = [];
  vi.mocked(addConnectionModel).mockImplementation(
    () =>
      new Promise((resolve) => {
        answers.push(() => resolve({ id: OFFER.connection_id } as ModelConnection));
      }),
  );
  return { answer: () => act(async () => answers.shift()?.()) };
}

/** Press a model's Add as a keyboard user would: it has focus, and it is clicked. */
function pressAdd(model: string, scope: HTMLElement = document.body) {
  const button = within(scope).getByRole('button', { name: `Add ${model}` });
  act(() => button.focus());
  fireEvent.click(button);
  return button;
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(listKeptModels).mockResolvedValue([OFFER]);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('gives focus to the next model’s Add once one is added, else one before it, else the new-task box', async () => {
  const adds = heldAdds();
  renderNotice();
  await screen.findByRole('button', { name: 'Add kept-b' });

  // While it is added, the pressed Add keeps focus, and a press adds nothing more.
  const pressed = pressAdd('kept-c');
  expect(pressed).toHaveTextContent('Adding kept-c…');
  expect(pressed).toHaveAttribute('aria-disabled', 'true');
  expect(pressed).toHaveFocus();
  fireEvent.click(pressed);
  expect(addConnectionModel).toHaveBeenCalledTimes(1);
  await adds.answer();
  expect(pressed).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Add kept-d' })).toHaveFocus();

  // The last one hands it to the one before it, past kept-c, already added.
  pressAdd('kept-d');
  await adds.answer();
  expect(screen.getByRole('button', { name: 'Add kept-b' })).toHaveFocus();

  // Nothing is left to add: the new-task box takes it.
  pressAdd('kept-b');
  await adds.answer();
  expect(screen.queryByRole('button', { name: /^Add / })).toBeNull();
  expect(screen.getByRole('textbox', { name: 'New task' })).toHaveFocus();
  expect(addConnectionModel).toHaveBeenCalledTimes(3);
});

it('gives focus to the next connection’s first Add once one connection’s last is added', async () => {
  vi.mocked(listKeptModels).mockResolvedValue([
    { ...OFFER, models: ['kept-b'] },
    { ...OFFER, connection_id: 'mconn_2', connection_name: 'Second Inference', models: ['kept-b'] },
  ]);
  const adds = heldAdds();
  renderNotice();
  const first = await screen.findByRole('group', { name: 'Example Inference' });
  pressAdd('kept-b', first);
  await adds.answer();
  const second = screen.getByRole('group', { name: 'Second Inference' });
  expect(within(second).getByRole('button', { name: 'Add kept-b' })).toHaveFocus();
});

it('gives focus to the new-task box once Not now sets the models aside and the notice goes', async () => {
  renderNotice();
  const notNow = await screen.findByRole('button', { name: 'Not now' });
  act(() => notNow.focus());
  fireEvent.click(notNow);
  expect(screen.queryByRole('region')).toBeNull();
  expect(screen.getByRole('textbox', { name: 'New task' })).toHaveFocus();
});
