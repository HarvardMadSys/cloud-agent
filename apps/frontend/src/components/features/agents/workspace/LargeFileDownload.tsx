'use client';

import { useState } from 'react';

import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { downloadAgentJobFile } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import { useMountedRef } from '@/lib/useMountedRef';
import { failureText } from '@/lib/utils/errors';

import { basename } from './WorkspaceImage';

/** Reads a file past the preview limit only when it is asked for. */
export function LargeFileDownload({ jobId, path }: { jobId: string; path: string }) {
  const t = useT();
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useMountedRef();

  async function download() {
    if (reading) return;
    setReading(true);
    setError(null);
    try {
      saveFile(await downloadAgentJobFile(jobId, path), basename(path));
    } catch (cause: unknown) {
      if (mounted.current) setError(failureText(cause, ''));
    } finally {
      if (mounted.current) setReading(false);
    }
  }

  return (
    <>
      {error === null ? null : (
        <ErrorText as="span" role="alert">
          {t('workspaceFiles.fileDownloadFailed', { message: error })}
        </ErrorText>
      )}
      <button
        type="button"
        onClick={() => void download()}
        aria-disabled={reading}
        className="ui-button ui-button-ghost ui-button-compact"
      >
        {t(reading ? 'workspaceFiles.downloadingFile' : 'workspaceFiles.download')}
      </button>
    </>
  );
}
