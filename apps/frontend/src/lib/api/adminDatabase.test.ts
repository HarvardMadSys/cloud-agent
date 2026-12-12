import { afterEach, expect, it, vi } from 'vitest';
import { downloadDatabaseBackup, getDatabaseBackupStatus } from './adminDatabase';
import * as client from './client';

afterEach(() => vi.restoreAllMocks());

it('reads the backup status uncached and posts for the download', async () => {
  const dump = { 'Content-Disposition': 'attachment; filename="cloud-agent-cloudagent-1.dump"' };
  const fetch = vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (_base, _path, init) => {
    if (init?.method === 'POST') return new Response('PGDMP', { headers: dump });
    return new Response(JSON.stringify({ enabled: true, available: true }), {
      headers: { 'Content-Type': 'application/json' },
    });
  });
  const controller = new AbortController();
  expect(await getDatabaseBackupStatus(controller.signal)).toEqual({
    enabled: true,
    available: true,
  });
  expect(fetch).toHaveBeenLastCalledWith(expect.any(String), '/admin/agent/database-backup', {
    signal: controller.signal,
    cache: 'no-store',
  });
  const backup = await downloadDatabaseBackup(controller.signal);
  expect(fetch).toHaveBeenLastCalledWith(expect.any(String), '/admin/agent/database-backup', {
    method: 'POST',
    signal: controller.signal,
    cache: 'no-store',
  });
  expect(backup.filename).toBe('cloud-agent-cloudagent-1.dump');
  expect(await backup.blob.text()).toBe('PGDMP');
});

it('rejects a refused backup with its status and message', async () => {
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    new Response(JSON.stringify({ detail: 'Database backup download is turned off.' }), {
      status: 409,
      headers: { 'Content-Type': 'application/json' },
    }),
  );
  await expect(downloadDatabaseBackup()).rejects.toMatchObject({
    statusCode: 409,
    message: 'Database backup download is turned off.',
  });
});
