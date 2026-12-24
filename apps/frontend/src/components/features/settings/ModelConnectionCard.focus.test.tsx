// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import * as edits from '@/lib/api/modelConnectionEdits';
import * as api from '@/lib/api/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { connectionList, modelConnection } from '@/test/modelConnections';

// A browser takes focus from a disabled button, and from one removed. Where the control pressed
// goes, focus is on More, on the next connection's first action, or on Add connection.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
}));
vi.mock('@/lib/api/modelConnectionEdits', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnectionEdits')>()),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  refreshModelConnectionEfforts: vi.fn(),
}));

function connection(key: string, name: string, enabled = true): api.ModelConnection {
  return modelConnection({
    id: `mconn_${key.repeat(32)}`,
    name,
    models: [`${key}-model`],
    enabled,
    relayed: true,
  });
}

function show(...connections: api.ModelConnection[]) {
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList(connections));
  render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
}

const card = (name: string) => screen.getByRole('article', { name });

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(edits.deleteModelConnection).mockResolvedValue();
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
});
afterEach(cleanup);

const moreOf = (name: string) =>
  within(card(name)).getByRole('button', { name: `More actions for ${name}` });

function choose(name: string, item: string) {
  press(moreOf(name));
  press(within(card(name)).getByRole('menuitem', { name: item }));
}

it('keeps focus on More while Enable works, and once it is answered', async () => {
  const first = connection('a', 'First provider', false);
  const saving = held<api.ModelConnection>();
  vi.mocked(edits.updateModelConnection).mockReturnValueOnce(saving.promise);
  show(first);
  await screen.findByRole('article', { name: first.name });
  const more = moreOf(first.name);
  choose(first.name, 'Enable');
  expect(edits.updateModelConnection).toHaveBeenCalledWith(first.id, { enabled: true });
  expect(more).toHaveAttribute('aria-disabled', 'true');
  expect(more).toBeEnabled();
  expect(more).toHaveFocus();
  fireEvent.click(more);
  expect(screen.queryByRole('menu')).toBeNull();
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
  await saving.answer({ ...first, enabled: true, updated_at: 'enabled' });
  await waitFor(() => expect(more).not.toHaveAttribute('aria-disabled', 'true'));
  expect(more).toHaveFocus();
  fireEvent.click(more);
  expect(screen.getByRole('menuitem', { name: 'Disable' })).toBeVisible();
});

it('keeps focus through Disable: back on More after Cancel, on Confirm while it works, then on More', async () => {
  const first = connection('a', 'First provider');
  const saving = held<api.ModelConnection>();
  vi.mocked(edits.updateModelConnection).mockReturnValueOnce(saving.promise);
  show(first);
  await screen.findByRole('article', { name: first.name });
  const more = moreOf(first.name);
  choose(first.name, 'Disable');
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
  press(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(more).toHaveFocus());

  choose(first.name, 'Disable');
  const confirm = screen.getByRole('button', { name: 'Confirm' });
  press(confirm);
  expectWaiting(confirm, edits.updateModelConnection);
  await saving.answer({ ...first, enabled: false, updated_at: 'disabled' });
  await waitFor(() => expect(moreOf(first.name)).toHaveFocus());
  fireEvent.click(moreOf(first.name));
  expect(screen.getByRole('menuitem', { name: 'Enable' })).toBeVisible();
});

it('keeps focus on More while the reasoning levels are refreshed, and on the card drawn for the answer', async () => {
  const first = connection('a', 'First provider');
  const refreshing = held<api.RefreshedConnection>();
  vi.mocked(edits.refreshModelConnectionEfforts).mockReturnValueOnce(refreshing.promise);
  show(first);
  await screen.findByRole('article', { name: first.name });
  const more = moreOf(first.name);
  choose(first.name, 'Refresh reasoning levels');
  expect(screen.getByRole('status')).toHaveTextContent('Refreshing…');
  expect(more).toHaveAttribute('aria-disabled', 'true');
  expect(more).toBeEnabled();
  expect(more).toHaveFocus();
  expect(edits.refreshModelConnectionEfforts).toHaveBeenCalledTimes(1);
  await refreshing.answer({ ...first, updated_at: 'refreshed', kept_previous_efforts: false });
  expect(await screen.findByRole('status')).toHaveTextContent(/same reasoning levels/);
  await waitFor(() => expect(moreOf(first.name)).toHaveFocus());
});

