'use client';

import { useT } from '@/components/providers';
import Link from 'next/link';
import type { RefObject } from 'react';
import { ActivityIcon } from '../conversation/ActivityWindow';
import { SubagentPaneToggle } from '../conversation/SubagentPane';
import { ThreadActions } from '../conversation/ThreadActions';
import { SharedWorkspaceBadge } from '../fork/ForkParent';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import {
  TranscriptPresentationControl,
  type TranscriptPresentationChange,
  type TranscriptPresentationState,
} from '../conversation/transcriptPresentation';
import { isLiveRunState, type RunState } from '../runState';
import type { AgentJob } from '../types';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { SubagentPaneState } from './JobSubagentPane';
import type { JobDetailPanels } from './useJobDetailPanels';
import { shortcutAriaLabel, shortcutKeys } from '@/lib/keyboardShortcuts';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { Tooltip } from '@/components/ui/Tooltip';
import { useChangeCount } from '../workspace/changeCount';
import { RunStatusPill } from './RunStatusPill';

const VIEW_LABELS = {
  chat: 'jobPage.view.chat',
  trajectory: 'jobPage.view.trajectory',
  context: 'jobPage.view.context',
} as const;

/**
 * Where a Fork, an Edit & rewind or a side chat was copied from, linking back
 * to that conversation, which its address opens at its newest turn.
 */
function ForkedFrom({ source }: { source: AgentJob['forkedFrom'] }) {
  const t = useT();
  if (!source) return null;
  return (
    <span
      className="agent-conversation-fork min-w-0 truncate text-xs text-muted"
      title={`${t('conversationPage.forkedFrom')} ${source.title}`}
    >
      {t('conversationPage.forkedFrom')}{' '}
      <Link
        href={`/${source.jobId}`}
        className="ui-focus-ring rounded-sm hover:text-foreground hover:underline"
      >
        {source.title}
      </Link>
    </span>
  );
}

