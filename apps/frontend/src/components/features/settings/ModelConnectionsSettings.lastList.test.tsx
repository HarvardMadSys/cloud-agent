// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import * as edits from '@/lib/api/modelConnectionEdits';
import * as api from '@/lib/api/modelConnections';
import { createModelAccount } from '@/lib/api/modelSetup';
import { APIError } from '@/lib/utils/errors';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { connectionList, modelConnection, readyModel } from '@/test/modelConnections';
import { announceModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// The list a later visit starts from is the one this account last saw. Another device may have
// changed a connection since, and the server does not refuse an edit made to an old version, so
// nothing is sent from that list until this visit has read it again.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
}));
vi.mock('@/lib/api/modelSetup', () => ({ createModelAccount: vi.fn(), SETUP_RUNNING: 'running' }));
vi.mock('@/lib/api/modelConnectionEdits', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnectionEdits')>()),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  refreshModelConnectionEfforts: vi.fn(),
  recheckConnectionModel: vi.fn(),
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
    relayed: true,
    model_status: models.map((model) => readyModel(model)),
    updated_at,
  });
const one = connection('One', ['m1', 'm2']);
/** `one` with a model some agent cannot use, which offers Re-check. */
const limited = {
  ...one,
  model_status: [
    readyModel('m1', { unavailable: { 'claude-code': ['anthropic_messages'] } }),
    readyModel('m2'),
  ],
};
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
    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...added, updated_at: 'third' });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(edits.updateModelConnection).toHaveBeenCalledWith(
      one.id,
      {
        models: ['m1', 'theirs', 'mine'],
      },
      expect.any(Function),
    );
  });

  it('waits to be saved until the list is read, and is then sent', async () => {
    const read = await revisit();
    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...one, name: 'Mine' });
    fireEvent.click(button('Edit', card('One')));
    fireEvent.change(field()!, { target: { value: 'Mine' } });
    await act(async () => press(button('Save')));
    expect(edits.updateModelConnection).not.toHaveBeenCalled();
    expect(button('Working…')).toHaveFocus();

    await read.answer(connectionList([one, two]));
    expect(edits.updateModelConnection).toHaveBeenCalledWith(one.id, { name: 'Mine' }, undefined);
    expect(await screen.findByRole('article', { name: 'Mine' })).toBeInTheDocument();
  });

  it('is not sent where the connection had changed: it says so and shows the change', async () => {
    const read = await revisit();
    fireEvent.click(button('Edit', card('One')));
    fireEvent.change(screen.getByLabelText('Model IDs'), { target: { value: 'mine' } });
    await act(async () => fireEvent.click(button('Verify and save')));
    await read.answer(connectionList([added, two]));

    expect(edits.updateModelConnection).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('Nothing was saved; try again.');
    expect(toSave()).toHaveTextContent('theirs');
    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...added, updated_at: 'third' });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(edits.updateModelConnection).toHaveBeenCalledWith(
      one.id,
      {
        models: ['m1', 'm2', 'theirs', 'mine'],
      },
      expect.any(Function),
    );
  });

  it('says that a key typed for the Base URL before has to be typed again, and stays open', async () => {
    const moved = { ...one, base_url: 'https://moved.example/v1', updated_at: 'second' };
    const read = await revisit();
    fireEvent.click(button('Edit', card('One')));
    const key = screen.getByLabelText('API key');
    fireEvent.change(key, { target: { value: 'typed-key' } });
    expect(key).not.toHaveAccessibleDescription(/Type the key for this Base URL/);
    await read.answer(connectionList([moved, two]));
    expect(screen.getByLabelText('Base URL')).toHaveValue(moved.base_url);
    expect(key).toHaveValue('');
    expect(key).toHaveAccessibleDescription(/your key was cleared. Type the key for this Base URL/);

    // Not saved as if the key had been stored, whatever else was changed.
    fireEvent.change(field()!, { target: { value: 'Mine' } });
    await act(async () => fireEvent.click(button('Save')));
    expect(edits.updateModelConnection).not.toHaveBeenCalled();
    expect(field()).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Check the highlighted fields');
    expect(key).toBeInvalid();

    fireEvent.change(key, { target: { value: 'new-key' } });
    expect(key).not.toHaveAccessibleDescription(/Type the key for this Base URL/);
    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...moved, name: 'Mine' });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(edits.updateModelConnection).toHaveBeenCalledWith(
      one.id,
      {
        name: 'Mine',
        api_key: 'new-key',
      },
      expect.any(Function),
    );
    expect(field()).not.toBeInTheDocument();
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
  const confirmed = async (item: 'Delete' | 'Disable') => {
    const read = await revisit();
    vi.mocked(edits.updateModelConnection).mockResolvedValue({
      ...one,
      enabled: false,
      updated_at: 'disabled',
    });
    const confirm = confirmOn('One', item);
    await act(async () => fireEvent.click(confirm));
    return { read, confirm };
  };
  const expectSentOnce = (item: 'Delete' | 'Disable') => {
    if (item === 'Delete') {
      expect(vi.mocked(edits.deleteModelConnection).mock.calls).toEqual([[one.id]]);
      expect(card('One')).not.toBeInTheDocument();
      expect(button('Edit', card('Two'))).toHaveFocus();
    } else {
      expect(vi.mocked(edits.updateModelConnection).mock.calls).toEqual([
        [one.id, { enabled: false }],
      ]);
      expect(card('One')).toHaveTextContent('Disabled');
      expect(button('More actions for One')).toHaveFocus();
    }
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  };
  const expectUnsent = () => {
    expect(edits.updateModelConnection).not.toHaveBeenCalled();
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
  };

  it.each(['Disable', 'Delete'] as const)(
    '%s waits for the read, and is sent once',
    async (item) => {
      const { read, confirm } = await confirmed(item);
      expectWaiting(confirm);
      expectUnsent();
      await read.answer(connectionList([one, two]));
      expectSentOnce(item);
    },
  );

  it.each(['Disable', 'Delete'] as const)(
    '%s is not sent to a version not seen: the card shows it, says so, and asks again',
    async (item) => {
      const { read, confirm } = await confirmed(item);
      await read.answer(connectionList([added, two]));
      expectUnsent();
      expect(card('One')).toHaveTextContent('theirs');
      expect(within(card('One')!).getByRole('alert')).toHaveTextContent('nothing was done');
      expect(button('Confirm', card('One'))).toBe(confirm);
      expect(confirm).toHaveFocus();

      await act(async () => fireEvent.click(confirm));
      expectSentOnce(item);
    },
  );

  it('Disable has nothing to confirm once another device has disabled it', async () => {
    const { read } = await confirmed('Disable');
    await read.answer(connectionList([{ ...added, enabled: false }, two]));
    expectUnsent();
    expect(within(card('One')!).getByRole('alert')).toHaveTextContent('nothing was done');
    expect(within(card('One')!).queryByRole('button', { name: 'Confirm' })).toBeNull();
    expect(button('More actions for One')).toHaveFocus();
  });

  it('is not sent for a connection that is gone', async () => {
    const read = await revisit();
    const confirm = confirmOn('One', 'Delete');
    await act(async () => fireEvent.click(confirm));
    await read.answer(connectionList([two]));
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('One has been deleted.');
    expect(button('Edit', card('Two'))).toHaveFocus();
  });

  it('is not sent when the list cannot be read; the next press reads it again', async () => {
    const read = await revisit();
    const confirm = confirmOn('One', 'Delete');
    await act(async () => fireEvent.click(confirm));
    await read.refuse(new Error('offline'));
    expect(within(card('One')!).getByRole('alert')).toHaveTextContent('The request failed.');
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();

    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([one, two]));
    await act(async () => fireEvent.click(confirm));
    expect(api.listModelConnections).toHaveBeenCalledTimes(2);
    expect(edits.deleteModelConnection).toHaveBeenCalledWith(one.id);
  });

  it('does not make a second account where another device has set one up', async () => {
    const offer = {
      sign_in: {
        name: 'Example Inference',
        base_url: 'https://inference.example/v1',
        creates_account: true,
      },
    };
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([], offer));
    const page = render(<ModelConnectionsSettings />);
    await screen.findByRole('button', { name: 'Set up models' });
    page.unmount();
    const read = again();
    await act(async () => fireEvent.click(button('Set up models')));
    await read.answer(connectionList([one]));
    expect(createModelAccount).not.toHaveBeenCalled();
    expect(card('One')).toBeInTheDocument();
  });
});

