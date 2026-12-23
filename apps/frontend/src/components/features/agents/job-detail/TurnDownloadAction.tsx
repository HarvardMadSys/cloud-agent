'use client';

import { useT } from '@/components/providers';
import { DownloadIcon } from '@/components/ui/icons';
import { Spinner } from '@/components/ui/Spinner';
import { TURN_ACTION } from '../conversation/TurnActionRow';
import { DownloadError, useWorkspaceDownload } from '../workspace/TemporaryWorkspace';

/**
 * Download workspace in the row a turn ends with. The spinner takes the icon's room while it is
 * prepared, or on a phone its word's, so nothing beside it moves. What went
 * wrong takes a line under the row.
 */
export function TurnDownloadAction({ jobId }: { jobId: string }) {
  const t = useT();
  const { downloading, error, download } = useWorkspaceDownload(jobId);
  const name = t(downloading ? 'temporaryWorkspace.downloading' : 'temporaryWorkspace.download');
  return (
    <>
      <button
        type="button"
        onClick={() => void download()}
        disabled={downloading}
        aria-busy={downloading || undefined}
        aria-label={name}
        title={name}
        className={`${TURN_ACTION} disabled:cursor-wait disabled:opacity-70`}
      >
        <span className="ui-quiet-mark">
          {downloading ? <Spinner /> : <DownloadIcon size={14} />}
        </span>
        <span>{t('temporaryWorkspace.downloadShort')}</span>
      </button>
      <DownloadError error={error} className="order-last basis-full px-1.5" />
    </>
  );
}
