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
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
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
  const link = await screen.findByRole('link', { name: 'Allow backup download' });
  expect(link).toHaveAttribute(
    'href',
    '/admin/settings#application-setting-database_backup_download',
  );
  expect(link).toHaveAttribute('title', expect.stringMatching(/^Backup download is turned off\./));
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
  press(await screen.findByRole('button', { name: 'Download backup' }));
  expectWaiting(screen.getByRole('button', { name: 'Preparing backup…' }), download);
  finish({ blob, filename: 'cloud-agent-cloudagent-20261204T000000Z.dump' });
  expect(
    await screen.findByText('Saved cloud-agent-cloudagent-20261204T000000Z.dump.'),
  ).toBeInTheDocument();
  expect(save).toHaveBeenCalledWith(blob, 'cloud-agent-cloudagent-20261204T000000Z.dump');
  expectReady(screen.getByRole('button', { name: 'Download backup' }));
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

it('reads again whether a backup can be made once that has failed', async () => {
  status.mockRejectedValueOnce(new APIError('unavailable', 'The database did not answer.', 503));
  status.mockResolvedValue({ enabled: true, available: true });
  show();
  expect(await screen.findByRole('alert')).toHaveTextContent('The database did not answer.');
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('button', { name: 'Download backup' })).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('clears the page when admin access is lost', async () => {
  status.mockRejectedValue(new APIError('forbidden', 'Admin access required', 403));
  show();
  await waitFor(() => expect(onDenied).toHaveBeenCalled());
});
