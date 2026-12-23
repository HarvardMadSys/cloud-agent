'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { downloadAgentWorkspace } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import { useMountedRef } from '@/lib/useMountedRef';
import { failureText } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';

/** Downloads a workspace's files, one download at a time. */
export function useWorkspaceDownload(jobId: string) {
  const [downloading, setDownloading] = useState(false);
  // The error's own words: empty when it has none, null when nothing failed.
  const [error, setError] = useState<string | null>(null);
  const mounted = useMountedRef();

  async function download() {
    if (downloading) return;
    setDownloading(true);
    setError(null);
    try {
      const { blob, filename } = await downloadAgentWorkspace(jobId);
      saveFile(blob, filename);
    } catch (cause: unknown) {
      if (mounted.current) setError(failureText(cause, ''));
    } finally {
      if (mounted.current) setDownloading(false);
    }
  }

  return { downloading, error, download };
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
        disabled={downloading}
        aria-busy={downloading || undefined}
        className="ui-button ui-button-secondary text-[13px] disabled:cursor-wait disabled:opacity-70"
      >
        <svg
          aria-hidden="true"
          className="h-3.5 w-3.5"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v11m0 0-4-4m4 4 4-4M5 19h14" />
        </svg>
        {t(downloading ? 'temporaryWorkspace.downloading' : 'temporaryWorkspace.download')}
      </button>
      <DownloadError error={error} />
    </span>
  );
}
