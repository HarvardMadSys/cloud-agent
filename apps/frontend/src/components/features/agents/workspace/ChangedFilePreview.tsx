'use client';

import { useEffect, useMemo, useState } from 'react';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { getAgentJobFiles, type AgentJobFileApi, type AgentJobFilesApi } from '@/lib/api/agents';

import { filesError } from '../readFailures';
import type { AgentDiffFile } from '../types';
import { diffDisplay } from './diffDisplay';
import {
  FileView,
  needsHeight,
  PaneMessage,
  usePreviewViewerPending,
  type FileViewMode,
} from './WorkspaceFileView';
import { RetryNotice } from '@/components/ui/RetryNotice';

// A changed file as the workspace holds it now, shown the way the Files tab shows it. The Changes
// panel of a conversation without a repository leads with it, since nothing there is reviewed as a
// pull request.

type Read = { path: string; node: AgentJobFilesApi } | { path: string; error: string };

const ignoreLink = () => {};

function useChangedFile(jobId: string, path: string, enabled: boolean, version: string) {
  const [read, setRead] = useState<Read | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!enabled) return undefined;
    let cancelled = false;
    getAgentJobFiles(jobId, path).then(
      (node) => {
        if (!cancelled) setRead({ path, node });
      },
      (cause: unknown) => {
        if (!cancelled) setRead({ path, error: filesError(cause) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [attempt, enabled, jobId, path, version]);
  // Another file's answer is not this one's: until this one's comes, it is loading.
  return { read: read?.path === path ? read : null, retry: () => setAttempt((n) => n + 1) };
}

function PreviewMessage({
  deleted,
  read,
  onRetry,
  onShowDiff,
}: {
  deleted: boolean;
  read: Read | null;
  onRetry: () => void;
  onShowDiff?: () => void;
}) {
  const t = useT();
  const node = read && 'node' in read ? read.node : null;
  if (deleted || (node && node.kind !== 'directory' && node.status === 'deleted'))
    return <PaneMessage>{t('workspaceFiles.deleted')}</PaneMessage>;
  if (read && 'error' in read)
    return (
      <PaneMessage>
        <div className="flex flex-col items-center gap-3">
          <RetryNotice
            layout="center"
            message={read.error}
            name={t('workspaceFiles.retryFile')}
            onRetry={onRetry}
          />
          {/* The workspace may be gone for good; the diff is kept with the task. */}
          {onShowDiff ? (
            <Button look="ghost" onClick={onShowDiff}>
              {t('gitPanel.showDiff')}
            </Button>
          ) : null}
        </div>
      </PaneMessage>
    );
  if (!node) return <PaneMessage>{t('workspaceFiles.loadingFile')}</PaneMessage>;
  return (
    <PaneMessage>
      {t(node.kind === 'symlink' ? 'workspaceFiles.symlink' : 'gitPanel.noPreview')}
    </PaneMessage>
  );
}

/**
 * The Changes panel draws each preview only as its place comes near the view, so until both the
 * read and any lazy viewer chunk answer, the box keeps its space: shrunk to the loading line, it
 * would bring the next files near and start their reads too. Text is then as tall as it runs, up
 * to the limit, and a picture or a table takes its size from the box.
 */
function boxHeight(
  loading: boolean,
  shown: AgentJobFileApi | null,
  view: FileViewMode,
  viewerPending: boolean,
): string {
  if (loading || viewerPending) return 'h-[min(28rem,60vh)]';
  if (!shown) return '';
  return needsHeight(shown, view) ? 'h-[min(28rem,60vh)]' : 'max-h-[min(28rem,60vh)]';
}

export function ChangedFilePreview({
  jobId,
  file,
  active,
  version,
  onOpenFile = ignoreLink,
  onShowDiff,
}: {
  jobId: string;
  file: AgentDiffFile;
  active: boolean;
  /** Changes whenever the workspace may hold another version of the file. */
  version: string;
  onOpenFile?: (path: string) => void;
  onShowDiff?: () => void;
}) {
  const t = useT();
  // The workspace has nothing at a path the diff deletes.
  const deleted = diffDisplay(file).facts.some((fact) => fact.kind === 'deleted');
  const { read, retry } = useChangedFile(jobId, file.path, active && !deleted, version);
  const [view, setView] = useState<FileViewMode>('preview');
  const node = read && 'node' in read ? read.node : null;
  const shown = !deleted && node?.kind === 'file' && node.status !== 'deleted' ? node : null;
  const viewerPending = usePreviewViewerPending(shown, view);
  const height = useMemo(
    () => boxHeight(!deleted && !read, shown, view, viewerPending),
    [deleted, read, shown, view, viewerPending],
  );
  return (
    <div
      role="region"
      aria-label={t('workspaceFiles.previewAlt', { name: file.path })}
      tabIndex={0}
      className={`ui-focus-ring overflow-auto bg-surface -outline-offset-2 ${height}`}
    >
      {shown ? (
        <FileView jobId={jobId} file={shown} view={view} onView={setView} onOpenFile={onOpenFile} />
      ) : (
        <PreviewMessage deleted={deleted} read={read} onRetry={retry} onShowDiff={onShowDiff} />
      )}
    </div>
  );
}
