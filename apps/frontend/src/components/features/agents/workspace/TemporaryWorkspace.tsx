'use client';

import { useT } from '@/components/providers';
import { downloadAgentWorkspace } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import { useAction } from '@/lib/useAction';
import { failureText } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { DownloadIcon } from '@/components/ui/icons';

/** Downloads a workspace's files, one download at a time. */
export function useWorkspaceDownload(jobId: string) {
  // The error's own words: empty when it has none, null when nothing failed.
  const { busy, error, run } = useAction((cause) => failureText(cause, ''));
  const download = () =>
    run(async () => {
      const { blob, filename } = await downloadAgentWorkspace(jobId);
      saveFile(blob, filename);
    });
  return { downloading: busy, error, download };
}

export function DownloadError({
  error,
  className = '',
}: {
  error: string | null;
  className?: string;
}) {
  const t = useT();
  if (error === null) return null;
  return (
    <ErrorText as="span" role="alert" className={`text-xs ${className}`}>
      {t('temporaryWorkspace.downloadFailed', { message: error })}
    </ErrorText>
  );
}

export function WorkspaceDownloadButton({ jobId }: { jobId: string }) {
  const t = useT();
  const { downloading, error, download } = useWorkspaceDownload(jobId);
  return (
    <span className="inline-flex min-w-0 flex-col items-start gap-1">
      <button
        type="button"
        onClick={() => void download()}
        aria-disabled={downloading}
        aria-busy={downloading}
        className="ui-button ui-button-secondary ui-button-held text-[13px]"
      >
        <DownloadIcon size={14} />
        {t(downloading ? 'temporaryWorkspace.downloading' : 'temporaryWorkspace.download')}
      </button>
      <DownloadError error={error} />
    </span>
  );
}
