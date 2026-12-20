'use client';

import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { downloadAgentWorkspace } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import { failureText } from '@/lib/utils/errors';

// The one way a temporary workspace's files leave it.
//
// A temporary workspace has no repository: nothing it does is published, and
// once its sandbox is gone so are its files. Each turn's result offers the
// workspace download, and so does the confirmation that deletes the task
// (`ArchiveDeleteDialog`), which is where the files would be lost. The
// new-task page says where the files stay only in the Start from scratch
// option's own description: a line under the composer on every such task
// warned about a delete nobody had asked for.

/** Download the whole workspace; a refusal is said beside the button. */
export function WorkspaceDownloadButton({
  jobId,
  className = '',
}: {
  jobId: string;
  className?: string;
}) {
  const t = useT();
  const [downloading, setDownloading] = useState(false);
  // The error's own words, added to the sentence that says what failed: empty
  // when it has none, and null when nothing failed.
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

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
    <span className={`inline-flex min-w-0 flex-col items-start gap-1 ${className}`}>
      <button
        type="button"
        onClick={() => void download()}
        disabled={downloading}
        aria-busy={downloading || undefined}
        className="ui-focus-ring inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-surface-hover disabled:cursor-wait disabled:opacity-70 [@media(pointer:coarse)]:min-h-11"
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
        {downloading ? t('temporaryWorkspace.downloading') : t('temporaryWorkspace.download')}
      </button>
      {error !== null ? (
        <span role="alert" className="text-xs text-red-600 dark:text-red-400">
          {t('temporaryWorkspace.downloadFailed', { message: error })}
        </span>
      ) : null}
    </span>
  );
}