it('moves focus once a card is deleted: to the next card’s first action, else the one before’s, else Add connection', async () => {
  show(connection('a', 'Provider A'), connection('b', 'Provider B'), connection('c', 'Provider C'));
  await screen.findByRole('article', { name: 'Provider B' });
  const more = within(card('Provider B')).getByRole('button', {
    name: 'More actions for Provider B',
  });
  const chooseDelete = (name: string) => {
    press(within(card(name)).getByRole('button', { name: `More actions for ${name}` }));
    press(within(card(name)).getByRole('menuitem', { name: 'Delete' }));
  };
  chooseDelete('Provider B');
  expect(within(card('Provider B')).getByRole('button', { name: 'Cancel' })).toHaveFocus();
  press(within(card('Provider B')).getByRole('button', { name: 'Cancel' }));
  expect(more).toHaveFocus();

  const deleting = held<void>();
  vi.mocked(edits.deleteModelConnection).mockReturnValueOnce(deleting.promise);
  chooseDelete('Provider B');
  const confirm = within(card('Provider B')).getByRole('button', { name: 'Confirm' });
  press(confirm);
  expectWaiting(confirm, edits.deleteModelConnection);
  await deleting.answer();
  await waitFor(() => expect(screen.queryByRole('article', { name: 'Provider B' })).toBeNull());
  expect(within(card('Provider C')).getByRole('button', { name: 'Edit' })).toHaveFocus();

  const deleted = async (name: string) => {
    chooseDelete(name);
    press(within(card(name)).getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(screen.queryByRole('article', { name })).toBeNull());
  };
  await deleted('Provider C');
  expect(within(card('Provider A')).getByRole('button', { name: 'Edit' })).toHaveFocus();
  await deleted('Provider A');
  expect(screen.getByRole('button', { name: 'Add connection' })).toHaveFocus();
});

it('keeps focus on an offered model’s Add while it is checked, then moves it to the next one offered', async () => {
  const first = connection('a', 'First provider');
  vi.mocked(api.listKeptModels).mockResolvedValue([
    {
      connection_id: first.id,
      connection_name: first.name,
      models: ['kept-b', 'kept-c'],
      room: 15,
    },
  ]);
  const adding = held<api.ModelConnection>();
  vi.mocked(api.addConnectionModel).mockReturnValueOnce(adding.promise);
  vi.mocked(api.addConnectionModel).mockResolvedValueOnce({
    ...first,
    models: ['a-model', 'kept-b', 'kept-c'],
    updated_at: 'added both',
  });
  show(first);
  const add = await screen.findByRole('button', { name: 'Add kept-b' });
  press(add);
  const busy = screen.getByRole('button', { name: 'Adding kept-b…' });
  expectWaiting(busy, api.addConnectionModel);
  fireEvent.click(screen.getByRole('button', { name: 'Add kept-c' }));
  expect(api.addConnectionModel).toHaveBeenCalledTimes(1);
  await adding.answer({ ...first, models: ['a-model', 'kept-b'], updated_at: 'added' });
  await waitFor(() => expect(screen.queryByRole('button', { name: /kept-b/ })).toBeNull());
  expect(screen.getByRole('button', { name: 'Add kept-c' })).toHaveFocus();

  press(screen.getByRole('button', { name: 'Add kept-c' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: /kept-c/ })).toBeNull());
  expect(within(card('First provider')).getByRole('button', { name: 'Edit' })).toHaveFocus();
});
