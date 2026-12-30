// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import * as edits from '@/lib/api/modelConnectionEdits';
import * as api from '@/lib/api/modelConnections';
import { createModelAccount } from '@/lib/api/modelSetup';
import { APIError } from '@/lib/utils/errors';
import { held } from '@/test/heldRequest';
import { connectionList, modelConnection } from '@/test/modelConnections';
import { announceModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';
import { leaveFor } from '../agents/githubAccess';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
// Loaded on first use: here before the first test, so that no wait includes it.
import '@/components/features/agents/models/ModelSetupProgress';
import '@/components/features/agents/models/runModelSetup';

// What is pressed on the last list waits for this visit to read it. The owner may leave the page
// before that: the press is then still sent, or a toast says why it was not.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  startModelSignIn: vi.fn(),
}));
vi.mock('@/lib/api/modelSetup', () => ({ createModelAccount: vi.fn(), SETUP_RUNNING: 'running' }));
vi.mock('@/lib/api/modelConnectionEdits', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnectionEdits')>()),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
}));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'owner-1',
}));
vi.mock('../agents/githubAccess', () => ({ leaveFor: vi.fn() }));

const one = modelConnection({ id: 'mconn_one', name: 'One', updated_at: 'first' });
const two = modelConnection({ id: 'mconn_two', name: 'Two', models: ['n1'] });
const newer = { ...one, models: ['m1', 'theirs'], updated_at: 'second' };

const button = (name: string) => screen.getByRole('button', { name });
let failed: ReturnType<typeof vi.spyOn>;
const toasts = () => failed.mock.calls.map(([text]: unknown[]) => text);

/** Reads `list` on a first visit, and opens a second one whose read is held. */
async function revisit(list = connectionList([one, two])) {
  vi.mocked(api.listModelConnections).mockResolvedValue(list);
  const page = render(<ModelConnectionsSettings />);
  await act(async () => undefined);
  page.unmount();
  return visit();
}

function visit() {
  const read = held<api.ModelConnectionList>();
  vi.mocked(api.listModelConnections).mockReset().mockReturnValue(read.promise);
  return { read, page: render(<ModelConnectionsSettings />) };
}

function confirmDelete() {
  fireEvent.click(button('More actions for One'));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
  fireEvent.click(button('Confirm'));
}

function rename() {
  fireEvent.click(within(screen.getByRole('article', { name: 'One' })).getByText('Edit'));
  fireEvent.change(screen.getByLabelText('Connection name'), { target: { value: 'Mine' } });
  fireEvent.click(button('Save'));
}

beforeEach(() => {
  vi.resetAllMocks();
  clearAccountResources();
  failed = vi.spyOn(toast, 'error').mockImplementation(() => '');
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
  vi.mocked(edits.updateModelConnection).mockResolvedValue({ ...one, updated_at: 'saved' });
});
afterEach(cleanup);

