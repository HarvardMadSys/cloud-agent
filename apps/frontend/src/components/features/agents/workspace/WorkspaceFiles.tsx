'use client';

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobFileEntryApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useMountedRef } from '@/lib/useMountedRef';

import type { AgentJob } from '../types';
import { useWorkspaceFiles, type WorkspaceDirectory } from './useWorkspaceFiles';
import { PANE_RESIZE_EVENT } from '../useResizablePane';
import {
  FileView,
  PaneMessage,
  statusClass,
  type FileStatus,
  type MarkdownView,
} from './WorkspaceFileView';
import { deletedWorkspacePaths } from './workspaceGitMetadata';
import { useRefreshFromEmpty, WorkspaceFilesEmpty, workspaceIsEmpty } from './WorkspaceFilesEmpty';
import { FileTreeToggle } from './FileTreeToggle';
import { FileGlyph } from './FileGlyph';
import { useSettledCount } from './useSettledCount';

/** Below this the tree and the file take turns instead of sharing the width. */
const TWO_PANE_MIN_WIDTH = 560;

type SidebarMode = 'files' | 'changes';

function basename(path: string): string {
  return path.split('/').filter(Boolean).pop() ?? path;
}

function dirname(path: string): string {
  const parts = path.split('/').filter(Boolean);
  parts.pop();
  return parts.join('/');
}

/** Directories first, then files, each alphabetical — the familiar tree order. */
function sortEntries(entries: AgentJobFileEntryApi[]): AgentJobFileEntryApi[] {
  return [...entries].sort((left, right) => {
    const leftDir = left.kind === 'directory' ? 0 : 1;
    const rightDir = right.kind === 'directory' ? 0 : 1;
    if (leftDir !== rightDir) return leftDir - rightDir;
    return left.name.localeCompare(right.name);
  });
}

function Caret({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2.4}
      className={`h-3 w-3 shrink-0 text-gray-500 dark:text-gray-400 transition-transform ${open ? 'rotate-90' : ''}`}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m9 18 6-6-6-6" />
    </svg>
  );
}

function StatusMark({ status }: { status?: FileStatus | null }) {
  if (!status) return null;
  return (
    <span
      title={status}
      className={`shrink-0 text-[12px] font-semibold uppercase ${statusClass(status)}`}
    >
      {status.charAt(0)}
    </span>
  );
}

function TreeLevel({
  path,
  depth,
  directories,
  expanded,
  selected,
  onToggle,
  onRetry,
  onOpen,
}: {
  path: string;
  depth: number;
  directories: Record<string, WorkspaceDirectory>;
  expanded: Record<string, boolean>;
  selected: string | null;
  onToggle: (path: string) => void;
  onRetry: (path: string) => void;
  onOpen: (path: string) => void;
}) {
  const t = useT();
  const state = directories[path];
  const indent = { paddingLeft: `${0.5 + depth * 0.875}rem` };

  if (state?.error) {
    return (
      <div style={indent} className="space-y-1 py-1 pr-2 text-[12px]">
        <p role="alert" className="text-red-600 dark:text-red-400">
          {state.error}
        </p>
        <button
          type="button"
          onClick={() => onRetry(path)}
          aria-label={t('workspaceFiles.retryFolder', { path: path || '/' })}
          className="rounded px-2 py-1 text-gray-600 hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:text-gray-300 dark:hover:bg-white/10"
        >
          {t('workspaceFiles.retry')}
        </button>
      </div>
    );
  }
  if (!state?.entries) {
    return state?.loading ? (
      <p style={indent} className="py-1 pr-2 text-[12px] text-muted">
        {t('common.loading')}
      </p>
    ) : null;
  }
  // The host leaves out entries past its limit and names that are not UTF-8,
  // and says so; without this a partial folder reads as the whole of it.
  const incomplete = state.truncated ? (
    <p style={indent} className="py-1 pr-2 text-[12px] text-muted">
      {t('workspaceFiles.listingIncomplete')}
    </p>
  ) : null;
  if (state.entries.length === 0) {
    return (
      incomplete ?? (
        <p style={indent} className="py-1 pr-2 text-[12px] text-muted">
          {t('workspaceFiles.emptyFolder')}
        </p>
      )
    );
  }

  return (
    <>
      {sortEntries(state.entries).map((entry) => {
        const isDirectory = entry.kind === 'directory';
        const open = Boolean(expanded[entry.path]);
        const active = selected === entry.path;
        return (
          <div key={entry.path}>
            <button
              type="button"
              onClick={() => (isDirectory ? onToggle(entry.path) : onOpen(entry.path))}
              aria-expanded={isDirectory ? open : undefined}
              aria-current={active ? 'true' : undefined}
              aria-label={entry.path}
              data-workspace-file={isDirectory ? undefined : entry.path}
              title={entry.path}
              style={indent}
              className={`ui-focus-ring flex min-h-8 w-full items-center gap-2 rounded-md py-[5px] pr-2 text-left text-[13px] ${
                active
                  ? 'bg-gray-200/60 dark:bg-white/10 text-gray-900 dark:text-gray-50'
                  : 'text-gray-800 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-white/10'
              }`}
            >
              {isDirectory ? <Caret open={open} /> : <FileGlyph name={entry.name} />}
              <span className="min-w-0 flex-1 truncate">{entry.name}</span>
              <StatusMark status={entry.status ?? null} />
            </button>
            {isDirectory && open ? (
              <TreeLevel
                path={entry.path}
                depth={depth + 1}
                directories={directories}
                expanded={expanded}
                selected={selected}
                onToggle={onToggle}
                onRetry={onRetry}
                onOpen={onOpen}
              />
            ) : null}
          </div>
        );
      })}
      {incomplete}
    </>
  );
}

