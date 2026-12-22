'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { downloadAgentWorkspace } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import { useMountedRef } from '@/lib/useMountedRef';
import { failureText } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { DownloadIcon } from '@/components/ui/icons';

export function WorkspaceDownloadButton({ jobId }: { jobId: string }) {
  const t = useT();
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

  return (
    <span className="inline-flex min-w-0 flex-col items-start gap-1">
      <button
        type="button"
        onClick={() => void download()}
        disabled={downloading}
        aria-busy={downloading || undefined}
        className="ui-button ui-button-secondary text-[13px] disabled:cursor-wait disabled:opacity-70"
      >
        <DownloadIcon size={14} />
        {downloading ? t('temporaryWorkspace.downloading') : t('temporaryWorkspace.download')}
      </button>
      {error !== null ? (
        <ErrorText as="span" role="alert" className="text-xs">
          {t('temporaryWorkspace.downloadFailed', { message: error })}
        </ErrorText>
      ) : null}
    </span>
  );
}
