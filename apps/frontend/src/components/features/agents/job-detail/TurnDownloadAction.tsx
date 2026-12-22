'use client';

import { useT } from '@/components/providers';
import { Spinner } from '@/components/ui/Spinner';
import { TURN_ACTION } from '../conversation/TurnActionRow';
import { DownloadIcon } from '../trajectory/taskLog';
import { DownloadError, useWorkspaceDownload } from '../workspace/TemporaryWorkspace';

/**
 * Download workspace in the row a turn ends with. Its word stays while it is prepared, so nothing
 * beside it moves, and what went wrong takes a line under the row.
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
        {downloading ? <Spinner className="m-px" /> : <DownloadIcon />}
        {t('temporaryWorkspace.downloadShort')}
      </button>
      <DownloadError error={error} className="order-last basis-full px-1.5" />
    </>
  );
}