function ChangedList({
  job,
  selected,
  onOpen,
}: {
  job: Pick<AgentJob, 'diffFiles' | 'diffFileDetails'>;
  selected: string | null;
  onOpen: (path: string) => void;
}) {
  const t = useT();
  const details = job.diffFileDetails ?? [];
  const rows = job.diffFiles.map((path) => ({
    path,
    stat: details.find((file) => file.path === path),
  }));

  if (rows.length === 0) {
    return <p className="px-3 py-4 text-[12px] text-muted">{t('workspaceFiles.noChanges')}</p>;
  }

  return (
    <>
      {rows.map((row) => (
        <button
          key={row.path}
          type="button"
          onClick={() => onOpen(row.path)}
          aria-label={row.path}
          aria-current={selected === row.path ? 'true' : undefined}
          data-workspace-file={row.path}
          title={row.path}
          className={`ui-focus-ring flex min-h-10 w-full items-center gap-2 rounded-md py-2 pl-2 pr-2 text-left text-[13px] ${
            selected === row.path
              ? 'bg-gray-200/60 dark:bg-white/10 text-gray-900 dark:text-gray-50'
              : 'text-gray-800 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-white/10'
          }`}
        >
          <FileGlyph name={basename(row.path)} />
          <span className="min-w-0 flex-1">
            <span className="block break-all">{basename(row.path)}</span>
            {dirname(row.path) ? (
              <span className="mt-0.5 block break-all text-[12px] text-muted">
                {dirname(row.path)}
              </span>
            ) : null}
          </span>
          {row.stat ? (
            <span aria-hidden="true" className="shrink-0 font-mono text-[12px] text-muted">
              <span className="text-emerald-600 dark:text-emerald-400">+{row.stat.add}</span>{' '}
              <span className="text-red-500 dark:text-red-400">−{row.stat.del}</span>
            </span>
          ) : null}
        </button>
      ))}
    </>
  );
}

/** The header's note while the pane has not read the live workspace, or could not. */
function sourceNote(
  folder: WorkspaceDirectory | undefined,
  file: { source?: 'workspace' } | null,
  source: 'workspace' | null,
): TranslationKey | null {
  if (folder?.error) return 'workspaceFiles.unavailable';
  return (file?.source ?? source) === 'workspace' ? null : 'common.loading';
}

/**
 * Two-pane workspace browser: a lazily expanded tree beside a file viewer.
 *
 * Read-only: the workspace write endpoint exists, but changing a run's files
 * by hand belongs in the conversation, not in this pane. Every successful
 * response comes from the retained container's current workspace.
 */
