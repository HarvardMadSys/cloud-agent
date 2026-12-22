'use client';

import { useT } from '@/components/providers';
import Link from 'next/link';
import type { RefObject } from 'react';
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

/**
 * Where a Fork, an Edit & rewind or a side chat was copied from, linking back
 * to that conversation, which its address opens at its newest turn.
 */
function ForkedFrom({ source }: { source: AgentJob['forkedFrom'] }) {
  const t = useT();
  if (!source) return null;
  return (
    <span
      className="agent-conversation-fork min-w-0 truncate text-xs text-secondary"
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
  activity,
  activityToggleRef,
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
  /** The to-dos and subagents lists of the shown turn, each with its own toggle on Chat. */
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
  /** Where the shown turn's run stands (`runState`): the status pill, and whether Stop applies. */
  run: RunState;
  stopping: boolean;
  onStop: () => void;
}) {
  const t = useT();
  const isArchived = Boolean(job.archivedAt);
  const { tab, setTab, openWorkspace, workspaceOpen, toggleWorkspace, workspaceShortcut } = panels;
  // One row, the title beside the controls, where the header has the room
  // (`useHeaderRows`, and `data-rows` in `globals.css`).
  const { oneRow, headerRef, titleRef, probeRef } = useHeaderRows();
  return (
    <header
      ref={headerRef}
      data-rows={oneRow ? 'one' : 'two'}
      className="agent-conversation-header relative z-20 shrink-0 border-b border-border bg-surface px-3 sm:px-4"
    >
      {/* As wide as the header and 1rem tall, for `useHeaderRows` to observe. */}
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
            {!isTemporaryWorkspace(job.repo) && (
              <span
                className="agent-conversation-repo min-w-0 truncate text-xs text-secondary"
                title={job.repo}
              >
                {job.repo}
              </span>
            )}
            <ForkedFrom source={job.forkedFrom} />
            <SharedWorkspaceBadge shared={Boolean(job.workspaceShared)} />
          </div>
          <ContextMeter onOpen={() => setTab('context')} />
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
          <ViewTabs tab={tab} setTab={setTab} />
          {/* Every control keeps its place as the tab and the run change
              (`HeaderControls`). */}
          <div className="ml-auto flex max-w-full flex-wrap items-center gap-1">
            {/* The two controls that come and go lead the row, so a kept place
                with nothing in it is at the row's start, not between two
                controls. In a wide window the subagents have a pane of their
                own beside Chat, and elsewhere a list in the to-dos' window. */}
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
            <StopSlot live={isLiveRunState(run)} stopping={stopping} onStop={onStop} />
            {/* Chat's own controls. Their places stay on the other tabs. A
                header below 42rem draws the to-dos' toggle before Stop
                (`globals.css`). */}
            <TodosSlot shown={activity.todosShown} empty={!activity.hasTodos}>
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
            <ChangesSlot count={job.diffFiles.length} onOpen={() => openWorkspace('git')} />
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
