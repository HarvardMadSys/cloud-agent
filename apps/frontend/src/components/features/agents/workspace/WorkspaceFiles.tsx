'use client';

import '@/lib/i18n/dictionaries/workspacePanes';
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';

import { useLocale } from '@/components/providers';
import { Button, buttonClass } from '@/components/ui/Button';
import type { TranslationKey } from '@/lib/i18n/translate';
import { usePhone } from '@/lib/phoneScreen';
import { useSettledValue } from '@/lib/useSettledValue';

import { changedFileCount } from '../conversationJob';
import type { AgentJob } from '../types';
import { useRestoredVersion } from '../restore/FileRestoresProvider';
import { useWorkspaceFiles, type WorkspaceDirectory } from './useWorkspaceFiles';
import { PANE_RESIZE_EVENT } from '../useResizablePane';
import { FileView, NotCopied, PaneMessage, type FileViewMode } from './WorkspaceFileView';
import { ChangedList, dirname } from './WorkspaceChangedList';
import { basename } from './WorkspaceImage';
import { useRefreshFromEmpty, WorkspaceFilesEmpty, workspaceIsEmpty } from './WorkspaceFilesEmpty';
import { VsCodeLink } from '../vscode/VsCodeLink';
import { FileTreeToggle } from './FileTreeToggle';
import { TreeLevel } from './WorkspaceFileTree';
import { useWorkspaceChanges } from './useWorkspaceChanges';
import { CopyButton } from '@/components/ui/CopyButton';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { BackIcon } from '@/components/ui/icons';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { SCROLL_AREA_BOTH, SCROLL_FOCUS } from '@/components/ui/ScrollArea';

/** Below this the tree and the file take turns instead of sharing the width. */
const TWO_PANE_MIN_WIDTH = 560;

/**
 * How long the change count must stand before the tree reads again: the agent adds files one at a
 * time, and reading for each cost over a hundred requests in a twenty-file turn. The job's state is
 * in the same key, so a turn that ends still reads at once.
 */
const DIFF_SETTLE_MS = 1500;

type SidebarMode = 'files' | 'changes';

/** The header's note while the pane has not read the live workspace, or could not. */
function sourceNote(
  folder: WorkspaceDirectory | undefined,
  file: { source?: 'workspace' } | null,
  source: 'workspace' | null,
): TranslationKey | null {
  if (folder?.error) return 'workspaceFiles.unavailable';
  return (file?.source ?? source) === 'workspace' ? null : 'common.loading';
}

/** The number of changes beside their tab, where there are any. */
function countLabel(count: number | null | undefined, locale: string): string | undefined {
  return count ? count.toLocaleString(locale) : undefined;
}

function useHeadShown(selected: string | null, note: TranslationKey | null): boolean {
  return !usePhone() || selected !== null || note === 'workspaceFiles.unavailable';
}

/** The open file's name, over the tree and the file. */
function FileHead({
  path,
  note,
  onBack,
  onCopyFailed,
  children,
}: {
  path: string | null;
  note: TranslationKey | null;
  /** Back to the list, where the file took its place. */
  onBack?: () => void;
  /** The path that could not be copied, or none once one was. */
  onCopyFailed: (path: string | undefined) => void;
  /** The tree's toggle, where the two stand side by side. */
  children: ReactNode;
}) {
  const { t } = useLocale();
  return (
    <div className="flex min-h-12 shrink-0 items-center gap-2 border-b border-border px-2.5 py-1.5">
      {onBack ? (
        <Button
          look="ghost"
          onClick={onBack}
          aria-label={t('workspaceFiles.backToList')}
          className="shrink-0 px-2 text-xs"
        >
          <BackIcon />
          {t('workspaceFiles.back')}
        </Button>
      ) : (
        children
      )}

      {path ? (
        <span className="min-w-0 flex-1" title={path}>
          <span className="block break-all text-[13px] font-medium text-foreground">
            {basename(path)}
          </span>
          {dirname(path) ? (
            <span className="mt-0.5 block break-all text-[12px] text-secondary">
              {dirname(path)}
            </span>
          ) : null}
        </span>
      ) : (
        <span className="text-[13px] text-muted">{t('workspaceFiles.noFileOpen')}</span>
      )}

      {note ? (
        <span className="ml-auto shrink-0 rounded bg-surface px-2 py-0.5 text-[12px] text-secondary ring-1 ring-border">
          {t(note)}
        </span>
      ) : null}
      {path ? (
        <CopyButton
          text={path}
          label={t('workspaceFiles.copyPath')}
          copiedLabel={t('workspaceFiles.copied')}
          said={t('workspaceFiles.pathCopied')}
          onCopy={(copied) => onCopyFailed(copied ? undefined : path)}
          className={`${buttonClass('ghost', 'compact')} ml-auto shrink-0`}
        />
      ) : null}
    </div>
  );
}

