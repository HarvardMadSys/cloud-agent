'use client';

import { useLocale, useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { ShowMore } from '@/components/ui/ShowMore';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { onDemand, useLoadWhen, type Waiting } from '@/lib/onDemand';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { memo, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { AgentDiffFile, AgentJob } from '../types';
import { DiffFileFacts } from '../workspace/DiffFileFacts';
import { useChangeCount, type ShownChangeCount } from '../workspace/changeCount';
import { diffDisplay } from '../workspace/diffDisplay';
import { changedPicture, DiffImages } from '../workspace/DiffImages';
import { WorkspaceDownloadButton } from '../workspace/TemporaryWorkspace';
import { knownTooLarge, loadWorkspaceGit } from '../workspace/workspaceGitCache';
import { fullViewFiles } from '../workspace/workspaceGitMetadata';
import { ChangedFilesStack, LineCounts } from './ChangedFilesStack';
import {
  GitReadChip,
  GitReadNotice,
  NoChanges,
  gitReadFailure,
  type GitRead,
  type GitReadFailure,
} from './GitReadState';
import { ReviewButton, WatchPullRequestButton } from './RunOutcome';
import { CommitByline } from './CommitByline';
import { DIFF_LINE } from '@/components/features/agents/changeInks';

/** Rows drawn at once: a lockfile's diff runs to tens of thousands. */
const MAX_DIFF_LINES = 4000;

type GitView = 'preview' | 'diff' | 'review' | 'commits';

const REPOSITORY_VIEWS: GitView[] = ['diff', 'review', 'commits'];
// Without a repository there is no pull request to review.
const SCRATCH_VIEWS: GitView[] = ['preview', 'diff', 'commits'];

/** About how tall a file's diff is drawn. */
const diffHeight = (file: AgentDiffFile, pictures: boolean) => {
  const lines = Math.min(file.lines.length, MAX_DIFF_LINES) * 1.22;
  return `${(lines + (pictures && changedPicture(file) ? 19.5 : 0)).toFixed(2)}rem`;
};
const PREVIEW_HEIGHT = 'min(28rem, 60vh)';

function PreviewWaiting({ failed, retry }: Waiting) {
  const t = useT();
  return (
    <div style={{ height: PREVIEW_HEIGHT }}>
      {failed ? (
        <RetryNotice message={t('common.partFailed')} onRetry={retry} className="p-4 text-sm" />
      ) : (
        <LoadingLine className="p-4 text-sm">{t('workspaceFiles.loadingFile')}</LoadingLine>
      )}
    </div>
  );
}

// Brings all that Files can draw, and only a task without a repository opens it here.
const ChangedFilePreview = onDemand(
  () => import('../workspace/ChangedFilePreview').then((module) => module.ChangedFilePreview),
  (_, waiting) => <PreviewWaiting {...waiting} />,
);

/** What to read the pictures of a diff from. A diff kept without its workspace has no task. */
function pictureSource(
  job: Pick<AgentJob, 'id' | 'workspaceGitRevision'>,
  live: AgentGitWorkspaceApi | null,
  refreshKey: number,
): { jobId: string | null; version: string } {
  return {
    jobId: live?.available ? job.id : null,
    version: `${refreshKey}:${live?.revision ?? job.workspaceGitRevision ?? ''}`,
  };
}

function DiffLinesView({
  file,
  jobId,
  version,
}: {
  file: AgentDiffFile;
  /** The task whose workspace holds the file, or null for a diff kept without its workspace. */
  jobId: string | null;
  version: string;
}) {
  const { locale, t } = useLocale();
  const lang = LOCALE_HTML_LANG[locale];
  const region = useRef<HTMLPreElement>(null);
  const { lines, facts } = diffDisplay(file);
  const picture = jobId === null ? null : changedPicture(file);
  // Rows the owner has asked to see. A new diff of the file starts again from its first rows.
  const [drawn, setDrawn] = useState({ file, rows: MAX_DIFF_LINES });
  const current = drawn.file === file;
  if (!current) setDrawn({ file, rows: MAX_DIFF_LINES });
  const shown = lines.slice(0, current ? drawn.rows : MAX_DIFF_LINES);
  const remaining = lines.length - shown.length;
  const rest = t(remaining === 1 ? 'gitPanel.showRest.one' : 'gitPanel.showRest.other', {
    count: remaining.toLocaleString(lang),
  });
  return (
    <>
      <DiffFileFacts facts={facts} empty={!lines.length && !picture} />
      {picture && jobId !== null ? (
        <DiffImages jobId={jobId} picture={picture} version={version} />
      ) : null}
      {lines.length ? (
        <pre
          ref={region}
          tabIndex={0}
          role="region"
          aria-label={t('gitPanel.diffFor', { path: file.path })}
          className="ui-focus-ring overflow-x-auto font-mono text-xs leading-relaxed"
        >
          <code>
            {shown.map((line, index) => (
              <span
                key={index}
                className={`block min-w-max px-4 ${line.marker === 'hunk' ? 'py-1' : ''} ${DIFF_LINE[line.marker]}`}
              >
                {line.text || ' '}
              </span>
            ))}
          </code>
        </pre>
      ) : null}
      {remaining > 0 ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3 text-[12px] text-secondary">
          <p>
            {t('gitPanel.diffLimited', {
              shown: shown.length.toLocaleString(lang),
              total: lines.length.toLocaleString(lang),
            })}
          </p>
          <ShowMore
            look="button"
            onClick={() => {
              // The last rows take this button away; the reader stays in the diff.
              if (remaining <= MAX_DIFF_LINES) region.current?.focus({ preventScroll: true });
              setDrawn({ file, rows: shown.length + MAX_DIFF_LINES });
            }}
            className="ui-button-compact"
          >
            {remaining > MAX_DIFF_LINES
              ? t('gitPanel.showMore', { count: MAX_DIFF_LINES.toLocaleString(lang) })
              : rest}
          </ShowMore>
        </div>
      ) : null}
    </>
  );
}

// Drawn again only when its diff changes or more of it is asked for.
const DiffLines = memo(DiffLinesView);

/**
 * What the changes belong to: a repository and its branch, or a temporary workspace, which offers
 * its download.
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
        <div className="flex min-w-0 flex-1 items-center gap-1">
          <p className="truncate text-sm font-medium text-gray-800 dark:text-gray-200">
            {t('temporaryWorkspace.name')}
          </p>
          <About name={t('temporaryWorkspace.name')}>
            <p>{t('gitPanel.scratchFiles')}</p>
            {/* The host's Git leaves these out, as a repository's .gitignore would. */}
            <p>{t('gitPanel.scratchIgnored')}</p>
          </About>
        </div>
        <WorkspaceDownloadButton jobId={job.id} />
      </>
    );
  }
  return (
    <div className="min-w-0">
      <p className="truncate text-sm font-medium text-gray-800 dark:text-gray-200">{job.repo}</p>
      <p className="truncate font-mono text-xs text-secondary">
        {live?.available ? live.branch || 'detached HEAD' : job.branch}
      </p>
    </div>
  );
}