export function JobDetailHeader({
  panels,
  job,
  title,
  forkBlocked,
  forking,
  onFork,
  onRename,
  presentation,
  onPresentationChange,
  hasActivity,
  activityVisible,
  activityToggleRef,
  toggleActivity,
  subagentPane,
  run,
  stopping,
  onStop,
}: {
  panels: JobDetailPanels;
  job: AgentJob;
  title: string;
  /** Why Fork cannot fork the shown turn, or null when it can. */
  forkBlocked: TranslationKey | null;
  forking: boolean;
  onFork: () => void;
  onRename: (title: string) => void;
  presentation: TranscriptPresentationState;
  onPresentationChange: (change: TranscriptPresentationChange) => void;
  hasActivity: boolean;
  activityVisible: boolean;
  activityToggleRef: RefObject<HTMLButtonElement>;
  toggleActivity: () => void;
  subagentPane: Pick<SubagentPaneState, 'count' | 'visible' | 'toggle'>;
  /** Where the shown turn's run stands (`runState`): the status pill, and whether Stop applies. */
  run: RunState;
  stopping: boolean;
  onStop: () => void;
}) {
  const t = useT();
  const apple = useApplePlatform();
  const isArchived = Boolean(job.archivedAt);
  const isActive = isLiveRunState(run);
  const { tab, setTab, openWorkspace, workspaceOpen, toggleWorkspace, workspaceShortcut } = panels;
  const activityLabel = t(activityVisible ? 'jobPage.hideActivity' : 'jobPage.showActivity');
  const workspaceLabel = t(workspaceOpen ? 'jobPage.closeWorkspace' : 'jobPage.openWorkspace');
  const changes = useChangeCount(job.diffFiles.length);
  return (
    <header className="agent-conversation-header relative z-20 shrink-0 border-b border-border bg-surface px-3 sm:px-4">
      {isArchived ? (
        <div className="flex items-center gap-2 pt-2 text-xs text-gray-500 dark:text-gray-400">
          <Link
            href="/archived"
            className="hover:text-crimson hover:underline dark:hover:text-crimson-light"
          >
            {t('sessionArchive.back')}
          </Link>
          <span aria-hidden="true">/</span>
          <span>{t('sessionArchive.badge')}</span>
        </div>
      ) : null}
      <div className="agent-conversation-toolbar flex flex-col">
        <div className="agent-conversation-context flex min-w-0 items-center gap-2 py-1.5">
          <div className="agent-conversation-title flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2">
            <h1
              title={title}
              className="max-w-full truncate text-sm font-semibold tracking-tight text-foreground"
            >
              {title}
            </h1>
            {!isTemporaryWorkspace(job.repo) && (
              <span
                className="agent-conversation-repo min-w-0 truncate text-xs text-muted"
                title={job.repo}
              >
                {job.repo}
              </span>
            )}
            <ForkedFrom source={job.forkedFrom} />
            <SharedWorkspaceBadge shared={Boolean(job.workspaceShared)} />
          </div>
          <RunStatusPill job={job} run={run} />
          <ThreadActions
            key={job.threadId}
            job={{ ...job, title }}
            forkBlocked={forkBlocked}
            forking={forking}
            onFork={onFork}
            onRename={onRename}
            onEnvironment={() => openWorkspace('environment')}
          />
        </div>
        <div className="agent-conversation-controls flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 pb-1.5">
          <nav
            aria-label={t('jobPage.views')}
            className="flex shrink-0 items-center gap-0.5 rounded-lg bg-surface-muted p-0.5 text-xs ring-1 ring-inset ring-border/70"
          >
            {(['chat', 'trajectory', 'context'] as const).map((view) => (
              <button
                key={view}
                type="button"
                onClick={() => setTab(view)}
                aria-current={tab === view ? 'page' : undefined}
                className={`ui-focus-ring min-h-7 rounded-md px-1.5 py-1 capitalize sm:px-2.5 transition-colors [@media(pointer:coarse)]:min-h-11 ${
                  tab === view
                    ? 'bg-surface-raised font-semibold text-foreground shadow-xs ring-1 ring-border/80'
                    : 'text-muted hover:bg-surface-hover/70 hover:text-foreground'
                }`}
              >
                {t(VIEW_LABELS[view])}
              </button>
            ))}
          </nav>
          <div className="ml-auto flex max-w-full flex-wrap items-center gap-2">
            {tab === 'chat' ? (
              <TranscriptPresentationControl value={presentation} onChange={onPresentationChange} />
            ) : null}
            <SubagentPaneToggle
              count={subagentPane.count}
              open={subagentPane.visible}
              onToggle={subagentPane.toggle}
            />
            {hasActivity ? (
              <Tooltip content={activityLabel}>
                <button
                  ref={activityToggleRef}
                  type="button"
                  onClick={toggleActivity}
                  aria-label={activityLabel}
                  aria-expanded={activityVisible}
                  aria-controls="job-activity-window"
                  className={`ui-focus-ring inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border transition-colors [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 ${
                    activityVisible
                      ? 'border-gray-300 bg-gray-100 text-gray-900 dark:border-white/20 dark:bg-white/10 dark:text-gray-100'
                      : 'border-gray-200 bg-white text-gray-500 hover:bg-gray-100 dark:border-white/10 dark:bg-gray-900 dark:text-gray-400 dark:hover:bg-white/5'
                  }`}
                >
                  <ActivityIcon />
                </button>
              </Tooltip>
            ) : null}
            {job.diffFiles.length ? (
              <Tooltip content={changes.title}>
                <button
                  type="button"
                  onClick={() => openWorkspace('git')}
                  className="ui-focus-ring hidden min-h-9 items-center rounded-lg px-2.5 py-1.5 text-[13px] font-medium text-gray-600 dark:text-gray-400 transition-colors hover:bg-gray-100 dark:hover:bg-white/10 hover:text-gray-900 dark:hover:text-gray-100 sm:inline-flex [@media(pointer:coarse)]:min-h-11"
                >
                  {t('jobPage.changes')}
                  <span className="ml-1 rounded bg-gray-100 dark:bg-white/5 px-1.5 py-0.5 text-[12px]">
                    {changes.label}
                  </span>
                </button>
              </Tooltip>
            ) : null}
            {isActive ? (
              // Secondary, with a square for its icon: filled, it competed with the
              // message box's send button.
              <button
                type="button"
                onClick={onStop}
                disabled={stopping}
                title={t('jobPage.stopTitle')}
                className="ui-button ui-button-secondary min-h-9 rounded-lg px-3 py-1.5 text-[13px] [@media(pointer:coarse)]:min-h-11"
              >
                <span
                  aria-hidden="true"
                  className="h-2.5 w-2.5 shrink-0 rounded-[2px] bg-current"
                />
                {stopping ? t('jobPage.stopping') : t('jobPage.stop')}
                {!stopping ? (
                  <kbd
                    aria-hidden="true"
                    className="agent-conversation-shortcut rounded bg-surface-muted px-1 text-[10px] text-muted ring-1 ring-inset ring-border"
                  >
                    Esc
                  </kbd>
                ) : null}
              </button>
            ) : null}
            <Tooltip
              content={workspaceLabel}
              shortcut={workspaceShortcut ? shortcutKeys(workspaceShortcut, apple) : undefined}
            >
              <button
                type="button"
                onClick={toggleWorkspace}
                aria-label={workspaceLabel}
                aria-expanded={workspaceOpen}
                aria-controls="job-workspace-pane"
                aria-keyshortcuts={shortcutAriaLabel(workspaceShortcut, apple)}
                className={`ui-focus-ring inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border transition-colors [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 ${
                  workspaceOpen
                    ? 'border-gray-900 dark:border-gray-100 bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-white'
                    : 'border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900 text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-white/10 hover:text-gray-900 dark:hover:text-gray-100'
                }`}
              >
                <svg
                  aria-hidden="true"
                  className="h-4 w-4"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  strokeWidth={1.8}
                >
                  <rect x="3.5" y="4" width="17" height="16" rx="2" />
                  <path d="M14.5 4v16" />
                </svg>
              </button>
            </Tooltip>
          </div>
        </div>
      </div>
    </header>
  );
}
