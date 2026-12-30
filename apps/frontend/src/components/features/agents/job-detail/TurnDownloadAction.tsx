'use client';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { DownloadIcon } from '@/components/ui/icons';
import { Spinner } from '@/components/ui/Spinner';
import { usePhone } from '@/lib/phoneScreen';
import { DownloadError, useWorkspaceDownload } from '../workspace/TemporaryWorkspace';

/**
 * Download workspace in the row a turn ends with, on a phone as an icon, so that the row keeps to
 * one line. The spinner takes the icon's room while it is prepared, or in a narrow window its
 * word's, so nothing beside it moves. What went wrong takes a line under the row.
 */
export function TurnDownloadAction({ jobId }: { jobId: string }) {
  const t = useT();
  const phone = usePhone();
  const { downloading, error, download } = useWorkspaceDownload(jobId);
  const name = t(downloading ? 'temporaryWorkspace.downloading' : 'temporaryWorkspace.download');
  const mark = downloading ? <Spinner /> : <DownloadIcon size={14} />;
  return (
    <>
      <Button
        look="quiet"
        onClick={() => void download()}
        busy={downloading}
        aria-label={name}
        title={name}
        className={phone ? 'ui-button-quiet-icon' : undefined}
      >
        {phone ? (
          <span className="grid h-3.5 w-3.5 place-items-center">{mark}</span>
        ) : (
          <>
            <span className="ui-quiet-mark">{mark}</span>
            <span>{t('temporaryWorkspace.downloadShort')}</span>
          </>
        )}
      </Button>
      <DownloadError error={error} className="order-last basis-full px-1.5" />
    </>
  );
}
