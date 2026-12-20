'use client';

import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { memo, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { ownerFailureMessage } from '../adapt/jobState';
import { toDiffFileDetails } from '../adapt/diff';
import type { AgentDiffFile, AgentJob } from '../types';
import { ChangedFilePreview } from '../workspace/ChangedFilePreview';
import { DiffFileFacts } from '../workspace/DiffFileFacts';
import { diffDisplay } from '../workspace/diffDisplay';
import { WorkspaceDownloadButton } from '../workspace/TemporaryWorkspace';
import { loadWorkspaceGit } from '../workspace/workspaceGitCache';
import { ReviewButton, WatchPullRequestButton } from './RunOutcome';

/** Rows drawn at once, as in the file preview: a lockfile's diff runs to tens of thousands. */
const MAX_DIFF_LINES = 4000;

const DIFF_LINE_CLASS = {
  hunk: 'bg-gray-50 dark:bg-gray-950 py-1 text-muted',
  ctx: 'text-gray-600 dark:text-gray-400',
  add: 'bg-emerald-50 dark:bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
  del: 'bg-red-50 dark:bg-red-500/10 text-red-700 dark:text-red-400',
} as const;

type GitView = 'preview' | 'diff' | 'review' | 'commits';

/** A conversation with a repository: its diff first, then the pull request and commits. */
const REPOSITORY_VIEWS: GitView[] = ['diff', 'review', 'commits'];
// Without a repository nothing goes to GitHub, so there is no pull request to
// review, and the changed files read better as files than as a diff.
const SCRATCH_VIEWS: GitView[] = ['preview', 'diff', 'commits'];

function DiffLinesView({ file }: { file: AgentDiffFile }) {
  const t = useT();
  const region = useRef<HTMLPreElement>(null);
  // Git's header lines are left out: what they said shows as labels above.
  const { lines, facts } = diffDisplay(file);
  // Rows the owner has asked to see, MAX_DIFF_LINES more at a time. Another
  // file, or a new diff of this one, starts again from its first rows.
  const [drawn, setDrawn] = useState({ file, rows: MAX_DIFF_LINES });
  const current = drawn.file === file;
  if (!current) setDrawn({ file, rows: MAX_DIFF_LINES });
  const shown = lines.slice(0, current ? drawn.rows : MAX_DIFF_LINES);
  const remaining = lines.length - shown.length;
  const rest = t(remaining === 1 ? 'gitPanel.showRest.one' : 'gitPanel.showRest.other', {
    count: remaining.toLocaleString(),
  });
  return (
    <>
      <DiffFileFacts facts={facts} empty={!lines.length} />
      {lines.length ? (
        <pre
          ref={region}
          tabIndex={0}
          role="region"
          aria-label={t('gitPanel.diffFor', { path: file.path })}
          className="ui-focus-ring max-h-[34rem] overflow-auto font-mono text-xs leading-relaxed"
        >
          <code>
            {shown.map((line, index) => (
              <span key={index} className={`block min-w-max px-4 ${DIFF_LINE_CLASS[line.marker]}`}>
                {line.text || ' '}
              </span>
            ))}
          </code>
        </pre>
      ) : null}
      {remaining > 0 ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3 text-[11px] text-muted">
          <p>
            {t('gitPanel.diffLimited', {
              shown: shown.length.toLocaleString(),
              total: lines.length.toLocaleString(),
            })}
          </p>
          <button
            type="button"
            onClick={() => {
              // The last rows take this button away; the reader stays in the diff.
              if (remaining <= MAX_DIFF_LINES) region.current?.focus({ preventScroll: true });
              setDrawn({ file, rows: shown.length + MAX_DIFF_LINES });
            }}
            className="ui-focus-ring rounded-md border border-gray-200 dark:border-white/10 px-2.5 py-1 text-xs text-gray-500 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-white/5"
          >
            {remaining > MAX_DIFF_LINES
              ? t('gitPanel.showMore', { count: MAX_DIFF_LINES.toLocaleString() })
              : rest}
          </button>
        </div>
      ) : null}
    </>
  );
}

// The selected file's lines, drawn again only when another file or diff is
// shown, or more of it is asked for — not for a refresh, a view switch, or the
// page around the panel.
const DiffLines = memo(DiffLinesView);

/**
 * What the changes belong to: a repository and its branch, or a temporary
 * workspace, which is on no branch anyone pushes and offers its download.
 */
