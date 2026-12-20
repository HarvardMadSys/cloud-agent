// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { DISMISSED_KEPT_MODELS } from '@/components/features/settings/newModels';
import {
  addConnectionModel,
  CHECK_LIMIT,
  listKeptModels,
  type KeptModelOffer,
  type ModelConnection,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { agentConfig } from '@/test/connectionConfig';

import { NEW_TASK_PROMPT_ID } from '../firstRun';
import { KeptModelsNotice } from './KeptModelsNotice';

// The list the new-models line opens: the models it counts, each with an Add
// that does what Settings → Models' Add does, what adding costs beside them,
// and a link to the same models in Settings. The calls are mocked; the rest,
// the error vocabulary included, is real.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
}));

const OFFER: KeptModelOffer = {
  connection_id: 'mconn_1',
  connection_name: 'Example Inference',
  models: ['kept-b', 'kept-c', 'kept-d'],
  room: 14,
};

const saved = { id: 'mconn_1' } as ModelConnection;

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

/** The line's button, by the count it says. */
const line = (count: string) =>
  screen.findByRole('button', { name: new RegExp(`^${count} available\\s+Review$`) });

/** Opens the list from the line, as a click does. */
async function openList(count = '3 new models') {
  const button = await line(count);
  fireEvent.click(button);
  return { button, list: screen.getByRole('dialog', { name: 'New models' }) };
}

/** Press as a keyboard user would: it has focus, and it is clicked. */
function press(control: HTMLElement) {
  act(() => control.focus());
  fireEvent.click(control);
}

/** A request held open until the test answers it. */
function held<T>() {
  let answer!: (value: T) => void;
  let refuse!: (cause: unknown) => void;
  const promise = new Promise<T>((resolve, reject) => {
    answer = resolve;
    refuse = reject;
  });
  return {
    promise,
    answer: (value: T) => act(async () => answer(value)),
    refuse: (cause: unknown) => act(async () => refuse(cause)),
  };
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(listKeptModels).mockReset().mockResolvedValue([OFFER]);
  vi.mocked(addConnectionModel).mockReset();
});
afterEach(cleanup);

