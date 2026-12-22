'use client';

import { useEffect, useState } from 'react';

import { useT } from '@/components/providers';
import { getAgentJobFiles, type AgentJobFileApi, type AgentJobFilesApi } from '@/lib/api/agents';
import { useMountedRef } from '@/lib/useMountedRef';

import { filesError } from '../readFailures';
import type { AgentDiffFile } from '../types';
import { diffDisplay } from './diffDisplay';
import { FileView, PaneMessage, type MarkdownView } from './WorkspaceFileView';
import { ErrorText, StatusLine } from '@/components/ui/ErrorText';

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

function useCopyContents(path: string) {
  const t = useT();
  const [copying, setCopying] = useState(false);
  const [notice, setNotice] = useState<{ path: string; error: boolean; text: string } | null>(null);
  const mounted = useMountedRef();
  async function copy(contents: string) {
    setCopying(true);
    setNotice(null);
    try {
      await navigator.clipboard.writeText(contents);
      if (mounted.current)
        setNotice({ path, error: false, text: t('workspaceFiles.contentsCopied') });
    } catch {
      if (mounted.current) setNotice({ path, error: true, text: t('workspaceFiles.copyFailed') });
    } finally {
      if (mounted.current) setCopying(false);
    }
  }
  return { copying, notice: notice?.path === path ? notice : null, copy };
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
        <span className="flex flex-col items-center gap-3">
          <ErrorText as="span" role="alert">
            {read.error}
          </ErrorText>
          <button
            type="button"
            onClick={onRetry}
            aria-label={t('workspaceFiles.retryFile')}
            className="ui-button ui-button-secondary px-3 py-1.5 text-xs"
          >
            {t('workspaceFiles.retry')}
          </button>
          {/* The workspace may be gone for good; the diff is kept with the task. */}
          {onShowDiff ? (
            <button
              type="button"
              onClick={onShowDiff}
              className="ui-button ui-button-ghost px-3 py-1.5 text-xs"
            >
              {t('gitPanel.showDiff')}
            </button>
          ) : null}
        </span>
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
 * The Changes panel draws each preview only as its place comes near the view, so until the read
 * answers the box keeps its space: shrunk to the loading line, it would bring the next files near
 * and start their reads too. Text is then as tall as it runs, up to the limit, and a picture takes
 * its size from the box.
 */
function boxHeight(loading: boolean, shown: AgentJobFileApi | null): string {
  if (loading) return 'h-[min(28rem,60vh)]';
  if (!shown) return '';
  return !shown.binary && shown.content != null ? 'max-h-[min(28rem,60vh)]' : 'h-[min(28rem,60vh)]';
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
  const { copying, notice, copy } = useCopyContents(file.path);
  const [markdownView, setMarkdownView] = useState<MarkdownView>('preview');
  const node = read && 'node' in read ? read.node : null;
  const shown = !deleted && node?.kind === 'file' && node.status !== 'deleted' ? node : null;
  const height = boxHeight(!deleted && !read, shown);
  return (
    <div
      role="region"
      aria-label={t('workspaceFiles.previewAlt', { name: file.path })}
      tabIndex={0}
      className={`ui-focus-ring overflow-auto bg-surface -outline-offset-2 ${height}`}
    >
      {notice ? (
        <StatusLine error={notice.error} className="px-4 py-1 text-[12px]">
          {notice.text}
        </StatusLine>
      ) : null}
      {shown ? (
        <FileView
          jobId={jobId}
          file={shown}
          copying={copying}
          markdownView={markdownView}
          onMarkdownView={setMarkdownView}
          onCopy={(contents) => void copy(contents)}
          onOpenFile={onOpenFile}
        />
      ) : (
        <PreviewMessage deleted={deleted} read={read} onRetry={retry} onShowDiff={onShowDiff} />
      )}
    </div>
  );
}
