'use client';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';
import { downloadAgentJobFile } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import { useAction } from '@/lib/useAction';
import { failureText } from '@/lib/utils/errors';

import { basename } from './WorkspaceImage';

/** Reads a file past the preview limit only when it is asked for. */
export function LargeFileDownload({ jobId, path }: { jobId: string; path: string }) {
  const t = useT();
  const { busy, error, run } = useAction((cause) => failureText(cause, ''));
  const download = async () => saveFile(await downloadAgentJobFile(jobId, path), basename(path));

  return (
    <>
      {error === null ? null : (
        <ErrorText as="span" role="alert">
          {t('workspaceFiles.fileDownloadFailed', { message: error })}
        </ErrorText>
      )}
      <Button look="ghost" size="compact" onClick={() => void run(download)} held={busy !== false}>
        {t(busy ? 'workspaceFiles.downloadingFile' : 'workspaceFiles.download')}
      </Button>
    </>
  );
}
