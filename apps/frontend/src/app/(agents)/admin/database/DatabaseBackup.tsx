import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import {
  downloadDatabaseBackup,
  getDatabaseBackupStatus,
  type DatabaseBackupStatus,
} from '@/lib/api/adminDatabase';
import { saveFile } from '@/lib/saveFile';
import { getErrorMessage } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { FINE_PRINT } from '../console';
import { SECTION_HEADING } from '@/components/ui/Section';
import { accessDenied } from '../shared';

export function useDatabaseBackup(onDenied: () => void) {
  const [status, setStatus] = useState<DatabaseBackupStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const download = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getDatabaseBackupStatus(controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setStatus(next);
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(cause)) onDenied();
        else setError(getErrorMessage(cause));
      });
    return () => controller.abort();
  }, [onDenied]);

  useEffect(() => () => download.current?.abort(), []);

  async function start() {
    if (download.current) return;
    const controller = new AbortController();
    download.current = controller;
    setDownloading(true);
    setError(null);
    setSaved(null);
    try {
      const { blob, filename } = await downloadDatabaseBackup(controller.signal);
      if (controller.signal.aborted) return;
      saveFile(blob, filename);
      setSaved(filename);
    } catch (cause: unknown) {
      if (controller.signal.aborted) return;
      if (accessDenied(cause)) onDenied();
      else setError(getErrorMessage(cause));
    } finally {
      if (download.current === controller) download.current = null;
      if (!controller.signal.aborted) setDownloading(false);
    }
  }

  return { status, error, saved, downloading, start };
}

export type DatabaseBackupState = ReturnType<typeof useDatabaseBackup>;

export function DatabaseBackupButton({ backup }: { backup: DatabaseBackupState }) {
  if (!backup.status?.enabled || !backup.status.available) return null;
  return (
    <button
      type="button"
      onClick={() => void backup.start()}
      disabled={backup.downloading}
      className="ui-button ui-button-ghost"
    >
      {backup.downloading ? 'Preparing backup…' : 'Download backup'}
    </button>
  );
}

export function DatabaseBackupResult({ backup }: { backup: DatabaseBackupState }) {
  return (
    <>
      {backup.saved && (
        <p role="status" className="text-sm text-foreground">
          Saved {backup.saved}.
        </p>
      )}
      {backup.error && (
        <ErrorText role="alert" className="text-sm">
          {backup.error}
        </ErrorText>
      )}
    </>
  );
}

export function DatabaseBackupNotes({ backup }: { backup: DatabaseBackupState }) {
  const { status, error } = backup;
  return (
    <section className="flex max-w-3xl flex-col gap-2 border-t border-border pt-5">
      <h2 className={SECTION_HEADING}>Database backup</h2>
      <p className={FINE_PRINT}>
        Download a full backup of the Agent database to this computer, in pg_dump’s custom format.
        It holds every account, conversation and setting: keep it as safe as the database itself.
        Saved secrets stay encrypted under the settings root key, which it does not include.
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
