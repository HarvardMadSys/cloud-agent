// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { connectionList } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// A connection's Save, and the field Enter was pressed in, keep focus while the
// connection is saved and after the save is refused: a browser takes focus from
// a disabled control, so they are read-only or aria-disabled meanwhile.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  createModelConnection: vi.fn(),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  discoverModels: vi.fn(),
}));

const connection: api.ModelConnection = {
  id: `mconn_${'f'.repeat(32)}`,
  name: 'My provider',
  base_url: 'https://provider.example/v1',
  models: ['m1'],
  enabled: true,
  has_api_key: true,
  runtimes: ['codex'],
  model_status: [],
  created_at: '2026-10-28T00:00:00Z',
  updated_at: '2026-10-28T00:00:00Z',
};

/** A save held open until the test refuses it, as a name taken would be. */
function heldSave() {
  let refuse!: () => void;
  vi.mocked(api.updateModelConnection).mockImplementation(
    () =>
      new Promise((_resolve, reject) => {
        refuse = () => reject(new APIError('model_connection_name_taken', 'name taken', 409));
      }),
  );
  return () => refuse();
}

async function renameTo(name: string) {
  render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
  const field = screen.getByLabelText('Connection name');
  fireEvent.change(field, { target: { value: name } });
  return field;
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([connection]));
});
afterEach(cleanup);

it('keeps focus on Save while the connection is saved, ignores a second press, and keeps it after a refusal', async () => {
  const refuse = heldSave();
  await renameTo('Taken name');
  const save = screen.getByRole('button', { name: 'Save' });
  save.focus();
  fireEvent.click(save);
  expect(save).toHaveTextContent('Working…');
  expect(save).toHaveAttribute('aria-disabled', 'true');
  expect(save).toBeEnabled();
  expect(save).toHaveFocus();
  fireEvent.click(save);
  expect(api.updateModelConnection).toHaveBeenCalledTimes(1);
  await act(async () => refuse());
  expect(await screen.findByRole('alert')).toHaveTextContent(/already have a connection/);
  expect(save).toHaveTextContent('Save');
  expect(save).toHaveAttribute('aria-disabled', 'false');
  expect(save).toHaveFocus();
});

it('keeps focus in the field Enter was pressed in, which stays read-only until the answer', async () => {
  const refuse = heldSave();
  const field = await renameTo('Taken name');
  field.focus();
  // What Enter in a text field does: submit the form it belongs to.
  fireEvent.submit(field.closest('form')!);
  expect(api.updateModelConnection).toHaveBeenCalledTimes(1);
  expect(field).toBeEnabled();
  expect(field).toHaveAttribute('readonly');
  expect(field).toHaveFocus();
  // Nothing in the form can change while it is saved.
  expect(screen.getByLabelText('Base URL')).toHaveAttribute('readonly');
  expect(screen.getByLabelText('API key')).toHaveAttribute('readonly');
  expect(screen.getByLabelText('Model IDs')).toBeDisabled();
  fireEvent.submit(field.closest('form')!);
  expect(api.updateModelConnection).toHaveBeenCalledTimes(1);
  await act(async () => refuse());
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(field).not.toHaveAttribute('readonly');
  expect(field).toHaveFocus();
  expect(screen.getByLabelText('Base URL')).not.toHaveAttribute('readonly');
  expect(screen.getByLabelText('API key')).not.toHaveAttribute('readonly');
});