describe('the new-models list', () => {
  it('lists each new model by name with an Add, what adding costs, and the way to Settings', async () => {
    renderNotice();
    const { button, list } = await openList();

    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(button).toHaveAttribute('aria-controls', list.id);
    const rows = within(list).getAllByRole('listitem');
    expect(rows.map((row) => row.firstElementChild?.textContent)).toEqual([
      'kept-b',
      'kept-c',
      'kept-d',
    ]);
    for (const [index, model] of ['kept-b', 'kept-c', 'kept-d'].entries()) {
      expect(within(rows[index]).getByRole('button', { name: `Add ${model}` })).toHaveTextContent(
        /^Add$/,
      );
    }
    // What adding costs, beside the buttons.
    expect(within(list).getByRole('group', { name: 'Example Inference' })).toHaveTextContent(
      'Adding one first checks it with this connection’s key, which uses one of your hourly checks; your provider may bill those few requests.',
    );
    // One connection: the list's own title says what these are.
    expect(list).not.toHaveTextContent('Also available on');
    expect(within(list).getByRole('link', { name: 'Open Settings → Models' })).toHaveAttribute(
      'href',
      '/settings/models#settings-new-models',
    );
    expect(within(list).getByRole('button', { name: 'Add kept-b' })).toHaveFocus();
    expect(addConnectionModel).not.toHaveBeenCalled();
  });

  it('lists what the line counts: a model set aside in this browser is not offered here', async () => {
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(['kept-c']));
    renderNotice();
    const { list } = await openList('2 new models');

    expect(within(list).getByRole('button', { name: 'Add kept-b' })).toBeInTheDocument();
    expect(within(list).getByRole('button', { name: 'Add kept-d' })).toBeInTheDocument();
    expect(within(list).queryByRole('button', { name: 'Add kept-c' })).toBeNull();
  });

  it('adds one as Settings → Models does, keeps focus while it is checked, then moves it to the next', async () => {
    const adding = held<ModelConnection>();
    vi.mocked(addConnectionModel).mockReturnValueOnce(adding.promise);
    renderNotice();
    const { list } = await openList();
    // Read again once the connection changes: the provider no longer offers it.
    vi.mocked(listKeptModels).mockResolvedValue([
      { ...OFFER, models: ['kept-c', 'kept-d'], room: 13 },
    ]);

    press(within(list).getByRole('button', { name: 'Add kept-b' }));

    expect(addConnectionModel).toHaveBeenCalledWith('mconn_1', 'kept-b');
    expect(within(list).getByRole('status')).toHaveTextContent('Checking kept-b with your key.');
    const busy = within(list).getByRole('button', { name: 'Adding kept-b…' });
    expect(busy).toHaveTextContent(/^Adding…$/);
    expect(busy).toHaveAttribute('aria-disabled', 'true');
    expect(busy).toHaveFocus();
    // Another press waits for this one.
    fireEvent.click(within(list).getByRole('button', { name: 'Add kept-c' }));
    expect(addConnectionModel).toHaveBeenCalledTimes(1);

    await adding.answer(saved);

    expect(within(list).queryByRole('button', { name: /kept-b/ })).toBeNull();
    expect(within(list).getByRole('button', { name: 'Add kept-c' })).toHaveFocus();
    expect(await line('2 new models')).toHaveAttribute('aria-expanded', 'true');
    // The composer and the line read the owner's connections again.
    await waitFor(() => expect(listKeptModels).toHaveBeenCalledTimes(2));
    expect(within(list).getByRole('button', { name: 'Add kept-c' })).toHaveFocus();
  });

  it('gives focus to the new-task box once the last new model is added and the line goes', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([{ ...OFFER, models: ['kept-b'] }]);
    vi.mocked(addConnectionModel).mockResolvedValue(saved);
    renderNotice();
    const { list } = await openList('1 new model');

    press(within(list).getByRole('button', { name: 'Add kept-b' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.queryByRole('button', { name: /new models? available/ })).toBeNull();
    expect(screen.getByRole('textbox', { name: 'New task' })).toHaveFocus();
  });

  it('says why a model was not added, and still offers and counts it', async () => {
    const adding = held<ModelConnection>();
    vi.mocked(addConnectionModel).mockReturnValueOnce(adding.promise);
    renderNotice();
    const { list } = await openList();

    press(within(list).getByRole('button', { name: 'Add kept-b' }));
    await adding.refuse(new APIError(CHECK_LIMIT, 'Too many checks.', 429));

    expect(within(list).getByRole('alert')).toHaveTextContent(
      'Too many verifications in the last hour. Nothing was added; try again later.',
    );
    expect(within(list).getByRole('button', { name: 'Add kept-b' })).toHaveFocus();
    expect(await line('3 new models')).toBeInTheDocument();
  });

  it('names each connection when several offer models, and keeps a model offered to the other after adding it to one', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([
      { ...OFFER, models: ['kept-b', 'kept-c'] },
      {
        ...OFFER,
        connection_id: 'mconn_2',
        connection_name: 'Second Inference',
        models: ['kept-b'],
      },
    ]);
    vi.mocked(addConnectionModel).mockResolvedValue(saved);
    renderNotice();
    const { list } = await openList('2 new models');

    const second = within(list).getByRole('group', { name: 'Second Inference' });
    expect(second).toHaveTextContent(/^Second Inference/);
    expect(within(list).getByRole('group', { name: 'Example Inference' })).toBeInTheDocument();

    press(within(second).getByRole('button', { name: 'Add kept-b' }));

    await waitFor(() => expect(addConnectionModel).toHaveBeenCalledWith('mconn_2', 'kept-b'));
    // Added to the second only: still offered, and counted, for the first.
    await waitFor(() =>
      expect(within(list).queryByRole('group', { name: 'Second Inference' })).toBeNull(),
    );
    expect(await line('2 new models')).toBeInTheDocument();
    expect(
      within(within(list).getByRole('group', { name: 'Example Inference' })).getByRole('button', {
        name: 'Add kept-b',
      }),
    ).toBeInTheDocument();
  });

  it('cannot add to a connection that lists all it can, and gives focus to the way to Settings', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([{ ...OFFER, room: 0 }]);
    renderNotice();
    const { list } = await openList();

    expect(list).toHaveTextContent(
      'This connection lists as many models as it can. Remove one to add another.',
    );
    expect(within(list).getByRole('button', { name: 'Add kept-b' })).toBeDisabled();
    expect(within(list).getByRole('link', { name: 'Open Settings → Models' })).toHaveFocus();
  });
});

describe('closing the list', () => {
  it('closes on Escape and gives focus back to the line', async () => {
    renderNotice();
    const { button, list } = await openList();

    fireEvent.keyDown(within(list).getByRole('button', { name: 'Add kept-b' }), {
      key: 'Escape',
    });

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(button).toHaveFocus();
  });

  it('closes from the line, and where a press or focus goes outside it, leaving focus there', async () => {
    renderNotice();
    const { button } = await openList();
    fireEvent.click(button);
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(button);
    const elsewhere = screen.getByRole('button', { name: 'Elsewhere' });
    fireEvent.pointerDown(elsewhere);
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(button);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    // Tab past the list.
    act(() => elsewhere.focus());
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(elsewhere).toHaveFocus();
  });

  it('keeps the list open while focus moves within the line, to its Not now and back', async () => {
    renderNotice();
    const { button } = await openList();
    act(() => screen.getByRole('button', { name: 'Not now' }).focus());
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Not now' }));
    act(() => button.focus());
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('goes with the line when Not now sets the models aside', async () => {
    renderNotice();
    await openList();

    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByRole('button', { name: /new models? available/ })).toBeNull();
    expect(addConnectionModel).not.toHaveBeenCalled();
  });
});