export function WorkspaceFiles({
  job,
  active,
  requestedPath,
  requestToken,
  fill = false,
}: {
  job: Pick<AgentJob, 'id' | 'state' | 'diffFiles' | 'diffFileDetails' | 'workspaceGitChanges'>;
  active: boolean;
  requestedPath?: string | null;
  /** Increment to reopen the same path after a new conversation action. */
  requestToken?: number;
  /** Take the panel's whole height, as in a full-screen workspace, not a fixed one. */
  fill?: boolean;
}) {
  const t = useT();
  const settledDiffCount = useSettledCount(job.diffFiles.length);
  const {
    directories,
    expanded,
    selected,
    directoryPath,
    file,
    fileLoading,
    fileError,
    fileMissing,
    source,
    toggleDirectory,
    retryDirectory,
    openFile,
    retryFile,
    showRootDirectory,
    closeFile,
    reload,
  } = useWorkspaceFiles(job.id, active, `${job.state}:${settledDiffCount}`);
  // The live workspace has nothing at a path the run deleted, so its read
  // finds nothing there. The diff says why, and no retry would find it.
  const deletedPaths = useMemo(
    () => deletedWorkspacePaths(job.diffFileDetails, job.workspaceGitChanges),
    [job.diffFileDetails, job.workspaceGitChanges],
  );
  const selectedDeleted = Boolean(fileMissing && selected && deletedPaths.has(selected));
  const processedRequest = useRef<{
    jobId: string;
    path: string;
    token: number | undefined;
  } | null>(null);

  useEffect(() => {
    if (!requestedPath) {
      processedRequest.current = null;
      return;
    }
    if (!active) return;
    const previous = processedRequest.current;
    if (
      previous?.jobId === job.id &&
      previous.path === requestedPath &&
      previous.token === requestToken
    ) {
      return;
    }
    processedRequest.current = { jobId: job.id, path: requestedPath, token: requestToken };
    openFile(requestedPath);
  }, [active, job.id, requestedPath, requestToken, openFile]);

  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [paneWidth, setPaneWidth] = useState(0);
  const [mode, setMode] = useState<SidebarMode>('files');
  const [markdownView, setMarkdownView] = useState<MarkdownView>('preview');
  const listId = useId();
  const [pathInput, setPathInput] = useState('');
  const [copying, setCopying] = useState(false);
  const [copyNotice, setCopyNotice] = useState<{ error: boolean; text: string } | null>(null);
  // Clipboard promises belong to the selection they started from.
  const copyScope = useMemo(() => ({ jobId: job.id, selected, file }), [job.id, selected, file]);
  const currentCopyScope = useRef(copyScope);
  currentCopyScope.current = copyScope;
  const paneRef = useRef<HTMLElement | null>(null);
  const previewRef = useRef<HTMLDivElement | null>(null);
  const tabRefs = useRef<Partial<Record<SidebarMode, HTMLButtonElement | null>>>({});
  const focusPreview = useRef(false);
  const returnPath = useRef<string | null>(null);
  const focusList = useRef(false);

  useEffect(() => {
    setCopyNotice(null);
    setCopying(false);
  }, [copyScope]);
  const mounted = useMountedRef();

  async function copy(value: string, kind: 'path' | 'contents') {
    const scope = currentCopyScope.current;
    setCopyNotice(null);
    setCopying(true);
    try {
      await navigator.clipboard.writeText(value);
      if (mounted.current && currentCopyScope.current === scope)
        setCopyNotice({
          error: false,
          text: t(kind === 'path' ? 'workspaceFiles.pathCopied' : 'workspaceFiles.contentsCopied'),
        });
    } catch {
      if (mounted.current && currentCopyScope.current === scope)
        setCopyNotice({ error: true, text: t('workspaceFiles.copyFailed') });
    } finally {
      if (mounted.current && currentCopyScope.current === scope) setCopying(false);
    }
  }

  const root = directories[''];
  // The workspace pane is user-resizable, so whether there is room for two
  // panes is a fact about this box and not about the viewport. Unmeasured (SSR,
  // jsdom) counts as roomy: the two-pane layout is the normal one.
  const narrow = paneWidth > 0 && paneWidth < TWO_PANE_MIN_WIDTH;
  // When it is not, the tree and the file take turns and the header button
  // walks back to the tree.
  const showTree = sidebarOpen && !(narrow && selected);

  function chooseFile(path: string) {
    returnPath.current = path;
    focusPreview.current = narrow;
    openFile(path);
  }

  // A typed path, or a link in a document: either may name a folder, which
  // only the tree can show.
  function openPath(path: string) {
    setSidebarOpen(true);
    setMode('files');
    chooseFile(path);
  }

  function returnToList() {
    returnPath.current = selected;
    focusList.current = true;
    setSidebarOpen(true);
    closeFile();
  }

  useEffect(() => {
    if (!active) return;
    if (narrow && focusPreview.current && !fileLoading) {
      focusPreview.current = false;
      if (selected) previewRef.current?.focus({ preventScroll: true });
      // A typed path can open a folder instead of a preview. Keep keyboard
      // focus in the visible list after its contents replace the pending read.
      else focusList.current = true;
    }
    if (showTree && focusList.current) {
      focusList.current = false;
      const panel = document.getElementById(`${listId}-panel-${mode}`);
      const row = Array.from(
        panel?.querySelectorAll<HTMLButtonElement>('[data-workspace-file]') ?? [],
      ).find((button) => button.dataset.workspaceFile === returnPath.current);
      (row ?? tabRefs.current[mode])?.focus({ preventScroll: true });
      row?.scrollIntoView?.({ block: 'nearest' });
    }
  }, [active, fileLoading, listId, mode, narrow, selected, showTree]);

  const attachPane = useCallback((node: HTMLElement | null) => {
    paneRef.current = node;
    if (node) setPaneWidth(node.clientWidth);
  }, []);

  useEffect(() => {
    const measure = () => {
      if (paneRef.current) setPaneWidth(paneRef.current.clientWidth);
    };
    measure();
    window.addEventListener('resize', measure);
    window.addEventListener(PANE_RESIZE_EVENT, measure);
    const observer =
      typeof ResizeObserver === 'undefined' || !paneRef.current
        ? null
        : new ResizeObserver(measure);
    observer?.observe(paneRef.current as HTMLElement);
    return () => {
      window.removeEventListener('resize', measure);
      window.removeEventListener(PANE_RESIZE_EVENT, measure);
      observer?.disconnect();
    };
  }, []);

  const sourceKey = sourceNote(directories[directoryPath ?? ''], file, source);
  const sourceLabel = sourceKey && t(sourceKey);
  const empty = workspaceIsEmpty(root, { directoryPath, selected, changes: job.diffFiles.length });
  // With the tree hidden, the preview is all that replaces the empty state.
  const refreshEmpty = useRefreshFromEmpty(
    empty,
    reload,
    () => tabRefs.current[mode] ?? previewRef.current,
  );

  return (
    <section
      ref={attachPane}
      aria-label={t('workspaceFiles.region')}
      className={`flex ${fill ? 'h-full' : 'h-[36rem] max-h-[calc(100vh-11rem)]'} flex-col overflow-hidden rounded-xl border border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900`}
    >
      <div className="flex min-h-14 shrink-0 items-center gap-2 border-b border-border bg-surface-muted px-2.5 py-2">
        {narrow && selected ? (
          <button
            type="button"
            onClick={returnToList}
            aria-label={t('workspaceFiles.backToList')}
            className="ui-button ui-button-ghost shrink-0 px-2 text-xs"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" className="h-4 w-4">
              <path
                d="m14 6-6 6 6 6"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            {t('workspaceFiles.back')}
          </button>
        ) : empty ? null : (
          <FileTreeToggle shown={showTree} onToggle={() => setSidebarOpen((open) => !open)} />
        )}

        {selected ? (
          <span className="min-w-0 flex-1" title={selected}>
            <span className="block break-all text-[13px] font-medium text-foreground">
              {basename(selected)}
            </span>
            {dirname(selected) ? (
              <span className="mt-0.5 block break-all text-[12px] text-muted">
                {dirname(selected)}
              </span>
            ) : null}
          </span>
        ) : (
          <span className="text-[13px] text-gray-500 dark:text-gray-400">
            {t('workspaceFiles.noFileOpen')}
          </span>
        )}

        {sourceLabel ? (
          <span className="ml-auto shrink-0 rounded bg-white dark:bg-gray-900 px-2 py-0.5 text-[12px] text-muted ring-1 ring-gray-200 dark:ring-white/10">
            {sourceLabel}
          </span>
        ) : null}
        {selected ? (
          <button
            type="button"
            disabled={copying}
            onClick={() => void copy(selected, 'path')}
            className="ml-auto shrink-0 rounded px-2 py-1 text-[12px] font-medium text-gray-600 hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 disabled:opacity-50 dark:text-gray-300 dark:hover:bg-white/10"
          >
            {t('workspaceFiles.copyPath')}
          </button>
        ) : null}
      </div>

      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!pathInput || !active) return;
          openPath(pathInput);
        }}
        className="flex shrink-0 items-center gap-2 border-b border-gray-200 px-3 py-2 dark:border-white/10"
      >
        <input
          type="text"
          value={pathInput}
          onChange={(event) => setPathInput(event.target.value)}
          aria-label={t('workspaceFiles.pathLabel')}
          placeholder={t('workspaceFiles.pathPlaceholder')}
          maxLength={4096}
          spellCheck={false}
          autoComplete="off"
          className="min-w-0 flex-1 rounded-md border border-gray-200 bg-transparent px-2 py-1.5 font-mono text-xs text-gray-800 placeholder:text-muted focus:outline-none focus:ring-2 focus:ring-indigo-500/30 dark:border-white/10 dark:text-gray-100"
        />
        <button
          type="submit"
          disabled={!pathInput || !active}
          className="shrink-0 rounded-md border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 disabled:opacity-50 dark:border-white/10 dark:text-gray-300 dark:hover:bg-white/10"
        >
          {t('workspaceFiles.openPath')}
        </button>
      </form>
      {copyNotice ? (
        <p
          role={copyNotice.error ? 'alert' : 'status'}
          className={`shrink-0 px-3 py-1 text-[12px] ${copyNotice.error ? 'text-red-600 dark:text-red-400' : 'text-gray-600 dark:text-gray-300'}`}
        >
          {copyNotice.text}
        </p>
      ) : null}

      {empty ? (
        <WorkspaceFilesEmpty refreshing={root.loading} onRefresh={refreshEmpty} />
      ) : (
        <div className="flex min-h-0 flex-1">
          {showTree ? (
            <aside
              className={`flex shrink-0 flex-col border-r border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900 ${
                narrow ? 'w-full' : 'w-56'
              }`}
            >
              <div className="flex shrink-0 items-center gap-2 border-b border-border px-2 text-[12px]">
                <div
                  role="tablist"
                  aria-label={t('workspaceFiles.fileList')}
                  className="flex min-w-0 items-center gap-1"
                >
                  {(['files', 'changes'] as SidebarMode[]).map((key) => (
                    <button
                      key={key}
                      type="button"
                      ref={(node) => {
                        tabRefs.current[key] = node;
                      }}
                      id={`${listId}-tab-${key}`}
                      role="tab"
                      aria-selected={mode === key}
                      aria-controls={`${listId}-panel-${key}`}
                      tabIndex={mode === key ? 0 : -1}
                      onClick={() => setMode(key)}
                      onKeyDown={(event) => {
                        const next =
                          event.key === 'Home'
                            ? 'files'
                            : event.key === 'End'
                              ? 'changes'
                              : ['ArrowLeft', 'ArrowRight'].includes(event.key)
                                ? key === 'files'
                                  ? 'changes'
                                  : 'files'
                                : null;
                        if (!next) return;
                        event.preventDefault();
                        setMode(next);
                        tabRefs.current[next]?.focus();
                      }}
                      className="ui-tab min-h-10 px-2 font-medium"
                    >
                      {t(key === 'files' ? 'workspaceFiles.allFiles' : 'jobPage.changes')}
                      {key === 'changes' && job.diffFiles.length ? (
                        <span className="ml-1 text-[12px] text-muted">{job.diffFiles.length}</span>
                      ) : null}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={reload}
                  aria-label={t('workspaceFiles.refresh')}
                  className="ui-icon-button ui-button-ghost ml-auto"
                >
                  <svg
                    aria-hidden="true"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={1.8}
                    className="h-3.5 w-3.5"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M4 12a8 8 0 0 1 13.7-5.6L20 8m0-4v4h-4M20 12a8 8 0 0 1-13.7 5.6L4 16m0 4v-4h4"
                    />
                  </svg>
                </button>
              </div>
              {directoryPath && mode === 'files' ? (
                <div className="flex shrink-0 items-center gap-2 border-b border-gray-200 px-2 py-1.5 text-[12px] dark:border-white/10">
                  <button
                    type="button"
                    onClick={showRootDirectory}
                    className="shrink-0 rounded px-1 py-1 text-gray-600 hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:text-gray-300 dark:hover:bg-white/10"
                  >
                    {t('workspaceFiles.root')}
                  </button>
                  <span
                    title={directoryPath}
                    className="min-w-0 truncate font-mono text-gray-500 dark:text-gray-400"
                  >
                    {directoryPath}
                  </span>
                </div>
              ) : null}
              <div
                id={`${listId}-panel-files`}
                role="tabpanel"
                aria-labelledby={`${listId}-tab-files`}
                hidden={mode !== 'files'}
                className="min-h-0 flex-1 overflow-auto px-1 py-1"
              >
                {mode === 'files' ? (
                  <TreeLevel
                    path={directoryPath ?? ''}
                    depth={0}
                    directories={directories}
                    expanded={expanded}
                    selected={selected}
                    onToggle={toggleDirectory}
                    onRetry={retryDirectory}
                    onOpen={chooseFile}
                  />
                ) : null}
              </div>
              <div
                id={`${listId}-panel-changes`}
                role="tabpanel"
                aria-labelledby={`${listId}-tab-changes`}
                hidden={mode !== 'changes'}
                className="min-h-0 flex-1 overflow-auto px-1 py-1"
              >
                {mode === 'changes' ? (
                  <ChangedList job={job} selected={selected} onOpen={chooseFile} />
                ) : null}
              </div>
            </aside>
          ) : null}

          <div
            ref={previewRef}
            role="region"
            aria-label={
              selected
                ? t('workspaceFiles.previewAlt', { name: selected })
                : t('workspaceFiles.filePreview')
            }
            aria-busy={fileLoading}
            tabIndex={selected ? 0 : -1}
            onKeyDown={(event) => {
              if (narrow && selected && event.key === 'Escape' && !event.defaultPrevented) {
                event.preventDefault();
                event.stopPropagation();
                returnToList();
              }
            }}
            className={`ui-focus-ring min-w-0 flex-1 overflow-auto bg-surface -outline-offset-2 ${showTree && narrow ? 'hidden' : ''}`}
          >
            {fileLoading ? (
              <PaneMessage>{t('workspaceFiles.loadingFile')}</PaneMessage>
            ) : fileError && selectedDeleted ? (
              <PaneMessage>{t('workspaceFiles.deleted')}</PaneMessage>
            ) : fileError ? (
              <PaneMessage>
                <span className="flex flex-col items-center gap-3">
                  <span role="alert" className="text-red-600 dark:text-red-400">
                    {fileError}
                  </span>
                  <button
                    type="button"
                    onClick={retryFile}
                    aria-label={t('workspaceFiles.retryFile')}
                    className="rounded-md border border-gray-200 px-3 py-1.5 text-xs text-gray-600 hover:bg-gray-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:border-white/10 dark:text-gray-300 dark:hover:bg-white/5"
                  >
                    {t('workspaceFiles.retry')}
                  </button>
                </span>
              </PaneMessage>
            ) : !selected || !file ? (
              <PaneMessage>
                {directoryPath === null && root?.error ? (
                  <span className="flex flex-col items-center gap-3">
                    <span role="alert" className="text-red-600 dark:text-red-400">
                      {root.error}
                    </span>
                    <button
                      type="button"
                      onClick={() => retryDirectory('')}
                      className="rounded-md border border-gray-200 dark:border-white/10 px-3 py-1.5 text-xs text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-white/5"
                    >
                      {t('workspaceFiles.retry')}
                    </button>
                  </span>
                ) : (
                  t('workspaceFiles.selectFile')
                )}
              </PaneMessage>
            ) : file.kind === 'symlink' ? (
              <PaneMessage>{t('workspaceFiles.symlink')}</PaneMessage>
            ) : file.status === 'deleted' ? (
              <PaneMessage>{t('workspaceFiles.deleted')}</PaneMessage>
            ) : (
              <FileView
                jobId={job.id}
                file={file}
                copying={copying}
                markdownView={markdownView}
                onMarkdownView={setMarkdownView}
                onCopy={(contents) => void copy(contents, 'contents')}
                onOpenFile={openPath}
              />
            )}
          </div>
        </div>
      )}
    </section>
  );
}
