// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { held, press } from '@/test/heldRequest';
import { connectionList, modelConnection, readyModel } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// The list a later visit starts from is the one this account last saw. Another device may have
// changed a connection since, and the server does not refuse an edit made to an old version, so
// nothing is sent from that list until this visit has read it again.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  createModelAccount: vi.fn(),
}));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'owner-1',
}));

const connection = (name: string, models: string[], updated_at = 'first') =>
  modelConnection({
    id: `mconn_${name}`,
    name,
    models,
    model_status: models.map((model) => readyModel(model)),
    updated_at,
  });
const one = connection('One', ['m1', 'm2']);
const two = connection('Two', ['n1']);
const three = connection('Three', ['o1']);
/** What another device made of `one`. */
const added = connection('One', ['m1', 'm2', 'theirs'], 'second');

const card = (name: string) => screen.queryByRole('article', { name });
const button = (name: string | RegExp, within_?: HTMLElement | null) =>
  (within_ ? within(within_) : screen).getByRole('button', { name });
const field = () => screen.queryByLabelText('Connection name');
const toSave = () => screen.getByRole('list', { name: 'Models to save' });

/** Opens the page on `shown`, leaves, and opens it again with its read held. */
async function revisit(shown = [one, two], overrides: Partial<api.ModelConnectionList> = {}) {
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList(shown, overrides));
  const page = render(<ModelConnectionsSettings />);
  await screen.findByRole('article', { name: shown[0]?.name ?? 'none' }).catch(() => null);
  page.unmount();
  return again();
}

/** The next read, held. */
function again() {
  const read = held<api.ModelConnectionList>();
  vi.mocked(api.listModelConnections).mockReset().mockReturnValue(read.promise);
  render(<ModelConnectionsSettings />);
  return read;
}

function confirmOn(name: string, item: 'Delete' | 'Disable') {
  press(button(`More actions for ${name}`));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
  const confirm = button('Confirm', card(name));
  act(() => confirm.focus());
  return confirm;
}

beforeEach(() => {
  vi.resetAllMocks();
  clearAccountResources();
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
});
afterEach(cleanup);

describe('an edit begun on the last list', () => {
  it('is made to the list as it is now: another device’s model stays', async () => {
    const read = await revisit();
    fireEvent.click(button('Edit', card('One')));
    fireEvent.change(screen.getByLabelText('Model IDs'), { target: { value: 'mine' } });
    fireEvent.click(button('Remove m2'));
    await read.answer(connectionList([added, two]));

    expect(toSave()).toHaveTextContent('theirs');
    expect(toSave()).not.toHaveTextContent('m2');
    vi.mocked(api.updateModelConnection).mockResolvedValue({ ...added, updated_at: 'third' });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(api.updateModelConnection).toHaveBeenCalledWith(one.id, {
      models: ['m1', 'theirs', 'mine'],
    });
  });

  it('waits to be saved until the list is read, and is then sent', async () => {
    const read = await revisit();
    vi.mocked(api.updateModelConnection).mockResolvedValue({ ...one, name: 'Mine' });
    fireEvent.click(button('Edit', card('One')));
    fireEvent.change(field()!, { target: { value: 'Mine' } });
    await act(async () => press(button('Save')));
    expect(api.updateModelConnection).not.toHaveBeenCalled();
    expect(button('Working…')).toHaveFocus();

    await read.answer(connectionList([one, two]));
    expect(api.updateModelConnection).toHaveBeenCalledWith(one.id, { name: 'Mine' });
    expect(await screen.findByRole('article', { name: 'Mine' })).toBeInTheDocument();
  });

  it('is not sent where the connection had changed: it says so and shows the change', async () => {
    const read = await revisit();
    fireEvent.click(button('Edit', card('One')));
    fireEvent.change(screen.getByLabelText('Model IDs'), { target: { value: 'mine' } });
    await act(async () => fireEvent.click(button('Verify and save')));
    await read.answer(connectionList([added, two]));

    expect(api.updateModelConnection).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('Nothing was saved; try again.');
    expect(toSave()).toHaveTextContent('theirs');
    vi.mocked(api.updateModelConnection).mockResolvedValue({ ...added, updated_at: 'third' });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(api.updateModelConnection).toHaveBeenCalledWith(one.id, {
      models: ['m1', 'm2', 'theirs', 'mine'],
    });
  });

  it('closes when the connection is gone, says so, and gives focus to Add connection', async () => {
    const read = await revisit();
    fireEvent.click(button('Edit', card('One')));
    expect(field()).toHaveFocus();
    await read.answer(connectionList([two]));

    expect(field()).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('One has been deleted.');
    expect(button('Add connection')).toHaveFocus();
    // Opening another form takes the line away.
    fireEvent.click(button('Edit', card('Two')));
    expect(field()).toHaveValue('Two');
    expect(screen.queryByText('One has been deleted.')).not.toBeInTheDocument();
  });
});