/** Read-only: changing a run's files by hand belongs in the conversation, not here. */
export function WorkspaceFiles({
  job,
  active,
  requestedPath,
  requestToken,
  vscode,
}: {
  job: Pick<
    AgentJob,
    | 'id'
    | 'threadId'
    | 'sandboxId'
    | 'state'
    | 'diffFiles'
    | 'diffFileDetails'
    | 'workspaceChangeCount'
    | 'workspaceGitChanges'
    | 'workspaceGitRevision'
  >;
  active: boolean;
  requestedPath?: string | null;
  /** Increment to reopen the same path after a new conversation action. */
  requestToken?: number;
  /** Whether the workspace can also be opened in VS Code. */
  vscode?: boolean;
}) {
  const { locale, t } = useLocale();
  const changeCount = changedFileCount(job);
  const settledDiffCount = useSettledValue(changeCount, DIFF_SETTLE_MS);
  const restored = useRestoredVersion();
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
  } = useWorkspaceFiles(job.id, active, `${job.state}:${settledDiffCount}:${restored}`);
  const [mode, setMode] = useState<SidebarMode>('files');
  const changes = useWorkspaceChanges(job, {
    active,
    shown: mode === 'changes',
    missing: fileMissing ? selected : null,
  });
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
  const [view, setView] = useState<FileViewMode>('preview');
  const listId = useId();
  const [pathInput, setPathInput] = useState('');
  const [pathNotCopied, setPathNotCopied] = useState<string>();
  const paneRef = useRef<HTMLElement | null>(null);
  const previewRef = useRef<HTMLDivElement | null>(null);
  const focusPreview = useRef(false);
  const returnPath = useRef<string | null>(null);
  const focusList = useRef(false);

  const root = directories[''];
  // The pane is user-resizable, so its own width decides. Unmeasured (SSR, jsdom) counts as roomy.
  const narrow = paneWidth > 0 && paneWidth < TWO_PANE_MIN_WIDTH;
  // When narrow, the tree and the file take turns.
  const showTree = sidebarOpen && !(narrow && selected);

  function chooseFile(path: string) {
    returnPath.current = path;
    focusPreview.current = narrow;
    openFile(path);
  }

  // A typed path or a document link may name a folder, which only the tree can show.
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
      // A typed path can open a folder: keep keyboard focus in the visible list.
      else focusList.current = true;
    }
    if (showTree && focusList.current) {
      focusList.current = false;
      const panel = document.getElementById(`${listId}-panel-${mode}`);
      const row = Array.from(
        panel?.querySelectorAll<HTMLButtonElement>('[data-workspace-file]') ?? [],
      ).find((button) => button.dataset.workspaceFile === returnPath.current);
      (row ?? document.getElementById(`${listId}-tab-${mode}`))?.focus({ preventScroll: true });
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
  // A phone's page has its name in the bar, and the list fills it. Until a file is open there is no
  // more to say, except that the workspace cannot be read.
  const headed = useHeadShown(selected, sourceKey);
  const empty = workspaceIsEmpty(root, { directoryPath, selected, changes: changeCount });
  // With the tree hidden, the preview is all that replaces the empty state.
  const refreshEmpty = useRefreshFromEmpty(
    empty,
    reload,
    () => document.getElementById(`${listId}-tab-${mode}`) ?? previewRef.current,
  );

  return (
    <section
      ref={attachPane}
      aria-label={t('workspaceFiles.region')}
      className="flex h-full flex-col overflow-hidden bg-surface"
    >
      {headed ? (
        <FileHead
          path={selected}
          note={sourceKey}
          onBack={narrow && selected ? returnToList : undefined}
          onCopyFailed={setPathNotCopied}
        >
          {empty ? null : (
            <FileTreeToggle shown={showTree} onToggle={() => setSidebarOpen((open) => !open)} />
          )}
        </FileHead>
      ) : null}

      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!pathInput || !active) return;
          openPath(pathInput);
        }}
        className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-2"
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
          className="ui-input ui-input-code min-w-0 flex-1"
        />
        <button
          type="submit"
          disabled={!pathInput || !active}
          className="ui-focus-ring shrink-0 rounded-md px-3 py-1.5 text-xs font-medium text-secondary transition-colors hover:bg-surface-hover hover:text-foreground disabled:opacity-50 phone:text-[15px] [@media(pointer:coarse)]:min-h-11"
        >
          {t('workspaceFiles.openPath')}
        </button>
      </form>
      <VsCodeLink jobId={job.id} offered={vscode} />
      {pathNotCopied === selected ? <NotCopied className="shrink-0 px-3 py-1" /> : null}

      {empty ? (
        <WorkspaceFilesEmpty refreshing={root.loading} onRefresh={refreshEmpty} />
      ) : (
        <div className="flex min-h-0 flex-1">
          {showTree ? (
            <aside
              className={`flex shrink-0 flex-col bg-surface ${
                narrow ? 'w-full' : 'w-56 border-r border-border'
              }`}
            >
              <div className="flex shrink-0 items-center gap-2 border-b border-border px-2 py-1.5 text-[12px]">
                <SegmentedControl
                  kind="tab"
                  size="sm"
                  idPrefix={listId}
                  label={t('workspaceFiles.fileList')}
                  items={[
                    { value: 'files', label: t('workspaceFiles.allFiles') },
                    {
                      value: 'changes',
                      label: t('jobPage.changes'),
                      count: countLabel(changeCount, locale),
                    },
                  ]}
                  value={mode}
                  onChange={setMode}
                />
                <RefreshButton
                  label={t('workspaceFiles.refresh')}
                  onClick={reload}
                  className="ml-auto"
                />
              </div>
              {directoryPath && mode === 'files' ? (
                <div className="flex shrink-0 items-center gap-2 border-b border-border px-2 py-1.5 text-[12px]">
                  <button
                    type="button"
                    onClick={showRootDirectory}
                    className="shrink-0 rounded px-1 py-1 text-secondary hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
                  >
                    {t('workspaceFiles.root')}
                  </button>
                  <span title={directoryPath} className="min-w-0 truncate font-mono text-secondary">
                    {directoryPath}
                  </span>
                </div>
              ) : null}
              <div
                id={`${listId}-panel-files`}
                role="tabpanel"
                aria-labelledby={`${listId}-tab-files`}
                hidden={mode !== 'files'}
                className={`min-h-0 flex-1 p-1 ${SCROLL_AREA_BOTH}`}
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
                className={`min-h-0 flex-1 p-1 ${SCROLL_AREA_BOTH}`}
              >
                {mode === 'changes' ? (
                  <ChangedList
                    changes={changes}
                    details={job.diffFileDetails}
                    selected={selected}
                    onOpen={chooseFile}
                  />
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
            className={`min-w-0 flex-1 bg-surface ${SCROLL_AREA_BOTH} ${SCROLL_FOCUS} ${showTree && narrow ? 'hidden' : ''}`}
          >
            {fileLoading ? (
              <PaneMessage>{t('workspaceFiles.loadingFile')}</PaneMessage>
            ) : fileError && changes.missingDeleted ? (
              <PaneMessage>{t('workspaceFiles.deleted')}</PaneMessage>
            ) : fileError ? (
              <PaneMessage>
                <RetryNotice
                  layout="center"
                  message={fileError}
                  name={t('workspaceFiles.retryFile')}
                  onRetry={retryFile}
                />
              </PaneMessage>
            ) : !selected || !file ? (
              <PaneMessage>
                {directoryPath === null && root?.error ? (
                  <RetryNotice
                    layout="center"
                    message={root.error}
                    onRetry={() => retryDirectory('')}
                  />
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
                view={view}
                onView={setView}
                onOpenFile={openPath}
              />
            )}
          </div>
        </div>
      )}
    </section>
  );
}
