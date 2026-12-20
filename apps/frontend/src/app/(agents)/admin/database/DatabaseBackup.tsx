import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import {
  downloadDatabaseBackup,
  getDatabaseBackupStatus,
  type DatabaseBackupStatus,
} from '@/lib/api/adminDatabase';
import { saveFile } from '@/lib/saveFile';
import { getErrorMessage } from '@/lib/utils/errors';
import { accessDenied } from '../shared';
import { trackedRequest, type DatabaseAccessProps } from './requests';

/** Admin → Database: download a full backup once Settings allow it. */
export function DatabaseBackup({ trackRequest, onDenied }: DatabaseAccessProps) {
  const [status, setStatus] = useState<DatabaseBackupStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const download = useRef<ReturnType<typeof trackedRequest> | null>(null);

  useEffect(() => {
    const { controller, release } = trackedRequest(trackRequest);
    getDatabaseBackupStatus(controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setStatus(next);
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(cause)) onDenied();
        else setError(getErrorMessage(cause));
      });
    return () => {
      controller.abort();
      release();
    };
  }, [trackRequest, onDenied]);

  useEffect(
    () => () => {
      download.current?.controller.abort();
      download.current?.release();
    },
    [],
  );

  async function start() {
    if (download.current) return;
    const pending = trackedRequest(trackRequest);
    download.current = pending;
    setDownloading(true);
    setError(null);
    setSaved(null);
    try {
      const { blob, filename } = await downloadDatabaseBackup(pending.controller.signal);
      if (pending.controller.signal.aborted) return;
      saveFile(blob, filename);
      setSaved(filename);
    } catch (cause: unknown) {
      if (pending.controller.signal.aborted) return;
      if (accessDenied(cause)) onDenied();
      else setError(getErrorMessage(cause));
    } finally {
      pending.release();
      if (download.current === pending) download.current = null;
      if (!pending.controller.signal.aborted) setDownloading(false);
    }
  }

  return (
    <div className="ui-card mt-6 max-w-2xl rounded-2xl p-4 sm:p-6">
      <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-50">Database backup</h2>
      <p className="mt-3 text-sm leading-6 text-gray-600 dark:text-gray-400">
        Download a full backup of the Agent database to this computer, in pg_dump&apos;s custom
        format. It holds every account, conversation and setting: keep it as safe as the database
        itself. Saved secrets stay encrypted under the settings root key, which it does not include.
      </p>
      {!status && !error && (
        <p role="status" className="mt-5 text-sm text-gray-500 dark:text-gray-400">
          Checking backup download…
        </p>
      )}
      {status && !status.enabled && (
        <p role="status" className="mt-5 text-sm text-gray-600 dark:text-gray-400">
          Backup download is turned off. Turn on <strong>Allow database backup download</strong>{' '}
          under Database tools in{' '}
          <Link href="/admin/settings" className="text-accent underline">
            Settings
          </Link>
          .
        </p>
      )}
      {status?.enabled && !status.available && (
        <p role="status" className="mt-5 text-sm text-amber-700 dark:text-amber-400">
          This control plane has no pg_dump, so it cannot make a backup. Deploy an image that
          includes it.
        </p>
      )}
      {status?.enabled && status.available && (
        <>
          <button
            type="button"
            onClick={() => void start()}
            disabled={downloading}
            className="ui-button ui-button-primary mt-6 min-h-11 px-5"
          >
            {downloading ? 'Preparing backup…' : 'Download backup'}
          </button>
          <p className="mt-3 text-xs leading-5 text-gray-500 dark:text-gray-400">
            Restore it with pg_restore 17 or newer. Each download is recorded in the audit log.
          </p>
        </>
      )}
      {saved && (
        <p role="status" className="mt-4 text-sm text-gray-700 dark:text-gray-300">
          Saved {saved}.
        </p>
      )}
      {error && (
        <p role="alert" className="mt-5 text-sm text-red-700 dark:text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}
