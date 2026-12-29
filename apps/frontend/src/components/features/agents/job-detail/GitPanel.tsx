'use client';

import { useLocale, useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { ShowMore } from '@/components/ui/ShowMore';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { useLoadWhen } from '@/lib/onDemand';
import { isNamedProject, isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { memo, useEffect, useId, useMemo, useRef, useState } from 'react';
import { projectLabel, projectTitle } from '../sidebar/conversations';
import type { AgentDiffFile, AgentJob, AgentWorkspacePullRequest } from '../types';
import {
  filterGitWorkspaceByMount,
  gitRepoPills,
  GitRepoFilterBar,
  type GitRepoPill,
} from './GitRepoFilterBar';
import { DeferredChangedFilePreview } from '../workspace/DeferredChangedFilePreview';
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
import { LeftOutChanges } from './LeftOutChanges';
import { DIFF_LINE } from '@/components/features/agents/changeInks';
import { buttonClass } from '@/components/ui/Button';

/** Rows drawn at once: a lockfile's diff runs to tens of thousands. */
const MAX_DIFF_LINES = 4000;

type GitView = 'preview' | 'diff' | 'review' | 'commits';

const REPOSITORY_VIEWS: GitView[] = ['diff', 'review', 'commits'];
// Without a repository there is no pull request to review.
const SCRATCH_VIEWS: GitView[] = ['preview', 'diff', 'commits'];

/** About how tall a file's diff is drawn: its labels, its pictures and its lines. */
const diffHeight = (file: AgentDiffFile, pictures: boolean) => {
  const { lines, facts } = diffDisplay(file);
  const shown = lines.slice(0, MAX_DIFF_LINES);
  const rows = shown.length * 1.22 + shown.filter(({ marker }) => marker === 'hunk').length * 0.5;
  const labels = facts.length || !lines.length ? 2.4 : 0;
  return `${(labels + (pictures && changedPicture(file) ? 19.5 : 0) + rows).toFixed(2)}rem`;
};
const PREVIEW_HEIGHT = 'min(28rem, 60vh)';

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

const DiffLines = memo(DiffLinesView);

function GitHeading({
  job,
  live,
}: {
  job: Pick<AgentJob, 'id' | 'repo' | 'branch'> &
    Partial<Pick<AgentJob, 'projectName' | 'repositories'>>;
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
            <p>{t('gitPanel.scratchIgnored')}</p>
          </About>
        </div>
        <WorkspaceDownloadButton jobId={job.id} />
      </>
    );
  }
  const heading = isNamedProject(job.repo) ? projectLabel(job.repo, t, job.projectName) : job.repo;
  const tooltip = isNamedProject(job.repo)
    ? projectTitle(job.repo, t, job.projectName, job.repositories)
    : job.repo;
  return (
    <div className="min-w-0">
      <p title={tooltip} className="truncate text-sm font-medium text-gray-800 dark:text-gray-200">
        {heading}
      </p>
      <p className="truncate font-mono text-xs text-secondary">
        {live?.available ? live.branch || 'detached HEAD' : job.branch}
      </p>
    </div>
  );
}

function useFileCount(
  files: AgentDiffFile[],
  {
    live,
    loading,
    changeCount = 'jobPage.changesUncounted',
  }: Pick<GitRead, 'live' | 'loading'> & { changeCount?: ShownChangeCount },
): string {
  const t = useT();
  const listed = files.length + (live?.left_out?.length ?? 0);
  const count = live?.available || files.length ? listed : changeCount;
  const { title } = useChangeCount(typeof count === 'number' ? count : 0);
  if (typeof count === 'number') return title;
  return t(loading ? 'jobPage.countingChanges' : count);
}

function resolveActiveMount(selected: string | null, pills: GitRepoPill[]): string | null {
  return selected && pills.some((pill) => pill.mountPath === selected) ? selected : null;
}

function GitReviewPullRequests({
  prUrl,
  workspacePrUrl,
  workspacePullRequests,
  onReview,
  onWatchPr,
}: {
  prUrl?: string;
  workspacePrUrl?: string;
  workspacePullRequests?: AgentWorkspacePullRequest[];
  onReview?: () => void;
  onWatchPr?: () => void;
}) {
  const t = useT();
  const prs = workspacePullRequests ?? [];
  if (prs.length > 1) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        {prs.map((pr) => (
          <a
            key={`${pr.repo}#${pr.number}`}
            href={pr.url}
            target="_blank"
            rel="noopener noreferrer"
            className={buttonClass('secondary', 'sm')}
          >
            {t('outcome.openPrFor', { repo: pr.repo, number: pr.number })}
          </a>
        ))}
        <ReviewButton onReview={onReview} />
        <WatchPullRequestButton onWatchPr={onWatchPr} />
      </div>
    );
  }
  const primary = prUrl ?? workspacePrUrl ?? prs[0]?.url;
  if (!primary) {
    return <p className="text-xs text-secondary">{t('gitPanel.noPullRequest')}</p>;
  }
  return (
    <div className="flex flex-wrap items-center gap-3">
      <a
        href={primary}
        target="_blank"
        rel="noopener noreferrer"
        className={buttonClass('secondary', 'sm')}
      >
        {t('turnResults.pullRequest')}
      </a>
      <ReviewButton onReview={onReview} />
      <WatchPullRequestButton onWatchPr={onWatchPr} />
    </div>
  );
}

