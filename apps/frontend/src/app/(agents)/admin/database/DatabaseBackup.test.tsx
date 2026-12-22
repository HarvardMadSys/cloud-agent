// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';

vi.mock('@/lib/api/adminDatabase', () => ({
  getDatabaseBackupStatus: vi.fn(),
  downloadDatabaseBackup: vi.fn(),
}));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

import { downloadDatabaseBackup, getDatabaseBackupStatus } from '@/lib/api/adminDatabase';
import { saveFile } from '@/lib/saveFile';
import {
  DatabaseBackupButton,
  DatabaseBackupNotes,
  DatabaseBackupResult,
  useDatabaseBackup,
} from './DatabaseBackup';

const status = vi.mocked(getDatabaseBackupStatus);
const download = vi.mocked(downloadDatabaseBackup);
const save = vi.mocked(saveFile);
const onDenied = vi.fn();

function Backup() {
  const backup = useDatabaseBackup(onDenied);
  return (
    <>
      <DatabaseBackupButton backup={backup} />
      <DatabaseBackupResult backup={backup} />
      <DatabaseBackupNotes backup={backup} />
    </>
  );
}

function show() {
  render(<Backup />);
}

beforeEach(() => {
  status.mockReset();
  download.mockReset();
  save.mockReset();
  onDenied.mockReset();
});
afterEach(cleanup);

it('points to the setting while backup download is turned off', async () => {
  status.mockResolvedValue({ enabled: false, available: true });
  show();
  expect(await screen.findByText(/Backup download is turned off/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/admin/settings');
  expect(screen.queryByRole('button', { name: 'Download backup' })).not.toBeInTheDocument();
});

it('says so when the control plane has no pg_dump', async () => {
  status.mockResolvedValue({ enabled: true, available: false });
  show();
  expect(await screen.findByText(/has no pg_dump/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Download backup' })).not.toBeInTheDocument();
});

it('saves the backup under the name the server gave it', async () => {
  status.mockResolvedValue({ enabled: true, available: true });
  const blob = new Blob(['PGDMP']);
  let finish: (value: { blob: Blob; filename: string }) => void = () => undefined;
  download.mockReturnValue(new Promise((resolve) => (finish = resolve)));
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Download backup' }));
  const busy = screen.getByRole('button', { name: 'Preparing backup…' });
  expect(busy).toBeDisabled();
  fireEvent.click(busy);
  expect(download).toHaveBeenCalledTimes(1);
  finish({ blob, filename: 'cloud-agent-cloudagent-20261204T000000Z.dump' });
  expect(
    await screen.findByText('Saved cloud-agent-cloudagent-20261204T000000Z.dump.'),
  ).toBeInTheDocument();
  expect(save).toHaveBeenCalledWith(blob, 'cloud-agent-cloudagent-20261204T000000Z.dump');
  expect(screen.getByRole('button', { name: 'Download backup' })).toBeEnabled();
});

it('reports a refused or failed backup on the page and saves nothing', async () => {
  status.mockResolvedValue({ enabled: true, available: true });
  download.mockRejectedValue(
    new APIError(
      'conflict',
      'A database backup is already being prepared. Try again when it finishes.',
      409,
    ),
  );
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Download backup' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('already being prepared');
  expect(save).not.toHaveBeenCalled();
  expect(onDenied).not.toHaveBeenCalled();
});

it('clears the page when admin access is lost', async () => {
  status.mockRejectedValue(new APIError('forbidden', 'Admin access required', 403));
  show();
  await waitFor(() => expect(onDenied).toHaveBeenCalled());
});
