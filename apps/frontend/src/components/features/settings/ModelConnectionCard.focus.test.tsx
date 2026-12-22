// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import * as api from '@/lib/api/modelConnections';
import { connectionList } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// A connection's actions keep focus while they work. Their answer draws the
// connection anew, and a confirmation that closes goes with its buttons:
// focus is then on More, whose menu holds Disable, Enable, Refresh reasoning
// levels and Delete. Once a connection is deleted, focus is on the next one's
// first action, else the one before's, else Add connection. A browser takes
// focus from a disabled button, and from one removed.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  refreshModelConnectionEfforts: vi.fn(),
}));

function connection(key: string, name: string, enabled = true): api.ModelConnection {
  return {
    id: `mconn_${key.repeat(32)}`,
    name,
    base_url: 'https://provider.example/v1',
    models: [`${key}-model`],
    enabled,
    has_api_key: true,
    runtimes: ['codex'],
    model_status: [],
    created_at: '2026-10-28T00:00:00Z',
    updated_at: '2026-10-28T00:00:00Z',
    relayed: true,
  };
}

/** A request held open until the test answers it. */
function held<T>() {
  let answer!: (value: T) => void;
  const promise = new Promise<T>((resolve) => {
    answer = resolve;
  });
  return { promise, answer: (value: T) => act(async () => answer(value)) };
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

/** Press as a keyboard user would: it has focus, and it is clicked. */
function press(control: HTMLElement) {
  control.focus();
  fireEvent.click(control);
}

/** While its request runs, the control pressed keeps focus and a second press sends nothing. */
function staysWhileItWorks(control: HTMLElement, request: unknown) {
  expect(control).toHaveAttribute('aria-disabled', 'true');
  expect(control).toBeEnabled();
  expect(control).toHaveFocus();
  fireEvent.click(control);
  expect(request).toHaveBeenCalledTimes(1);
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(api.deleteModelConnection).mockResolvedValue();
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
});
afterEach(cleanup);

const moreOf = (name: string) =>
  within(card(name)).getByRole('button', { name: `More actions for ${name}` });

/** Open a connection's More menu and choose one of its actions, as a keyboard user would. */
function choose(name: string, item: string) {
  press(moreOf(name));
  press(within(card(name)).getByRole('menuitem', { name: item }));
}

it('keeps focus on More while Enable works, then on More of the card drawn for the answer', async () => {
  const first = connection('a', 'First provider', false);
  const saving = held<api.ModelConnection>();
  vi.mocked(api.updateModelConnection).mockReturnValueOnce(saving.promise);
  show(first);
  await screen.findByRole('article', { name: first.name });
  const more = moreOf(first.name);
  choose(first.name, 'Enable');
  expect(api.updateModelConnection).toHaveBeenCalledWith(first.id, { enabled: true });
  // Choosing gives focus back to More, which waits while the change is saved.
  expect(more).toHaveAttribute('aria-disabled', 'true');
  expect(more).toBeEnabled();
  expect(more).toHaveFocus();
  fireEvent.click(more);
  expect(screen.queryByRole('menu')).toBeNull();
  expect(api.updateModelConnection).toHaveBeenCalledTimes(1);
  await saving.answer({ ...first, enabled: true, updated_at: 'enabled' });
  await waitFor(() => expect(moreOf(first.name)).toHaveFocus());
  expect(moreOf(first.name)).not.toBe(more);
  fireEvent.click(moreOf(first.name));
  expect(screen.getByRole('menuitem', { name: 'Disable' })).toBeVisible();
});

it('keeps focus through Disable: back on More after Cancel, on Confirm while it works, then on More', async () => {
  const first = connection('a', 'First provider');
  const saving = held<api.ModelConnection>();
  vi.mocked(api.updateModelConnection).mockReturnValueOnce(saving.promise);
  show(first);
  await screen.findByRole('article', { name: first.name });
  const more = moreOf(first.name);
  choose(first.name, 'Disable');
  expect(more).toHaveFocus();
  press(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(more).toHaveFocus());

  choose(first.name, 'Disable');
  const confirm = screen.getByRole('button', { name: 'Confirm' });
  press(confirm);
  staysWhileItWorks(confirm, api.updateModelConnection);
  await saving.answer({ ...first, enabled: false, updated_at: 'disabled' });
  await waitFor(() => expect(moreOf(first.name)).toHaveFocus());
  fireEvent.click(moreOf(first.name));
  expect(screen.getByRole('menuitem', { name: 'Enable' })).toBeVisible();
});

it('keeps focus on More while the reasoning levels are refreshed, and on the card drawn for the answer', async () => {
  const first = connection('a', 'First provider');
  const refreshing = held<api.RefreshedConnection>();
  vi.mocked(api.refreshModelConnectionEfforts).mockReturnValueOnce(refreshing.promise);
  show(first);
  await screen.findByRole('article', { name: first.name });
  const more = moreOf(first.name);
  choose(first.name, 'Refresh reasoning levels');
  expect(screen.getByRole('status')).toHaveTextContent('Refreshing…');
  expect(more).toHaveAttribute('aria-disabled', 'true');
  expect(more).toBeEnabled();
  expect(more).toHaveFocus();
  expect(api.refreshModelConnectionEfforts).toHaveBeenCalledTimes(1);
  await refreshing.answer({ ...first, updated_at: 'refreshed' });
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
  // Choosing gives focus back to More, as closing a menu does.
  expect(more).toHaveFocus();
  press(within(card('Provider B')).getByRole('button', { name: 'Cancel' }));
  expect(more).toHaveFocus();

  const deleting = held<void>();
  vi.mocked(api.deleteModelConnection).mockReturnValueOnce(deleting.promise);
  chooseDelete('Provider B');
  const confirm = within(card('Provider B')).getByRole('button', { name: 'Confirm' });
  press(confirm);
  staysWhileItWorks(confirm, api.deleteModelConnection);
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
  staysWhileItWorks(busy, api.addConnectionModel);
  fireEvent.click(screen.getByRole('button', { name: 'Add kept-c' }));
  expect(api.addConnectionModel).toHaveBeenCalledTimes(1);
  await adding.answer({ ...first, models: ['a-model', 'kept-b'], updated_at: 'added' });
  await waitFor(() => expect(screen.queryByRole('button', { name: /kept-b/ })).toBeNull());
  expect(screen.getByRole('button', { name: 'Add kept-c' })).toHaveFocus();

  // The last one offered: the card's first action.
  press(screen.getByRole('button', { name: 'Add kept-c' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: /kept-c/ })).toBeNull());
  expect(within(card('First provider')).getByRole('button', { name: 'Edit' })).toHaveFocus();
});
