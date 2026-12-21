'use client';

import { useEffect, useState } from 'react';

import { useT } from '@/components/providers';
import { getAgentJobFiles, type AgentJobFileApi, type AgentJobFilesApi } from '@/lib/api/agents';
import { useMountedRef } from '@/lib/useMountedRef';

import { filesError } from '../readFailures';
import type { AgentDiffFile } from '../types';
import { diffDisplay } from './diffDisplay';
import { FileView, PaneMessage, type MarkdownView } from './WorkspaceFileView';

// A changed file as the workspace holds it now, shown the way the Files tab
// shows it: a document, code or a picture, rather than the lines a diff adds
// and removes. The Changes panel of a conversation without a repository leads
// with it, since nothing there is reviewed as a pull request.

type Read = { path: string; node: AgentJobFilesApi } | { path: string; error: string };

const ignoreLink = () => {};

/** What the workspace answered for the file, read while the panel shows it. */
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

/** Copy a file's contents, saying how it went until another file is shown. */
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

/** What stands in for the file while there is none to show. */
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
          <span role="alert" className="text-red-600 dark:text-red-400">
            {read.error}
          </span>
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
 * How tall the preview's box is. The Changes panel stacks one preview per
 * file and draws each only as its place comes near the view, so until the
 * read answers, the box keeps the space the file held before it was drawn:
 * shrunk to the loading line, it would bring the files after it near the
 * view, and each of them would start its own read. Then text is as tall as
 * it runs, up to the box's limit; a picture, or the message that stands in
 * for one, takes its size from the box; a message in place of the file is as
 * tall as its words.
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
  /** Whether the panel is shown: the workspace is read only then. */
  active: boolean;
  /** Changes whenever the workspace may hold another version of the file. */
  version: string;
  /** A relative link in a document names another file of the workspace. */
  onOpenFile?: (path: string) => void;
  /** Offered beside Retry when the file cannot be read: show the change as a diff. */
  onShowDiff?: () => void;
}) {
  const t = useT();
  // The workspace has nothing at a path the diff deletes; no read would find it.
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
        <p
          role={notice.error ? 'alert' : 'status'}
          className={`px-4 py-1 text-[12px] ${notice.error ? 'text-red-600 dark:text-red-400' : 'text-muted'}`}
        >
          {notice.text}
        </p>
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
