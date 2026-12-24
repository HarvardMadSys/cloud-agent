// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import * as edits from '@/lib/api/modelConnectionEdits';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
import { press } from '@/test/heldRequest';
import { connectionList, modelConnection } from '@/test/modelConnections';

// A browser takes focus from a disabled control, so Save and the fields are read-only or
// aria-disabled while the connection is saved.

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

const connection = modelConnection({ id: `mconn_${'f'.repeat(32)}` });

function heldSave() {
  let refuse!: () => void;
  vi.mocked(edits.updateModelConnection).mockImplementation(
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
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([connection]));
});
afterEach(cleanup);

it('keeps focus on Save while the connection is saved, ignores a second press, and keeps it after a refusal', async () => {
  const refuse = heldSave();
  await renameTo('Taken name');
  const save = screen.getByRole('button', { name: 'Save' });
  press(save);
  expect(save).toHaveTextContent('Working…');
  expect(save).toHaveAttribute('aria-disabled', 'true');
  expect(save).toBeEnabled();
  expect(save).toHaveFocus();
  fireEvent.click(save);
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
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
  fireEvent.submit(field.closest('form')!);
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
  expect(field).toBeEnabled();
  expect(field).toHaveAttribute('readonly');
  expect(field).toHaveFocus();
  expect(screen.getByLabelText('Base URL')).toHaveAttribute('readonly');
  expect(screen.getByLabelText('API key')).toHaveAttribute('readonly');
  expect(screen.getByLabelText('Model IDs')).toBeDisabled();
  fireEvent.submit(field.closest('form')!);
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
  await act(async () => refuse());
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(field).not.toHaveAttribute('readonly');
  expect(field).toHaveFocus();
  expect(screen.getByLabelText('Base URL')).not.toHaveAttribute('readonly');
  expect(screen.getByLabelText('API key')).not.toHaveAttribute('readonly');
});
