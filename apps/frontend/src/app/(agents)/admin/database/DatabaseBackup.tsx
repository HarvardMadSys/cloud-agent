import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import {
  downloadDatabaseBackup,
  getDatabaseBackupStatus,
  type DatabaseBackupStatus,
} from '@/lib/api/adminDatabase';
import { saveFile } from '@/lib/saveFile';
import { getErrorMessage } from '@/lib/utils/errors';
import { FINE_PRINT, SECTION_HEADING } from '../console';
import { accessDenied } from '../shared';
import { trackedRequest, type DatabaseAccessProps } from './requests';

/**
 * Admin → Database: download a full backup once Settings allow it. The page
 * reads the state once and draws it in three places: the button beside its
 * heading, what the download did under that row, and what a backup is at the
 * foot of the page.
 */
export function useDatabaseBackup({ trackRequest, onDenied }: DatabaseAccessProps) {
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

  return { status, error, saved, downloading, start };
}

export type DatabaseBackupState = ReturnType<typeof useDatabaseBackup>;

/** The button, offered only when a backup can be made. */
export function DatabaseBackupButton({ backup }: { backup: DatabaseBackupState }) {
  if (!backup.status?.enabled || !backup.status.available) return null;
  return (
    <button
      type="button"
      onClick={() => void backup.start()}
      disabled={backup.downloading}
      className="ui-button ui-button-ghost min-h-11"
    >
      {backup.downloading ? 'Preparing backup…' : 'Download backup'}
    </button>
  );
}

/** What the download did: the file it saved, or why it could not. */
export function DatabaseBackupResult({ backup }: { backup: DatabaseBackupState }) {
  return (
    <>
      {backup.saved && (
        <p role="status" className="text-sm text-foreground">
          Saved {backup.saved}.
        </p>
      )}
      {backup.error && (
        <p role="alert" className="text-sm text-status-error">
          {backup.error}
        </p>
      )}
    </>
  );
}

/** What a backup holds, and why it is not offered when it is not. */
export function DatabaseBackupNotes({ backup }: { backup: DatabaseBackupState }) {
  const { status, error } = backup;
  return (
    <section className="flex max-w-3xl flex-col gap-2 border-t border-border pt-5">
      <h2 className={SECTION_HEADING}>Database backup</h2>
      <p className={FINE_PRINT}>
        Download a full backup of the Agent database to this computer, in pg_dump&apos;s custom
        format. It holds every account, conversation and setting: keep it as safe as the database
        itself. Saved secrets stay encrypted under the settings root key, which it does not include.
      </p>
      {!status && !error && (
        <p role="status" className="text-sm text-secondary">
          Checking backup download…
        </p>
      )}
      {status && !status.enabled && (
        <p role="status" className="text-sm text-secondary">
          Backup download is turned off. Turn on <strong>Allow database backup download</strong>{' '}
          under Database tools in{' '}
          <Link href="/admin/settings" className="text-accent underline">
            Settings
          </Link>
          .
        </p>
      )}
      {status?.enabled && !status.available && (
        <p role="status" className="text-sm text-status-warning">
          This control plane has no pg_dump, so it cannot make a backup. Deploy an image that
          includes it.
        </p>
      )}
      {status?.enabled && status.available && (
        <p className={FINE_PRINT}>
          Restore it with pg_restore 17 or newer. Each download is recorded in the audit log.
        </p>
      )}
    </section>
  );
}

/** The three pieces together, for a place that has no heading row to put the button in. */
export function DatabaseBackup(props: DatabaseAccessProps) {
  const backup = useDatabaseBackup(props);
  return (
    <div className="flex flex-col gap-3">
      <DatabaseBackupButton backup={backup} />
      <DatabaseBackupResult backup={backup} />
      <DatabaseBackupNotes backup={backup} />
    </div>
  );
}
