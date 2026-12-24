// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import * as edits from '@/lib/api/modelConnectionEdits';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
import { held } from '@/test/heldRequest';
import { connectionList, modelConnection, readyModel } from '@/test/modelConnections';

// Verification runs inside the save request, so every race here is a save answered late.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
}));
vi.mock('@/lib/api/modelConnectionEdits', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnectionEdits')>()),
  createModelConnection: vi.fn(),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  discoverModels: vi.fn(),
}));

const ready = (model: string): api.ModelStatus => readyModel(model);
const connection = modelConnection({
  id: `mconn_${'e'.repeat(32)}`,
  base_url: 'https://old.example/v1',
  model_status: [ready('m1')],
});

function mount() {
  return render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
}

/** A changed Base URL is saved with a key: the saved one never goes to another URL. */
function editBaseUrl(value: string) {
  fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
  fireEvent.change(screen.getByLabelText('Base URL'), { target: { value } });
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'fixture-key' } });
  fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([connection]));
});
afterEach(cleanup);

it('cannot cancel a pending create that can still commit on the server', async () => {
  const save = held<api.ModelConnection>();
  vi.mocked(edits.createModelConnection).mockReturnValue(save.promise);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
  fireEvent.change(screen.getByLabelText('Connection name'), { target: { value: 'Late' } });
  fireEvent.change(screen.getByLabelText('Base URL'), {
    target: { value: 'https://late.example/v1' },
  });
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'fixture-key' } });
  fireEvent.change(screen.getByLabelText('Model IDs'), { target: { value: 'm1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
  const cancel = screen.getByRole('button', { name: 'Cancel' });
  expect(cancel).toBeDisabled();
  fireEvent.click(cancel);
  expect(screen.getByLabelText('API key')).toHaveValue('fixture-key');
  expect(screen.queryByRole('article', { name: 'Late' })).not.toBeInTheDocument();
  await save.answer({ ...connection, id: `mconn_${'f'.repeat(32)}`, name: 'Late' });
  expect(screen.getByRole('article', { name: 'Late' })).toBeVisible();
  expect(screen.queryByLabelText('API key')).not.toBeInTheDocument();
});

it('can cancel after a refused save, leaving the saved configuration unchanged', async () => {
  const save = held<api.ModelConnection>();
  vi.mocked(edits.updateModelConnection).mockReturnValue(save.promise);
  mount();
  await screen.findByRole('article', { name: 'My provider' });
  editBaseUrl('https://new.example/v1');
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
  await save.refuse(new APIError(api.VERIFICATION_FAILED, 'no', 422, { models: [] }));
  expect(screen.getByRole('alert')).toBeVisible();
  expect(screen.getByLabelText('Base URL')).toHaveValue('https://new.example/v1');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Base URL')).not.toBeInTheDocument();
  expect(screen.getByText('https://old.example/v1', { exact: true })).toBeVisible();
});

it('an edit answered after the connection was deleted cannot resurrect it', async () => {
  const save = held<api.ModelConnection>();
  vi.mocked(edits.updateModelConnection).mockReturnValue(save.promise);
  vi.mocked(edits.deleteModelConnection).mockResolvedValue();
  mount();
  await screen.findByRole('article', { name: 'My provider' });
  editBaseUrl('https://new.example/v1');
  fireEvent.click(screen.getByRole('button', { name: /^More actions for / }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  await waitFor(() =>
    expect(screen.queryByRole('article', { name: 'My provider' })).not.toBeInTheDocument(),
  );
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([]));
  await save.answer({ ...connection, base_url: 'https://new.example/v1', updated_at: 'later' });
  await waitFor(() => expect(api.listModelConnections).toHaveBeenCalledTimes(2));
  expect(screen.queryByRole('article', { name: 'My provider' })).not.toBeInTheDocument();
});

it('leaving the page while verifying applies nothing and sends nothing more', async () => {
  const save = held<api.ModelConnection>();
  vi.mocked(edits.updateModelConnection).mockReturnValue(save.promise);
  const page = mount();
  await screen.findByRole('article', { name: 'My provider' });
  editBaseUrl('https://new.example/v1');
  page.unmount();
  await save.answer({ ...connection, base_url: 'https://new.example/v1', updated_at: 'later' });
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
  expect(edits.createModelConnection).not.toHaveBeenCalled();
});

it('a refused edit keeps the old card, and any change clears the stale per-model results', async () => {
  vi.mocked(edits.updateModelConnection).mockRejectedValue(
    new APIError(api.VERIFICATION_FAILED, 'no', 422, {
      models: [
        {
          ...ready('m1'),
          status: 'failed',
          category: 'auth',
          runtimes: [],
          message: 'Key refused.',
        },
      ],
    }),
  );
  mount();
  await screen.findByRole('article', { name: 'My provider' });
  editBaseUrl('https://new.example/v1');
  expect(
    await screen.findByText('Not usable: The provider refused the API key (401/403).'),
  ).toBeVisible();
  expect(screen.getByText('https://old.example/v1', { exact: true })).toBeVisible();
  fireEvent.change(screen.getByLabelText('Base URL'), {
    target: { value: 'https://fixed.example/v1' },
  });
  expect(
    screen.queryByText('Not usable: The provider refused the API key (401/403).'),
  ).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Base URL')).toHaveValue('https://fixed.example/v1');
});

it('a verifying save cannot be submitted twice', async () => {
  const save = held<api.ModelConnection>();
  vi.mocked(edits.updateModelConnection).mockReturnValue(save.promise);
  mount();
  await screen.findByRole('article', { name: 'My provider' });
  editBaseUrl('https://new.example/v1');
  const busy = screen.getByRole('button', { name: 'Verifying…' });
  expect(busy).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(busy);
  fireEvent.submit(busy.closest('form')!);
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
  await save.answer({ ...connection, base_url: 'https://new.example/v1', updated_at: 'later' });
  expect(await screen.findByText('https://new.example/v1', { exact: true })).toBeVisible();
});

function chooseMore(item: string) {
  fireEvent.click(screen.getByRole('button', { name: /^More actions for / }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

function moreActions() {
  const more = screen.getByRole('button', { name: /^More actions for / });
  fireEvent.click(more);
  const items = screen.getAllByRole('menuitem').map((item) => item.textContent);
  fireEvent.click(more);
  return items;
}

it.each(['edit-first', 'disable-first', 'same-batch'])(
  'overlapping edit and disable re-read the committed state (%s)',
  async (order) => {
    const edit = held<api.ModelConnection>();
    const disable = held<api.ModelConnection>();
    const edited = { ...connection, base_url: 'https://new.example/v1', updated_at: 'edited' };
    const disabled = { ...edited, enabled: false, updated_at: 'disabled' };
    vi.mocked(edits.updateModelConnection).mockImplementation((_id, changes) =>
      changes.enabled === false ? disable.promise : edit.promise,
    );
    mount();
    await screen.findByRole('article', { name: 'My provider' });
    editBaseUrl(edited.base_url);
    chooseMore('Disable');
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([disabled]));
    if (order === 'same-batch') {
      await act(async () => {
        edit.resolve(edited);
        disable.resolve(disabled);
        await Promise.all([edit.promise, disable.promise]);
      });
    } else {
      const first = order === 'edit-first' ? edit : disable;
      const last = order === 'edit-first' ? disable : edit;
      await act(async () => {
        first.resolve(order === 'edit-first' ? edited : disabled);
        await first.promise;
      });
      await act(async () => {
        last.resolve(order === 'edit-first' ? disabled : edited);
        await last.promise;
      });
    }
    await waitFor(() => expect(api.listModelConnections).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('Disabled')).toBeVisible();
    expect(moreActions()).toEqual(['Refresh reasoning levels', 'Enable', 'Delete']);
    expect(screen.getByText(edited.base_url, { exact: true })).toBeVisible();
  },
);

it('a delayed list refresh cannot restore a connection deleted by a later action', async () => {
  const edit = held<api.ModelConnection>();
  const disable = held<api.ModelConnection>();
  const refresh = held<api.ModelConnectionList>();
  vi.mocked(edits.updateModelConnection).mockImplementation((_id, changes) =>
    changes.enabled === false ? disable.promise : edit.promise,
  );
  vi.mocked(edits.deleteModelConnection).mockResolvedValue();
  mount();
  await screen.findByRole('article', { name: 'My provider' });
  editBaseUrl('https://new.example/v1');
  chooseMore('Disable');
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  vi.mocked(api.listModelConnections)
    .mockReturnValueOnce(refresh.promise)
    .mockResolvedValue(connectionList([]));
  await act(async () => {
    edit.resolve(connection);
    disable.resolve({ ...connection, enabled: false });
    await Promise.all([edit.promise, disable.promise]);
  });
  await waitFor(() => expect(api.listModelConnections).toHaveBeenCalledTimes(2));
  fireEvent.click(screen.getByRole('button', { name: /^More actions for / }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  await waitFor(() =>
    expect(screen.queryByRole('article', { name: 'My provider' })).not.toBeInTheDocument(),
  );
  await refresh.answer(connectionList([connection]));
  await waitFor(() => expect(api.listModelConnections).toHaveBeenCalledTimes(3));
  expect(screen.queryByRole('article', { name: 'My provider' })).not.toBeInTheDocument();
});

it('saving an unchanged editor does not restore the snapshot from before a disable', async () => {
  vi.mocked(edits.updateModelConnection).mockResolvedValue({
    ...connection,
    enabled: false,
    updated_at: 'disabled',
  });
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
  chooseMore('Disable');
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  await screen.findByText('Disabled');
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByLabelText('API key')).not.toBeInTheDocument());
  expect(screen.getByText('Disabled')).toBeVisible();
  expect(moreActions()).toEqual(['Refresh reasoning levels', 'Enable', 'Delete']);
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
});

it('a delayed list refresh cannot discard a connection created after the read began', async () => {
  const edit = held<api.ModelConnection>();
  const disable = held<api.ModelConnection>();
  const refresh = held<api.ModelConnectionList>();
  const added = { ...connection, id: `mconn_${'f'.repeat(32)}`, name: 'New provider' };
  vi.mocked(edits.updateModelConnection).mockImplementation((_id, changes) =>
    changes.enabled === false ? disable.promise : edit.promise,
  );
  vi.mocked(edits.createModelConnection).mockResolvedValue(added);
  mount();
  await screen.findByRole('article', { name: 'My provider' });
  editBaseUrl('https://new.example/v1');
  chooseMore('Disable');
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  vi.mocked(api.listModelConnections)
    .mockReturnValueOnce(refresh.promise)
    .mockResolvedValue(connectionList([connection, added]));
  await act(async () => {
    edit.resolve(connection);
    disable.resolve({ ...connection, enabled: false });
    await Promise.all([edit.promise, disable.promise]);
  });
  await waitFor(() => expect(api.listModelConnections).toHaveBeenCalledTimes(2));
  fireEvent.click(screen.getByRole('button', { name: 'Add connection' }));
  fireEvent.change(screen.getByLabelText('Connection name'), { target: { value: added.name } });
  fireEvent.change(screen.getByLabelText('Base URL'), { target: { value: connection.base_url } });
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'fixture-key' } });
  fireEvent.change(screen.getByLabelText('Model IDs'), { target: { value: 'm1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
  await screen.findByRole('article', { name: added.name });
  await refresh.answer(connectionList([connection]));
  await waitFor(() => expect(api.listModelConnections).toHaveBeenCalledTimes(3));
  expect(screen.getByRole('article', { name: added.name })).toBeVisible();
});