describe('an action confirmed on the last list', () => {
  it.each(['Disable', 'Delete'] as const)('%s waits for the read', async (item) => {
    const read = await revisit();
    vi.mocked(api.updateModelConnection).mockResolvedValue({ ...added, enabled: false });
    const confirm = confirmOn('One', item);
    await act(async () => fireEvent.click(confirm));
    expect(confirm).toHaveAttribute('aria-disabled', 'true');
    expect(api.updateModelConnection).not.toHaveBeenCalled();
    expect(api.deleteModelConnection).not.toHaveBeenCalled();

    // What it does holds for the connection as it is now.
    await read.answer(connectionList([added, two]));
    if (item === 'Delete') {
      expect(api.deleteModelConnection).toHaveBeenCalledWith(one.id);
      expect(card('One')).not.toBeInTheDocument();
      expect(button('Edit', card('Two'))).toHaveFocus();
      expect(screen.queryByRole('status')).not.toBeInTheDocument();
    } else {
      expect(api.updateModelConnection).toHaveBeenCalledWith(one.id, { enabled: false });
      expect(card('One')).toHaveTextContent('Disabled');
      expect(button('More actions for One')).toHaveFocus();
    }
  });

  it('is not sent for a connection that is gone', async () => {
    const read = await revisit();
    const confirm = confirmOn('One', 'Delete');
    await act(async () => fireEvent.click(confirm));
    await read.answer(connectionList([two]));
    expect(api.deleteModelConnection).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('One has been deleted.');
    expect(button('Edit', card('Two'))).toHaveFocus();
  });

  it('is not sent when the list cannot be read; the next press reads it again', async () => {
    const read = await revisit();
    const confirm = confirmOn('One', 'Delete');
    await act(async () => fireEvent.click(confirm));
    await read.refuse(new Error('offline'));
    expect(within(card('One')!).getByRole('alert')).toHaveTextContent('The request failed.');
    expect(api.deleteModelConnection).not.toHaveBeenCalled();

    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([one, two]));
    await act(async () => fireEvent.click(confirm));
    expect(api.listModelConnections).toHaveBeenCalledTimes(2);
    expect(api.deleteModelConnection).toHaveBeenCalledWith(one.id);
  });

  it('does not make a second account where another device has set one up', async () => {
    const offer = { sign_in: { name: 'Example Inference', creates_account: true } };
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([], offer));
    const page = render(<ModelConnectionsSettings />);
    await screen.findByRole('button', { name: 'Set up models' });
    page.unmount();
    const read = again();
    await act(async () => fireEvent.click(button('Set up models')));
    await read.answer(connectionList([one]));
    expect(api.createModelAccount).not.toHaveBeenCalled();
    expect(card('One')).toBeInTheDocument();
  });
});