describe('a change that waits when its page is left', () => {
  it.each([
    ['a confirmed Delete', confirmDelete, edits.deleteModelConnection, [one.id]],
    ['a Save', rename, edits.updateModelConnection, [one.id, { name: 'Mine' }, undefined]],
  ])('is sent once the list is read: %s', async (_, change, sent, request) => {
    const { read, page } = await revisit();
    change();
    page.unmount();
    expect(sent).not.toHaveBeenCalled();
    await read.answer(connectionList([one, two]));
    expect(vi.mocked(sent).mock.calls).toEqual([request]);
    expect(toasts()).toEqual([]);
  });

  it('is made to the list as it is now, where it changed while it was read', async () => {
    const { read, page } = await revisit();
    confirmDelete();
    page.unmount();
    announceModelConnectionsChanged();
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([newer, two]));
    await read.answer(connectionList([one, two]));
    expect(api.listModelConnections).toHaveBeenCalledTimes(2);
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
    expect(toasts()).toEqual([
      'One: The connection has changed since, so nothing was done. Check it, then try again.',
    ]);
  });

  it.each([
    [
      'Delete',
      confirmDelete,
      'One: The request failed. Check the connection details and try again.',
    ],
    ['Save', rename, 'One: The request failed. Check the connection details and try again.'],
  ])('is reported when the list cannot be read: %s', async (_, change, said) => {
    const { read, page } = await revisit();
    change();
    page.unmount();
    await read.refuse(new APIError('NETWORK_ERROR', 'offline'));
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
    expect(edits.updateModelConnection).not.toHaveBeenCalled();
    expect(toasts()).toEqual([said]);
  });

  it('is reported when the connection is gone, or the server refuses it', async () => {
    let { read, page } = await revisit();
    confirmDelete();
    page.unmount();
    await read.answer(connectionList([two]));
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
    expect(toasts()).toEqual(['One has been deleted.']);

    failed.mockClear();
    vi.mocked(edits.updateModelConnection).mockRejectedValue(
      new APIError('model_connection_name_taken', 'taken', 409),
    );
    ({ read, page } = await revisit());
    rename();
    page.unmount();
    await read.answer(connectionList([one, two]));
    expect(toasts()).toEqual(['One: You already have a connection with this name.']);
  });

  it('is neither sent nor reported once the session has ended', async () => {
    for (const end of ['answer', 'refuse'] as const) {
      const { read, page } = await revisit();
      confirmDelete();
      clearAccountResources();
      page.unmount();
      if (end === 'answer') await read.answer(connectionList([one, two]));
      else await read.refuse(new APIError('UNAUTHORIZED', 'signed out', 401));
    }
    const { read, page } = await revisit();
    confirmDelete();
    page.unmount();
    await read.refuse(new APIError('account_switched', 'another account', 409));
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
    expect(toasts()).toEqual([]);
  });

  it('is not sent to the answer of the change before it, which the owner has not seen', async () => {
    const { read, page } = await revisit();
    rename();
    confirmDelete();
    page.unmount();
    await read.answer(connectionList([one, two]));
    expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
    expect(toasts()).toEqual([
      'One: The connection has changed since, so nothing was done. Check it, then try again.',
    ]);
  });

  it('is not sent twice when the owner comes back and presses again', async () => {
    const first = await revisit();
    confirmDelete();
    first.page.unmount();
    const second = visit();
    confirmDelete();
    const deleting = held<void>();
    vi.mocked(edits.deleteModelConnection).mockReturnValue(deleting.promise);
    await second.read.answer(connectionList([one, two]));
    expect(edits.deleteModelConnection).not.toHaveBeenCalled();
    await first.read.answer(connectionList([one, two]));
    expect(edits.deleteModelConnection).toHaveBeenCalledTimes(1);

    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([two]));
    await deleting.answer();
    expect(edits.deleteModelConnection).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('article', { name: 'One' })).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('One has been deleted.');
  });
});

describe('the provider’s offer, pressed before its page is left', () => {
  const offering = (creates_account: boolean) =>
    connectionList([], {
      sign_in: {
        name: 'Example Inference',
        base_url: 'https://inference.example/v1',
        creates_account,
      },
    });

  it('sets the models up, or says that it could not', async () => {
    vi.mocked(createModelAccount).mockRejectedValue(new APIError('SERVER_ERROR', 'down', 502));
    const { read, page } = await revisit(offering(true));
    fireEvent.click(button('Set up models'));
    page.unmount();
    expect(createModelAccount).not.toHaveBeenCalled();
    await read.answer(offering(true));
    await waitFor(() => expect(createModelAccount).toHaveBeenCalledTimes(1));
    expect(toasts()).toEqual(['Could not set up models. Try again.']);
  });

  it('does not take the owner from the page they went to', async () => {
    const { read, page } = await revisit(offering(false));
    fireEvent.click(button('Create or link an account at Example Inference'));
    page.unmount();
    await read.answer(offering(false));
    expect(api.startModelSignIn).not.toHaveBeenCalled();
    expect(leaveFor).not.toHaveBeenCalled();
  });
});