function GitHeading({
  job,
  live,
}: {
  job: Pick<AgentJob, 'id' | 'repo' | 'branch'>;
  live: AgentGitWorkspaceApi | null;
}) {
  const t = useT();
  if (isTemporaryWorkspace(job.repo)) {
    return (
      <>
        <div className="min-w-0 flex-1 basis-60">
          <p className="truncate text-sm font-medium text-gray-800 dark:text-gray-200">
            {t('temporaryWorkspace.name')}
          </p>
          <p className="mt-0.5 text-xs leading-5 text-muted">{t('gitPanel.scratchFiles')}</p>
        </div>
        <WorkspaceDownloadButton jobId={job.id} />
      </>
    );
  }
  return (
    <div className="min-w-0">
      <p className="truncate text-sm font-medium text-gray-800 dark:text-gray-200">{job.repo}</p>
      <p className="truncate font-mono text-xs text-muted">
        {live?.available ? live.branch || 'detached HEAD' : job.branch}
      </p>
    </div>
  );
}

/**
 * The changed files beside what is shown of the selected one: a list when the
 * panel is wide, a selector above it when narrow.
 */
function ChangedFiles({
  files,
  selected,
  label,
  onSelect,
  children,
}: {
  files: AgentDiffFile[];
  selected: AgentDiffFile;
  /** How many files changed, in words. */
  label: string;
  onSelect: (path: string) => void;
  children: (file: AgentDiffFile) => ReactNode;
}) {
  const t = useT();
  return (
    <section className="agent-git-diff overflow-hidden rounded-xl border border-gray-200 dark:border-white/10">
      <div className="agent-git-file-list border-b border-gray-200 dark:border-white/10 bg-gray-50/60 dark:bg-gray-900/60">
        <div className="flex items-center px-3 py-2.5 text-xs text-gray-500 dark:text-gray-400">
          <span>{label}</span>
          <span className="ml-auto font-mono">{t('jobPage.changes')}</span>
        </div>
        <div className="max-h-[34rem] overflow-auto border-t border-gray-200 dark:border-white/10">
          {files.map((file) => (
            <button
              key={file.path}
              type="button"
              onClick={() => onSelect(file.path)}
              aria-pressed={selected.path === file.path}
              title={file.path}
              className={`ui-focus-ring flex w-full items-center gap-3 border-b border-gray-100 dark:border-white/5 px-3 py-2.5 text-left text-xs last:border-b-0 ${
                selected.path === file.path
                  ? 'bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-50'
                  : 'text-gray-600 dark:text-gray-400 hover:bg-white dark:hover:bg-white/10'
              }`}
            >
              <span className="min-w-0 flex-1 truncate font-mono">{file.path}</span>
              <span className="shrink-0 font-mono">
                <span className="text-emerald-600 dark:text-emerald-400">+{file.add}</span>{' '}
                <span className="text-red-500 dark:text-red-400">−{file.del}</span>
              </span>
            </button>
          ))}
        </div>
      </div>
      <div className="min-w-0 bg-white dark:bg-gray-900">
        <label className="agent-git-file-picker border-b border-border bg-surface-muted px-3 py-2 text-xs text-muted">
          <span>{label}</span>
          <Select
            aria-label={t('gitPanel.changedFile')}
            value={selected.path}
            onValueChange={onSelect}
            className="ui-input mt-1 block w-full min-w-0 py-2 font-mono text-xs"
            options={files.map((file) => ({
              value: file.path,
              label: `${file.path} (+${file.add} −${file.del})`,
            }))}
          />
        </label>
        <div className="agent-git-selected-path border-b border-gray-100 dark:border-white/5 px-4 py-2.5 font-mono text-xs text-gray-600 dark:text-gray-400">
          {selected.path}
        </div>
        {children(selected)}
      </div>
    </section>
  );
}