describe('focus on a card the read changes', () => {
  it.each([
    ['the next card', [one, two, three], 'Two', [one, three], 'Three'],
    ['the one before the last', [one, two, three], 'Three', [one, two], 'Two'],
  ])('goes to %s when it is gone', async (_, shown, on, now, next) => {
    const read = await revisit(shown);
    confirmOn(on, 'Delete');
    await read.answer(connectionList(now));
    expect(button('Edit', card(next))).toHaveFocus();
    expect(screen.getByRole('status')).toHaveTextContent(`${on} has been deleted.`);
  });

  it('goes to Add connection when none is left', async () => {
    const read = await revisit([one]);
    confirmOn('One', 'Delete');
    await read.answer(connectionList([]));
    expect(button('Add connection')).toHaveFocus();
  });

  it('stays on the same control of a card drawn anew', async () => {
    const read = await revisit();
    act(() => button('Edit', card('One')).focus());
    await read.answer(connectionList([added, two]));
    expect(button('Edit', card('One'))).toHaveFocus();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('is not taken from where the owner moved it', async () => {
    const read = await revisit();
    confirmOn('One', 'Delete');
    act(() => button('Edit', card('Two')).focus());
    await read.answer(connectionList([two]));
    expect(button('Edit', card('Two'))).toHaveFocus();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});

describe('a save whose end is not known', () => {
  const rename = async (from: string, to: string) => {
    fireEvent.click(button('Edit', card(from)));
    fireEvent.change(field()!, { target: { value: to } });
    await act(async () => fireEvent.click(button('Save')));
  };

  it.each([
    ['got no answer', new APIError('NETWORK_ERROR', 'offline')],
    ['met a failing server', new APIError('SERVER_ERROR', 'HTTP 502', 502)],
  ])('leaves no list for the next visit when it %s, whatever is saved after', async (_, cause) => {
    const read = await revisit();
    await read.answer(connectionList([one, two]));
    vi.mocked(api.updateModelConnection).mockRejectedValueOnce(cause);
    await rename('One', 'Perhaps');
    expect(screen.getByRole('alert')).toBeInTheDocument();
    fireEvent.click(button('Cancel'));
    vi.mocked(api.updateModelConnection).mockResolvedValue({ ...two, name: 'Saved' });
    await rename('Two', 'Saved');
    expect(card('Saved')).toBeInTheDocument();
    cleanup();

    again();
    expect(card('One')).not.toBeInTheDocument();
    expect(card('Saved')).not.toBeInTheDocument();
  });

  it('keeps the list after a refusal, which saved nothing', async () => {
    const read = await revisit();
    await read.answer(connectionList([one, two]));
    vi.mocked(api.updateModelConnection).mockRejectedValueOnce(
      new APIError('model_connection_name_taken', 'taken', 409),
    );
    await rename('One', 'Two');
    fireEvent.click(button('Cancel'));
    vi.mocked(api.updateModelConnection).mockResolvedValue({ ...two, name: 'Saved' });
    await rename('Two', 'Saved');
    cleanup();

    again();
    expect(card('One')).toBeInTheDocument();
    expect(card('Saved')).toBeInTheDocument();
  });

  it('reads the list again when the server says the connection had changed', async () => {
    const read = await revisit();
    await read.answer(connectionList([one, two]));
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([added, two]));
    vi.mocked(api.updateModelConnection).mockRejectedValueOnce(
      new APIError(api.CONNECTION_CHANGED, 'changed', 409),
    );
    fireEvent.click(button('Edit', card('One')));
    fireEvent.change(screen.getByLabelText('Model IDs'), { target: { value: 'mine' } });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(screen.getByRole('alert')).toHaveTextContent('Nothing was saved; try again.');

    vi.mocked(api.updateModelConnection).mockResolvedValue({ ...added, updated_at: 'third' });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(api.updateModelConnection).toHaveBeenLastCalledWith(one.id, {
      models: ['m1', 'm2', 'theirs', 'mine'],
    });
  });
});