function GitCommitsSection({ live }: { live: AgentGitWorkspaceApi | null }) {
  const t = useT();
  return (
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
        <p className="px-5 py-12 text-center text-sm text-secondary">{t('gitPanel.noCommits')}</p>
      )}
    </section>
  );
}

function GitReviewSection({
  changedFiles,
  baseLabel,
  stat,
  files,
  job,
  onReview,
  onWatchPr,
}: {
  changedFiles: string;
  baseLabel: string;
  stat: { add: number; del: number };
  files: AgentDiffFile[];
  job: Pick<AgentJob, 'prUrl'> &
    Partial<Pick<AgentJob, 'workspacePrUrl' | 'workspacePullRequests'>>;
  onReview?: () => void;
  onWatchPr?: () => void;
}) {
  const t = useT();
  return (
    <section className="space-y-4 rounded-xl border border-gray-200 dark:border-white/10 p-5">
      <div className="flex items-center gap-3">
        <div>
          <p className="text-sm font-medium text-gray-800 dark:text-gray-200">{changedFiles}</p>
          <p className="mt-1 text-xs text-secondary">
            {t('gitPanel.comparedWith', { base: baseLabel })}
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
      <GitReviewPullRequests
        prUrl={job.prUrl}
        workspacePrUrl={job.workspacePrUrl}
        workspacePullRequests={job.workspacePullRequests}
        onReview={onReview}
        onWatchPr={onWatchPr}
      />
    </section>
  );
}

type GitPanelJob = Pick<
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
> &
  Partial<
    Pick<
      AgentJob,
      'projectId' | 'projectName' | 'repositories' | 'workspacePullRequests' | 'workspacePrUrl'
    >
  >;

function useWorkspaceGitRead(job: GitPanelJob, active: boolean) {
  const [live, setLive] = useState<AgentGitWorkspaceApi | null>(null);
  const [loading, setLoading] = useState(() => !knownTooLarge(job));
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
        revision: job.workspaceGitRevision ?? null,
        branch: job.branch,
        changes: job.workspaceGitChanges ?? [],
        change_count: job.workspaceGitChanges?.length ?? 0,
        patch: '',
        commits: [],
        left_out: [],
      });
      setLoading(false);
      setError(null);
      return undefined;
    }
    if (!refresh && knownTooLarge(gitTarget)) {
      setLive(null);
      setLoading(false);
      setError('too-large');
      return undefined;
    }
    let cancelled = false;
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

  return {
    live,
    loading,
    error,
    refreshKey,
    triggerRefresh: () => {
      if (!loading) setRefreshKey((value) => value + 1);
    },
  };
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
  job: GitPanelJob;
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
  const scratch = isTemporaryWorkspace(job.repo);
  const views = scratch ? SCRATCH_VIEWS : REPOSITORY_VIEWS;
  useLoadWhen(scratch, DeferredChangedFilePreview);
  const [view, setView] = useState<GitView>(views[0]);
  const gitId = useId();
  const { live, loading, error, refreshKey, triggerRefresh } = useWorkspaceGitRead(job, active);

  const allFiles = useMemo(
    () => (live?.available ? fullViewFiles(live) : (job.diffFileDetails ?? [])),
    [job.diffFileDetails, live],
  );
  const pills = useMemo(
    () => gitRepoPills(live, allFiles, job.repositories),
    [allFiles, job.repositories, live],
  );
  const [selectedMount, setSelectedMount] = useState<string | null>(null);
  const activeMount = resolveActiveMount(selectedMount, pills);
  const { files, view: filteredLive } = useMemo(
    () => filterGitWorkspaceByMount(live, allFiles, activeMount),
    [activeMount, allFiles, live],
  );
  const totalRepoChanges = allFiles.length + (live?.left_out?.length ?? 0);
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
  const read = { live: filteredLive, loading, failure: error };
  const changedFiles = useFileCount(files, {
    live: filteredLive,
    loading,
    changeCount: activeMount ? files.length : changeCount,
  });

  return (
    <div className="agent-git-workspace min-w-0 space-y-4" aria-label={t('gitPanel.region')}>
      <header className="flex flex-wrap items-center gap-3">
        <GitHeading job={job} live={live} />
        <GitReadChip read={read} />
        <button
          type="button"
          onClick={triggerRefresh}
          aria-disabled={loading}
          className="ui-focus-ring ml-auto min-h-8 rounded-md px-2.5 text-xs font-medium text-secondary transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11 ui-button-held"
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

      <GitRepoFilterBar
        pills={pills}
        totalCount={totalRepoChanges}
        selected={activeMount}
        onSelect={setSelectedMount}
      />

      <GitReadNotice failure={error} scratch={scratch} onShowFiles={onShowFiles} />

      {view === 'commits' ? null : <LeftOutChanges of={filteredLive} />}

      <div id={`${gitId}-panel`} role="tabpanel" aria-labelledby={`${gitId}-tab-${view}`}>
        {view === 'review' ? (
          <GitReviewSection
            changedFiles={changedFiles}
            baseLabel={job.baseRef || job.baseSha || t('gitPanel.pinnedBase')}
            stat={stat}
            files={files}
            job={job}
            onReview={onReview}
            onWatchPr={onWatchPr}
          />
        ) : view === 'commits' ? (
          <GitCommitsSection live={filteredLive} />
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
                <DeferredChangedFilePreview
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