describe('a card’s one-press actions on the last list', () => {
  const off = { ...one, enabled: false };
  const pressed = (control: HTMLElement) => {
    press(control);
    return control;
  };
  const chosen = (item: string) => {
    const more = pressed(button('More actions for One'));
    fireEvent.click(screen.getByRole('menuitem', { name: item }));
    return more;
  };

  it.each([
    ['Enable', off, () => chosen('Enable'), edits.updateModelConnection],
    ['Refresh', one, () => chosen('Refresh reasoning levels'), edits.refreshModelConnectionEfforts],
    ['Re-check', limited, () => pressed(button('Re-check m1')), edits.recheckConnectionModel],
    ['Add', one, () => pressed(button('Add kept')), api.addConnectionModel],
  ])('%s is sent once, and only to the version it was pressed on', async (_, shown, act, sent) => {
    vi.mocked(api.listKeptModels).mockResolvedValue([
      { connection_id: one.id, connection_name: 'One', models: ['kept'], room: 14 },
    ]);
    vi.mocked(sent as () => Promise<unknown>).mockResolvedValue({ ...shown, updated_at: 'third' });
    let read = await revisit([shown, two]);
    act();
    await read.answer(connectionList([{ ...shown, name: 'Renamed', updated_at: 'second' }, two]));
    expect(sent).not.toHaveBeenCalled();
    expect(within(card('Renamed')!).getByRole('alert')).toHaveTextContent(
      /nothing was done|Nothing was changed/,
    );
    cleanup();

    read = await revisit([shown, two]);
    expectWaiting(act(), sent, 0);
    await read.answer(connectionList([shown, two]));
    expect(sent).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('an Add on the last list', () => {
  const pressAdd = async () => {
    vi.mocked(api.listKeptModels).mockResolvedValue([
      { connection_id: one.id, connection_name: 'One', models: ['kept'], room: 14 },
    ]);
    const read = await revisit();
    press(button('Add kept'));
    return read;
  };

  it.each([
    ['the connection is disabled', connectionList([{ ...added, enabled: false }, two])],
    [
      'another device added the model',
      connectionList([connection('One', ['kept'], 'second'), two]),
    ],
    ['connections are turned off', connectionList([added, two], { enabled: false })],
  ])('is said to be refused on the card when its offer goes: %s', async (_, now) => {
    const read = await pressAdd();
    await read.answer(now);
    expect(api.addConnectionModel).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Add kept' })).not.toBeInTheDocument();
    expect(within(card('One')!).getByRole('alert')).toHaveTextContent('nothing was done');
  });

  it('is compared with first: a Disable confirmed after it is not sent to its answer', async () => {
    const read = await pressAdd();
    const confirm = confirmOn('One', 'Disable');
    await act(async () => fireEvent.click(confirm));
    vi.mocked(api.addConnectionModel).mockResolvedValue(
      connection('One', ['m1', 'm2', 'kept'], 'added'),
    );
    await read.answer(connectionList([one, two]));
    expect(api.addConnectionModel).toHaveBeenCalledTimes(1);
    expect(edits.updateModelConnection).not.toHaveBeenCalled();
    expect(card('One')).toHaveTextContent('kept');
    expect(within(card('One')!).getByRole('alert')).toHaveTextContent('nothing was done');

    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...one, enabled: false });
    await act(async () => fireEvent.click(confirm));
    expect(edits.updateModelConnection).toHaveBeenCalledWith(one.id, { enabled: false });
  });
});

describe('a newer version read while an action is out', () => {
  it('leaves the action’s card busy, sends nothing twice, and has its failure said there', async () => {
    const read = await revisit();
    await read.answer(connectionList([one, two]));
    const deleting = held<void>();
    vi.mocked(edits.deleteModelConnection).mockReturnValue(deleting.promise);
    const confirm = confirmOn('One', 'Delete');
    fireEvent.click(confirm);
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([added, two]));
    await act(async () => announceModelConnectionsChanged());
    expect(card('One')).toHaveTextContent('theirs');
    expect(button('Confirm', card('One'))).toBe(confirm);
    expectWaiting(confirm, edits.deleteModelConnection);

    await deleting.refuse(new APIError('SERVER_ERROR', 'HTTP 502', 502));
    expect(within(card('One')!).getByRole('alert')).toHaveTextContent('The request failed.');
    expect(confirm).toHaveAttribute('aria-disabled', 'false');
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

  it('stays on the same control of a card with a newer version', async () => {
    const read = await revisit();
    const edit = button('Edit', card('One'));
    act(() => edit.focus());
    await read.answer(connectionList([added, two]));
    expect(card('One')).toHaveTextContent('theirs');
    expect(edit).toHaveFocus();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('goes to More when only the control is gone', async () => {
    const read = await revisit([limited, two]);
    act(() => button('Re-check m1', card('One')).focus());
    await read.answer(connectionList([one, two]));
    expect(screen.queryByRole('button', { name: 'Re-check m1' })).not.toBeInTheDocument();
    expect(button('More actions for One')).toHaveFocus();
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
    vi.mocked(edits.updateModelConnection).mockRejectedValueOnce(cause);
    await rename('One', 'Perhaps');
    expect(screen.getByRole('alert')).toBeInTheDocument();
    fireEvent.click(button('Cancel'));
    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...two, name: 'Saved' });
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
    vi.mocked(edits.updateModelConnection).mockRejectedValueOnce(
      new APIError('model_connection_name_taken', 'taken', 409),
    );
    await rename('One', 'Two');
    fireEvent.click(button('Cancel'));
    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...two, name: 'Saved' });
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
    vi.mocked(edits.updateModelConnection).mockRejectedValueOnce(
      new APIError(api.CONNECTION_CHANGED, 'changed', 409),
    );
    fireEvent.click(button('Edit', card('One')));
    fireEvent.change(screen.getByLabelText('Model IDs'), { target: { value: 'mine' } });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(screen.getByRole('alert')).toHaveTextContent('Nothing was saved; try again.');

    vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...added, updated_at: 'third' });
    await act(async () => fireEvent.click(button('Verify and save')));
    expect(edits.updateModelConnection).toHaveBeenLastCalledWith(
      one.id,
      {
        models: ['m1', 'm2', 'theirs', 'mine'],
      },
      expect.any(Function),
    );
  });
});