export function GitPanel({
  job,
  active,
  onReview,
  onWatchPr,
  onOpenFile,
}: {
  job: Pick<
    AgentJob,
    | 'id'
    | 'threadId'
    | 'sandboxId'
    | 'repo'
    | 'branch'
    | 'baseRef'
    | 'baseSha'
    | 'prUrl'
    | 'diffFileDetails'
    | 'workspaceGitChanges'
    | 'workspaceGitRevision'
    | 'workspaceGitMetadataPending'
    | 'workspaceGitAvailable'
  >;
  active: boolean;
  onReview?: () => void;
  onWatchPr?: () => void;
  /** Open a workspace file a previewed document links to. */
  onOpenFile?: (path: string) => void;
}) {
  const t = useT();
  const views = isTemporaryWorkspace(job.repo) ? SCRATCH_VIEWS : REPOSITORY_VIEWS;
  const [view, setView] = useState<GitView>(views[0]);
  const gitId = useId();
  const [live, setLive] = useState<AgentGitWorkspaceApi | null>(null);
  const [loading, setLoading] = useState(true);
  // Translated as it is shown, so the read below needs no `t`: a change of
  // language re-renders the panel and does not read the workspace again.
  const [error, setError] = useState<Message | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const appliedRefresh = useRef(0);
  const gitTarget = useMemo(
    () => ({
      id: job.id,
      sandboxId: job.sandboxId,
      threadId: job.threadId,
      workspaceGitRevision: job.workspaceGitRevision,
    }),
    [job.id, job.sandboxId, job.threadId, job.workspaceGitRevision],
  );
  useEffect(() => {
    if (!active || job.workspaceGitMetadataPending) return undefined;
    if (job.workspaceGitAvailable === false) {
      setLive({
        available: false,
        revision: job.workspaceGitRevision,
        branch: job.branch,
        changes: job.workspaceGitChanges ?? [],
        change_count: job.workspaceGitChanges?.length ?? 0,
        patch: '',
        commits: [],
      });
      setLoading(false);
      setError(null);
      return undefined;
    }
    let cancelled = false;
    const refresh = refreshKey > appliedRefresh.current;
    if (refresh) appliedRefresh.current = refreshKey;
    setLoading(true);
    setError(null);
    loadWorkspaceGit(gitTarget, { refresh })
      .then((result) => {
        if (!cancelled) setLive(result);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setLive(null);
          setError(failure(cause, 'gitPanel.loadFailed'));
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    active,
    gitTarget,
    job.branch,
    job.workspaceGitAvailable,
    job.workspaceGitChanges,
    job.workspaceGitMetadataPending,
    job.workspaceGitRevision,
    refreshKey,
  ]);

  const files = useMemo(
    () => (live?.available ? toDiffFileDetails(live.patch) : (job.diffFileDetails ?? [])),
    [job.diffFileDetails, live],
  );
  const [selectedPath, setSelectedPath] = useState(files[0]?.path ?? '');
  const selected = files.find((file) => file.path === selectedPath) ?? files[0];
  const stat = useMemo(
    () =>
      files.reduce((total, file) => ({ add: total.add + file.add, del: total.del + file.del }), {
        add: 0,
        del: 0,
      }),
    [files],
  );

  const changedFiles = t(files.length === 1 ? 'gitPanel.files.one' : 'gitPanel.files.other', {
    count: files.length,
  });

  useEffect(() => {
    if (files.length && !files.some((file) => file.path === selectedPath)) {
      setSelectedPath(files[0].path);
    }
  }, [files, selectedPath]);

  return (
    <div className="agent-git-workspace min-w-0 space-y-4" aria-label={t('gitPanel.region')}>
      <header className="flex flex-wrap items-center gap-3 border-b border-gray-200 dark:border-white/10 pb-3">
        <GitHeading job={job} live={live} />
        {/* Silent while the workspace is still answering: a badge that appears
            only to vanish reads as a fault. The Refresh button carries the wait. */}
        {error || (!loading && !live?.available) ? (
          <span className="rounded bg-gray-100 dark:bg-white/5 px-2 py-1 text-[11px] text-gray-500 dark:text-gray-400">
            {t('gitPanel.unavailable')}
          </span>
        ) : null}
        <button
          type="button"
          onClick={() => setRefreshKey((value) => value + 1)}
          disabled={loading}
          className="ml-auto rounded-md border border-gray-200 dark:border-white/10 px-2.5 py-1 text-xs text-gray-500 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-white/5 disabled:opacity-50"
        >
          {t(loading ? 'gitPanel.refreshing' : 'gitPanel.refresh')}
        </button>
      </header>

      <div
        className="flex items-center gap-5 border-b border-gray-200 dark:border-white/10"
        role="tablist"
        aria-label={t('gitPanel.views')}
      >
        {views.map((item, index) => (
          <button
            key={item}
            type="button"
            role="tab"
            id={`${gitId}-tab-${item}`}
            aria-controls={`${gitId}-panel-${item}`}
            aria-selected={view === item}
            tabIndex={view === item ? 0 : -1}
            onClick={() => setView(item)}
            onKeyDown={(event) => {
              const next =
                event.key === 'ArrowRight'
                  ? (index + 1) % views.length
                  : event.key === 'ArrowLeft'
                    ? (index + views.length - 1) % views.length
                    : event.key === 'Home'
                      ? 0
                      : event.key === 'End'
                        ? views.length - 1
                        : null;
              if (next === null) return;
              event.preventDefault();
              setView(views[next]);
              document.getElementById(`${gitId}-tab-${views[next]}`)?.focus();
            }}
            className={`ui-tab min-h-9 px-2 py-2 text-xs font-medium capitalize ${
              view === item
                ? 'border-gray-900 dark:border-gray-100 text-gray-900 dark:text-gray-50'
                : 'border-transparent text-muted hover:text-gray-700 dark:hover:text-gray-200'
            }`}
          >
            {t(`gitPanel.view.${item}`)}
          </button>
        ))}
        {view === 'diff' && files.length ? (
          <span className="ml-auto pb-2 font-mono text-[11px]">
            <span className="text-emerald-600 dark:text-emerald-400">+{stat.add}</span>{' '}
            <span className="text-red-500 dark:text-red-400">−{stat.del}</span>
          </span>
        ) : null}
      </div>

      {error ? (
        <p className="text-xs text-red-600 dark:text-red-400">
          {ownerFailureMessage(say(t, error))}
        </p>
      ) : null}

      <div id={`${gitId}-panel-${view}`} role="tabpanel" aria-labelledby={`${gitId}-tab-${view}`}>
        {view === 'review' ? (
          <section className="space-y-4 rounded-xl border border-gray-200 dark:border-white/10 p-5">
            <div className="flex items-center gap-3">
              <div>
                <p className="text-sm font-medium text-gray-800 dark:text-gray-200">
                  {changedFiles}
                </p>
                <p className="mt-1 text-xs text-muted">
                  {t('gitPanel.comparedWith', {
                    base: job.baseRef || job.baseSha || t('gitPanel.pinnedBase'),
                  })}
                </p>
              </div>
              <p className="ml-auto font-mono text-xs">
                <span className="text-emerald-600 dark:text-emerald-400">+{stat.add}</span>{' '}
                <span className="text-red-500 dark:text-red-400">−{stat.del}</span>
              </p>
            </div>
            {files.length ? (
              <ul className="divide-y divide-gray-100 dark:divide-white/5 border-y border-gray-100 dark:border-white/5">
                {files.map((file) => (
                  <li key={file.path} className="flex gap-3 py-2.5 font-mono text-xs">
                    <span className="min-w-0 flex-1 truncate text-gray-600 dark:text-gray-400">
                      {file.path}
                    </span>
                    <span className="text-emerald-600 dark:text-emerald-400">+{file.add}</span>
                    <span className="text-red-500 dark:text-red-400">−{file.del}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {job.prUrl ? (
              <div className="flex flex-wrap items-center gap-3">
                <a
                  href={job.prUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex rounded-md bg-gray-900 dark:bg-gray-100 px-3 py-1.5 text-xs font-medium text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-white"
                >
                  {t('turnResults.pullRequest')}
                </a>
                <ReviewButton onReview={onReview} />
                <WatchPullRequestButton onWatchPr={onWatchPr} />
              </div>
            ) : (
              <p className="text-xs text-muted">{t('gitPanel.noPullRequest')}</p>
            )}
          </section>
        ) : view === 'commits' ? (
          <section className="overflow-hidden rounded-xl border border-gray-200 dark:border-white/10">
            {live?.available && live.commits.length ? (
              <ul className="divide-y divide-gray-100 dark:divide-white/5">
                {live.commits.map((commit) => (
                  <li key={commit.sha} className="px-4 py-3">
                    <div className="flex items-start gap-3">
                      <span className="font-mono text-xs text-muted">{commit.short_sha}</span>
                      <div className="min-w-0">
                        <p className="truncate text-sm text-gray-700 dark:text-gray-300">
                          {commit.subject}
                        </p>
                        <p className="mt-1 text-[11px] text-muted">
                          {commit.author} · {commit.authored_at}
                        </p>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="px-5 py-12 text-center text-sm text-muted">{t('gitPanel.noCommits')}</p>
            )}
          </section>
        ) : files.length ? (
          <ChangedFiles
            files={files}
            selected={selected}
            label={changedFiles}
            onSelect={setSelectedPath}
          >
            {(file) =>
              view === 'preview' ? (
                <ChangedFilePreview
                  jobId={job.id}
                  file={file}
                  active={active}
                  version={`${refreshKey}:${live?.revision ?? job.workspaceGitRevision ?? ''}`}
                  onOpenFile={onOpenFile}
                  onShowDiff={() => setView('diff')}
                />
              ) : (
                <DiffLines file={file} />
              )
            }
          </ChangedFiles>
        ) : (
          <div className="rounded-xl border border-dashed border-gray-200 dark:border-white/10 px-5 py-12 text-center text-sm text-muted">
            {t('gitPanel.noChanges')}
          </div>
        )}
      </div>
    </div>
  );
}
