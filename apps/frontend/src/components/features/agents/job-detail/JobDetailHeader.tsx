'use client';

import { useT } from '@/components/providers';
import Link from 'next/link';
import type { RefObject } from 'react';
import { SubagentPaneToggle } from '../conversation/SubagentPane';
import { ThreadActions } from '../conversation/ThreadActions';
import type { ForkKind } from '../fork/forkKinds';
import { SharedWorkspaceBadge } from '../fork/ForkParent';
import { isNamedProject, isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { projectLabel, projectTitle } from '../sidebar/conversations';
import {
  TranscriptPresentationControl,
  type TranscriptPresentationChange,
  type TranscriptPresentationState,
} from '../conversation/transcriptPresentation';
import { isLiveRunState, type RunState } from '../runState';
import { TaskLink } from '../taskMove';
import type { AgentJob } from '../types';
import { shownChangeCount } from '../workspace/changeCount';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { ActivityPaneState } from './JobActivityPane';
import type { SubagentPaneState } from './JobSubagentPane';
import type { JobDetailPanels } from './useJobDetailPanels';
import {
  ActivityToggle,
  ChangesSlot,
  HeaderSlot,
  StopSlot,
  SubagentsSlot,
  TodosSlot,
  ViewTabs,
  WorkspaceToggle,
} from './HeaderControls';
import { ContextMeter } from './ContextMeter';
import { RunStatusPill } from './RunStatusPill';
import { useHeaderRows } from './useHeaderRows';
import { useStopsBelow } from './useStopsBelow';

function ForkedFrom({ source }: { source: AgentJob['forkedFrom'] }) {
  const t = useT();
  if (!source) return null;
  return (
    <span
      className="agent-conversation-fork min-w-0 truncate text-xs text-secondary"
      title={`${t('conversationPage.forkedFrom')} ${source.title}`}
    >
      {t('conversationPage.forkedFrom')}{' '}
      <TaskLink
        to={source}
        className="ui-focus-ring rounded-sm hover:text-foreground hover:underline"
      >
        {source.title}
      </TaskLink>
    </span>
  );
}

/** The turn a sent message is starting, before its row says when it was made. */
const NEXT_TURN = { id: 'next' };

export function JobDetailHeader({
  panels,
  job,
  title,
  forkBlocked,
  making,
  onFork,
  onRename,
  presentation,
  onPresentationChange,
  activity,
  activityToggleRef,
  subagentPane,
  run,
  sending,
  stopping,
  onStop,
}: {
  panels: JobDetailPanels;
  job: AgentJob;
  title: string;
  /** Why Fork cannot fork the shown turn, or null when it can. */
  forkBlocked: TranslationKey | null;
  making: ForkKind | null;
  onFork: (kind: 'fork' | 'join') => void;
  onRename: (title: string) => void;
  presentation: TranscriptPresentationState;
  onPresentationChange: (change: TranscriptPresentationChange) => void;
  activity: Pick<
    ActivityPaneState,
    | 'hasTodos'
    | 'todosShown'
    | 'hasSubagents'
    | 'todosDone'
    | 'todosTotal'
    | 'subagentCount'
    | 'shownKind'
    | 'toggleActivity'
  >;
  activityToggleRef: RefObject<HTMLButtonElement>;
  subagentPane: Pick<SubagentPaneState, 'count' | 'visible' | 'toggle'>;
  run: RunState;
  /** A message is starting the next turn, whose first state the pill says already. */
  sending: boolean;
  stopping: boolean;
  onStop: () => void;
}) {
  const t = useT();
  const isArchived = Boolean(job.archivedAt);
  const { tab, setTab, openWorkspace, workspaceOpen, toggleWorkspace, workspaceShortcut } = panels;
  const stopsBelow = useStopsBelow(job, panels.subagent !== null);
  const { oneRow, headerRef, titleRef, probeRef } = useHeaderRows();
  return (
    <header
      ref={headerRef}
      data-rows={oneRow ? 'one' : 'two'}
      className="agent-conversation-header relative z-20 shrink-0 border-b border-border bg-surface px-4"
    >
      {/* For `useHeaderRows` to observe. */}
      <span
        ref={probeRef}
        aria-hidden="true"
        className="pointer-events-none invisible absolute inset-x-0 top-0 h-4"
      />
      {isArchived ? (
        <div className="flex items-center gap-2 pt-2 text-xs text-secondary">
          <Link href="/archived" className="hover:underline">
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
              ref={titleRef}
              title={title}
              className="max-w-full truncate text-sm font-semibold tracking-tight text-foreground"
            >
              {title}
            </h1>
            <span className="agent-conversation-details">
              {!isTemporaryWorkspace(job.repo) && (
                <span
                  className="agent-conversation-repo min-w-0 truncate text-xs text-secondary"
                  title={
                    isNamedProject(job.repo)
                      ? projectTitle(job.repo, t, job.projectName, job.repositories)
                      : job.repo
                  }
                >
                  {isNamedProject(job.repo) ? projectLabel(job.repo, t, job.projectName) : job.repo}
                </span>
              )}
              <ForkedFrom source={job.forkedFrom} />
              <SharedWorkspaceBadge sandboxId={job.sandboxId} />
            </span>
          </div>
          <ContextMeter onOpen={() => setTab('context')} />
          <RunStatusPill job={sending ? NEXT_TURN : job} run={sending ? 'queued' : run} />
          <ThreadActions
            key={job.threadId}
            job={{ ...job, title }}
            forkBlocked={forkBlocked}
            making={making}
            onFork={onFork}
            onRename={onRename}
            onEnvironment={() => openWorkspace('environment')}
          />
        </div>
        <div className="agent-conversation-controls flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 pb-1.5">
          <ViewTabs tab={tab} setTab={setTab} />
          <div className="agent-conversation-actions ml-auto flex max-w-full flex-wrap items-center gap-1">
            {/* The controls that come and go lead the row, so an empty kept place is at its start.
                In a wide window the subagents have a pane of their own beside Chat. */}
            <SubagentsSlot shown={subagentPane.count > 0 || activity.hasSubagents}>
              {panels.wideLayout ? (
                <SubagentPaneToggle
                  count={subagentPane.count}
                  open={subagentPane.visible}
                  onToggle={subagentPane.toggle}
                />
              ) : (
                <ActivityToggle
                  kind="subagents"
                  open={activity.shownKind === 'subagents'}
                  onToggle={() => activity.toggleActivity('subagents')}
                  count={String(activity.subagentCount)}
                />
              )}
            </SubagentsSlot>
            <StopSlot
              live={isLiveRunState(run) && !stopsBelow}
              stopping={stopping}
              onStop={onStop}
            />
            {/* A header below 42rem draws the to-dos' toggle before Stop (`task-header.css`). */}
            <TodosSlot
              shown={activity.todosShown}
              empty={!activity.hasTodos}
              onComposer={!panels.subagent}
            >
              <ActivityToggle
                kind="todos"
                open={activity.shownKind === 'todos'}
                onToggle={() => activity.toggleActivity('todos')}
                toggleRef={activityToggleRef}
                count={`${activity.todosDone}/${activity.todosTotal}`}
              />
            </TodosSlot>
            <HeaderSlot shown={tab === 'chat'}>
              <TranscriptPresentationControl value={presentation} onChange={onPresentationChange} />
            </HeaderSlot>
            <ChangesSlot count={shownChangeCount(job)} onOpen={() => openWorkspace('git')} />
            <WorkspaceToggle
              workspaceOpen={workspaceOpen}
              toggleWorkspace={toggleWorkspace}
              workspaceShortcut={workspaceShortcut}
            />
          </div>
        </div>
      </div>
    </header>
  );
}
