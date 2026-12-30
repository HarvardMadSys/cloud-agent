import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { downloadDatabaseBackup } from '@/lib/api/adminDatabase';
import { saveFile } from '@/lib/saveFile';
import { getErrorMessage } from '@/lib/utils/errors';
import { Button, buttonClass } from '@/components/ui/Button';
import { DownloadIcon } from '@/components/ui/icons';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { Section } from '@/components/ui/Section';
import { useAdminView } from '../adminKept';
import { settingHref } from '../settings/subjects';
import { databaseBackup } from '../reads/database';
import { accessDenied } from '../shared';
import { useAdminRead } from '../useAdminRead';

export function useDatabaseBackup(onDenied: () => void) {
  const read = useAdminRead(useAdminView(databaseBackup), 0, onDenied);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const download = useRef<AbortController | null>(null);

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

  const status = read.data;
  return {
    status,
    answered: read.answered,
    /** Whether it has a button, or the link in its place. */
    offered: status !== null && (!status.enabled || status.available),
    error: error ?? read.error,
    /** Only where it was the status that could not be read. */
    retry: error === null ? read.retry : undefined,
    saved,
    downloading,
    start,
  };
}

export type DatabaseBackupState = ReturnType<typeof useDatabaseBackup>;

/** The download, or while it is turned off the way to its setting. */
export function DatabaseBackupButton({ backup }: { backup: DatabaseBackupState }) {
  if (!backup.status || !backup.offered) return null;
  if (!backup.status.enabled)
    return (
      <Link
        href={settingHref('database_backup_download')}
        title="Backup download is turned off. This opens its setting."
        className={buttonClass('secondary')}
      >
        Allow backup download
      </Link>
    );
  return (
    <Button busy={backup.downloading} onClick={() => void backup.start()}>
      <DownloadIcon size={14} />
      {backup.downloading ? 'Preparing backup…' : 'Download backup'}
    </Button>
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
        <RetryNotice
          message={backup.error}
          label="Try again"
          onRetry={backup.retry}
          className="text-sm"
        />
      )}
    </>
  );
}

/** Why no backup can be made, where that is no setting. */
export function DatabaseBackupNotes({ backup }: { backup: DatabaseBackupState }) {
  const { status } = backup;
  if (!status?.enabled || status.available) return null;
  return (
    <Section title="Database backup" className="max-w-3xl">
      <p role="status" className="text-sm text-status-warning">
        This control plane has no pg_dump, so it cannot make a backup. Deploy an image that includes
        it.
      </p>
    </Section>
  );
}