/** The number of files the panel lists or, while it has read none, what the page's badge says. */
function useFileCount(
  files: AgentDiffFile[],
  {
    live,
    loading,
    changeCount = 'jobPage.changesUncounted',
  }: Pick<GitRead, 'live' | 'loading'> & { changeCount?: ShownChangeCount },
): string {
  const t = useT();
  const count = live?.available || files.length ? files.length : changeCount;
  const { title } = useChangeCount(typeof count === 'number' ? count : 0);
  if (typeof count === 'number') return title;
  return t(loading ? 'jobPage.countingChanges' : count);
}

export function GitPanel({
  job,
  changeCount,
  active,
  onReview,
  onWatchPr,
  onOpenFile,
  onShowFiles,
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
    | 'workspaceGitTooLarge'
  >;
  /** The changed files as the page counts them. */
  changeCount?: ShownChangeCount;
  active: boolean;
  onReview?: () => void;
  onWatchPr?: () => void;
  onOpenFile?: (path: string) => void;
  /** Open the Files tab, where a change too large to show here is listed. */
  onShowFiles?: () => void;
}) {
  const t = useT();
  const views = isTemporaryWorkspace(job.repo) ? SCRATCH_VIEWS : REPOSITORY_VIEWS;
  useLoadWhen(views === SCRATCH_VIEWS, ChangedFilePreview);
  const [view, setView] = useState<GitView>(views[0]);
  const gitId = useId();
  const [live, setLive] = useState<AgentGitWorkspaceApi | null>(null);
  // What the status read already says of the full one is there from the first frame.
  const [loading, setLoading] = useState(() => !knownTooLarge(job));
  // Translated as it is shown, so a change of language does not read the workspace again.
  const [error, setError] = useState<GitReadFailure | null>(() =>
    knownTooLarge(job) ? 'too-large' : null,
  );
  const [refreshKey, setRefreshKey] = useState(0);
  const appliedRefresh = useRef(0);
  const gitTarget = useMemo(
    () => ({
      id: job.id,
      sandboxId: job.sandboxId,
      threadId: job.threadId,
      workspaceGitRevision: job.workspaceGitRevision,
      workspaceGitTooLarge: job.workspaceGitTooLarge,
    }),
    [job.id, job.sandboxId, job.threadId, job.workspaceGitRevision, job.workspaceGitTooLarge],
  );
  useEffect(() => {
    if (!active || job.workspaceGitMetadataPending) return undefined;
    const refresh = refreshKey > appliedRefresh.current;
    if (refresh) appliedRefresh.current = refreshKey;
    if (!refresh && job.workspaceGitAvailable === false) {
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
    if (!refresh && knownTooLarge(gitTarget)) {
      setLive(null);
      setLoading(false);
      setError('too-large');
      return undefined;
    }
    setLoading(true);
    setError(null);
    loadWorkspaceGit(gitTarget, { refresh })
      .then((result) => {
        if (!cancelled) setLive(result);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setLive(null);
          setError(gitReadFailure(cause));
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
    () => (live?.available ? fullViewFiles(live) : (job.diffFileDetails ?? [])),
    [job.diffFileDetails, live],
  );
  // The file the stack brings into view next.
  const [reveal, setReveal] = useState<{ path: string } | null>(null);
  const stat = useMemo(
    () =>
      files.reduce((total, file) => ({ add: total.add + file.add, del: total.del + file.del }), {
        add: 0,
        del: 0,
      }),
    [files],
  );

  const source = pictureSource(job, live, refreshKey);
  const read = { live, loading, failure: error };
  const changedFiles = useFileCount(files, { live, loading, changeCount });

  return (
    <div className="agent-git-workspace min-w-0 space-y-4" aria-label={t('gitPanel.region')}>
      <header className="flex flex-wrap items-center gap-3">
        <GitHeading job={job} live={live} />
        <GitReadChip read={read} />
        <button
          type="button"
          onClick={() => setRefreshKey((value) => value + 1)}
          disabled={loading}
          className="ui-focus-ring ml-auto min-h-8 rounded-md px-2.5 text-xs font-medium text-secondary transition-colors hover:bg-surface-hover hover:text-foreground disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
        >
          {t(loading ? 'gitPanel.refreshing' : 'gitPanel.refresh')}
        </button>
      </header>

      <div className="flex items-center gap-1">
        <SegmentedControl
          kind="tab"
          size="sm"
          idPrefix={gitId}
          onePanel
          label={t('gitPanel.views')}
          items={views.map((item) => ({ value: item, label: t(`gitPanel.view.${item}`) }))}
          value={view}
          onChange={setView}
          className="[&_button]:capitalize"
        />
        {view === 'diff' && files.length ? (
          <LineCounts of={stat} className="ml-auto pr-1 text-[12px]" />
        ) : null}
      </div>

      <GitReadNotice
        failure={error}
        scratch={isTemporaryWorkspace(job.repo)}
        onShowFiles={onShowFiles}
      />

      <div id={`${gitId}-panel`} role="tabpanel" aria-labelledby={`${gitId}-tab-${view}`}>
        {view === 'review' ? (
          <section className="space-y-4 rounded-xl border border-gray-200 dark:border-white/10 p-5">
            <div className="flex items-center gap-3">
              <div>
                <p className="text-sm font-medium text-gray-800 dark:text-gray-200">
                  {changedFiles}
                </p>
                <p className="mt-1 text-xs text-secondary">
                  {t('gitPanel.comparedWith', {
                    base: job.baseRef || job.baseSha || t('gitPanel.pinnedBase'),
                  })}
                </p>
              </div>
              <LineCounts of={stat} className="ml-auto text-xs" />
            </div>
            {files.length ? (
              <ul className="divide-y divide-gray-100 dark:divide-white/5 border-y border-gray-100 dark:border-white/5">
                {files.map((file) => (
                  <li key={file.path} className="flex gap-3 py-2.5 font-mono text-xs">
                    <span className="min-w-0 flex-1 truncate text-gray-600 dark:text-gray-400">
                      {file.path}
                    </span>
                    <LineCounts of={file} />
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
                  className="ui-button ui-button-secondary text-[13px]"
                >
                  {t('turnResults.pullRequest')}
                </a>
                <ReviewButton onReview={onReview} />
                <WatchPullRequestButton onWatchPr={onWatchPr} />
              </div>
            ) : (
              <p className="text-xs text-secondary">{t('gitPanel.noPullRequest')}</p>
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
                        <p className="mt-1 text-[12px] text-secondary">
                          <CommitByline commit={commit} />
                        </p>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="px-5 py-12 text-center text-sm text-secondary">
                {t('gitPanel.noCommits')}
              </p>
            )}
          </section>
        ) : files.length ? (
          <ChangedFilesStack
            files={files}
            label={changedFiles}
            reveal={reveal}
            onReveal={(path) => setReveal({ path })}
            height={(file) =>
              view === 'preview' ? PREVIEW_HEIGHT : diffHeight(file, source.jobId !== null)
            }
          >
            {(file) =>
              view === 'preview' ? (
                <ChangedFilePreview
                  jobId={job.id}
                  file={file}
                  active={active}
                  version={source.version}
                  onOpenFile={onOpenFile}
                  onShowDiff={() => {
                    setView('diff');
                    setReveal({ path: file.path });
                  }}
                />
              ) : (
                <DiffLines file={file} {...source} />
              )
            }
          </ChangedFilesStack>
        ) : (
          <NoChanges read={read} />
        )}
      </div>
    </div>
  );
}
