'use client';

import { useEffect, useMemo, useState } from 'react';
import type { StoredEvent } from '@/components/features/agents/trajectory/trajectorySteps';
import { JobComposer } from './JobComposer';
import { JobDetailHeader } from './JobDetailHeader';
import { JobDetailProviders } from './JobDetailProviders';
import { JobDetailSidePanels } from './JobDetailSidePanels';
import { JobSubagentPane, useSubagentPane } from './JobSubagentPane';
import { JobTranscript } from './JobTranscript';
import { PaneMotion } from './PaneMotion';
import { useJobConversation } from './useJobConversation';
import { useJobDetailPanels } from './useJobDetailPanels';
import { useJobRunActions } from './useJobRunActions';
import { useJobCommandActions } from './useJobCommandActions';
import { runRecovery } from './runRecovery';
import { useSignInAgain } from './useSignInAgain';
import { useViewKeys } from './singleKeys';
import { useSingleKeysPreference } from '@/components/features/settings/singleKeysPreference';
import { useTerminalWorkspaceReady } from './terminalWorkspaceReady';
import { JobActivityPane, useActivityPane, useActivityPaneEscape } from './JobActivityPane';
import { JobMainPane } from './JobMainPane';
import {
  BackToBottomOverlay,
  ComposerBackToBottom,
  CHAT_COLUMN_MAX_WIDTH,
  CHAT_PROSE_MEASURE,
  chatColumnPadding,
  showsTurnRail,
  TurnRailOverlay,
} from './TranscriptOverlays';
import { useCodeReview } from './useCodeReview';
import { useFollowUpSend } from './useFollowUpSend';
import { useFollowUpState } from './useFollowUpState';
import { useOpenSubagent } from './useOpenSubagent';
import { useSelectedAttempt } from './useSelectedAttempt';
import { questionTurnOf } from './questionTurn';
import { useT } from '@/components/providers';
import { useMountedRef } from '@/lib/useMountedRef';

import type { AgentJobApi } from '@/lib/api/agents';
import { ScrollArea } from '@/components/ui/ScrollArea';
import { turnActivityOverview } from '@/components/features/agents/conversation/activityOverview';
import { hasLostContext } from '@/components/features/agents/conversationJob';
import { useFirstRun } from '@/components/features/agents/composer/firstRun';
import { mcpBlockedReason } from '@/components/features/agents/mcp/useComposerMcp';
import { createRecordedOutputsSelector } from '@/components/features/agents/conversation/recordedTurnOutputs';
import { RowDisclosureProvider } from '@/components/features/agents/conversation/steps/rowDisclosure';
import {
  changesMode,
  useTranscriptPresentation,
} from '@/components/features/agents/conversation/transcriptPresentation';
import type { AgentJob } from '@/components/features/agents/types';
import { useComposerDraftStore } from '@/components/features/agents/composer/useComposerDraft';
import { ForkProviders } from '@/components/features/agents/fork/ForkProviders';
import { useForkLineage } from '@/components/features/agents/fork/useForkLineage';
import { runState } from '@/components/features/agents/runState';
import { useShowRun } from '@/components/features/agents/shownRun';
import { useSessionReview } from '@/components/features/agents/sidebar/useSessionReview';
import '@/lib/i18n/dictionaries/taskPage';
import '@/lib/i18n/dictionaries/messageQueue';
import '@/lib/i18n/dictionaries/chatSteps';
import '@/lib/i18n/dictionaries/conversationActivity';
import '@/lib/i18n/dictionaries/goal';

const EMPTY_STORED_EVENTS: StoredEvent[] = [];
const EMPTY_THREAD_JOBS: AgentJobApi[] = [];

/**
 * A task's page. It is mounted anew for each account and conversation (`[jobId]/page.tsx`), so what
 * it holds is one conversation's, whichever of its turns is shown.
 */
export function JobDetail({
  job,
  userId,
  events = EMPTY_STORED_EVENTS,
  threadJobs = EMPTY_THREAD_JOBS,
  eventsLoading = false,
  eventsFailed = false,
  onReload,
  onReadWhole,
}: {
  job: AgentJob;
  userId?: string;
  /** The stored stream; absent in fixtures. */
  events?: StoredEvent[];
  /** The conversation's turn rows, so Run details can describe a past turn. */
  threadJobs?: AgentJobApi[];
  /** The page is still reading the conversation's events, so a step link waits for them. */
  eventsLoading?: boolean;
  /** The page's last read of the conversation failed: the events may be incomplete. */
  eventsFailed?: boolean;
  onReload?: () => void;
  /** Read the events with every streamed piece, for the lists of a step's and a run's records. */
  onReadWhole?: () => void;
}) {
  const t = useT();
  const threadId = job.threadId;
  const panels = useJobDetailPanels({ job, userId, events, threadJobs, eventsLoading });
  const {
    tab,
    setWorkspaceOpen,
    workspaceTabs,
    activityToggleRef,
    setInspector,
    layoutContainerRef,
  } = panels;
  const [singleKeys] = useSingleKeysPreference(userId);
  useViewKeys(panels.setTab, singleKeys);
  const liveAttempt = job.attempts.at(-1)?.no ?? 0;
  const [attemptNo, setAttemptNo] = useSelectedAttempt(job.id, liveAttempt);
  const [title, setTitle] = useState(job.title);
  useEffect(() => setTitle(job.title), [job.title]);
  // Only the composer reads the text, so a keystroke does not draw this page again.
  const draft = useComposerDraftStore({ userId, threadId });
  const composerMounted = useMountedRef();
  const [presentation, setPresentation] = useTranscriptPresentation(userId, threadId);
  const recordedOutputsSelector = useMemo(() => createRecordedOutputsSelector(), []);
  const recordedOutputs = useMemo(
    () => recordedOutputsSelector.select(threadJobs, events),
    [recordedOutputsSelector, threadJobs, events],
  );
  const followUp = useFollowUpState({ job, threadJobs, t });
  const { parentTurn, settings, attachments, mcp, ssh, followUpBox, goalHint, setGoalHint } =
    followUp;
  const { selectedSkills, setChosenSkills, submitting } = followUp;
  const { actionError, setActionError, setActionAcceptedJobId } = followUp;
  const { config } = settings;
  const runActions = useJobRunActions({ job, userId, onReload, onError: setActionError });
  const { stopping, forking, stop, forkFrom, canReview } = runActions;
  const asking = useSessionReview(job);
  const run = runState(job, { latest: parentTurn === undefined, stopping, asking });
  useShowRun(job);
  const { trajectoryBuilt } = panels;
  const lineage = useForkLineage({ job, threadJobs, load: trajectoryBuilt });
  useEffect(() => {
    if (trajectoryBuilt) onReadWhole?.();
  }, [trajectoryBuilt, onReadWhole]);
  // The first turn of the owner's first conversation explains itself as it goes.
  const { onlyThreadId } = useFirstRun();
  const firstRun = job.turnNo === 1 && onlyThreadId === threadId;

  const isArchived = Boolean(job.archivedAt);
  const contextLost = hasLostContext(job);
  const questionTurn = questionTurnOf(job, threadJobs, contextLost);
  const terminalWorkspaceReady = useTerminalWorkspaceReady(job);

  useEffect(() => setActionAcceptedJobId(null), [job.id, setActionAcceptedJobId]);

  const openReview = useCodeReview({
    job,
    threadJobs,
    open: (prompt) => {
      if (!workspaceTabs.review(prompt)) return false;
      setWorkspaceOpen(true);
      setInspector(null);
      return true;
    },
    onError: setActionError,
  });
  const selectedAttemptIsCurrent = attemptNo === 0 || attemptNo === liveAttempt;

  const conversation = useJobConversation({ job, panels, attemptNo, liveAttempt, setAttemptNo });
  const {
    historyTurns,
    currentTurn,
    rewindAnchors,
    currentRewindAnchor,
    visibleEvents,
    navigationEntries,
    scroll,
    jumpToTurn,
    navigationNotice,
    selectAttempt,
  } = conversation;
  const activityOverview = useMemo(() => turnActivityOverview(visibleEvents), [visibleEvents]);
  const activity = useActivityPane({ panels, overview: activityOverview });
  const { activityVisible } = activity;
  const todoControl = {
    overview: activityOverview,
    open: activity.shownKind === 'todos',
    toggle: () => activity.toggleActivity('todos'),
    loading: eventsLoading,
  };
  const subagentPane = useSubagentPane({
    panels,
    overview: activityOverview,
    events,
    threadJobs,
    jobId: currentTurn.jobId,
    holdReading: scroll.holdReading,
    activityVisible,
  });
  const subagentView = useOpenSubagent({
    panels,
    currentTurn,
    historyTurns,
    events,
    threadJobs,
    t,
  });
  const { openSubagent, showingSubagent } = subagentView;
  useActivityPaneEscape(activity);
  const send = useFollowUpSend({
    job,
    threadId,
    userId,
    onReload,
    t,
    draft,
    composerMounted,
    followUp,
    contextLost,
    isArchived,
    scroll,
  });
  const { queue, outgoing, canWatchPr, watchPr } = send;
  const { applyGoalObjective, submitFollowUp, steerNow } = send;
  const signInAgain = useSignInAgain({ job, config, queue, panels, onError: setActionError });
  // A stopped or failed run's card: Resume, Retry, and a fork from an earlier run.
  const recovery = runRecovery({
    job,
    laterTurn: parentTurn !== undefined,
    submitting,
    resume: send.resume,
    retry: send.retry,
    fork: {
      turns: historyTurns,
      anchorJobId: currentRewindAnchor,
      forkFrom,
    },
  });
  const commands = useJobCommandActions({
    job,
    runActions,
    retry: send.retry,
    openWorkspace: panels.openWorkspace,
  });
  const showRail = showsTurnRail({
    tab,
    showingSubagent,
    navigationEntries,
    sending: outgoing.shown !== null,
    scroll,
  });
  const composerHeight = scroll.viewport.composerHeight;

  const content = (
    <section className="flex h-full min-h-0 flex-col bg-surface">
      <JobDetailHeader
        panels={panels}
        job={job}
        title={title}
        forkBlocked={runActions.forkBlocked}
        making={runActions.making}
        onFork={(kind) => (kind === 'join' ? runActions.joinWorkspace() : forkFrom(job.id))}
        onRename={setTitle}
        presentation={presentation}
        onPresentationChange={(change) => {
          if (changesMode(presentation, change)) scroll.holdReading();
          setPresentation(change);
        }}
        activity={activity}
        activityToggleRef={activityToggleRef}
        subagentPane={subagentPane}
        run={run}
        sending={outgoing.shown !== null}
        stopping={stopping}
        onStop={() => void stop()}
      />

      {/* `clip`, not `hidden`: visually hidden transcript text overflows this row, and a scroll
          into view would move the chat column up. The conversation is the first track and each
          open pane adds its own; one shown as a sheet is fixed and takes none, and one in
          full screen leaves its place empty. */}
      <div
        ref={layoutContainerRef}
        className="grid min-h-0 flex-1 grid-flow-col grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)] overflow-clip"
      >
        <PaneMotion
          panels={panels}
          showingSubagent={showingSubagent}
          activityVisible={activityVisible}
          subagentsVisible={subagentPane.visible}
          loading={eventsLoading}
        />
        {/* The rail's positioning layer: a sibling of the scroller, so it never adds to its
            scrollHeight. */}
        <div className="relative flex min-h-0 min-w-0">
          <ScrollArea
            ref={scroll.containerRef}
            data-conversation=""
            label={t('conversationPage.progress')}
            // `useConversationScroll` holds the reader's place, so the browser does not.
            className="flex min-w-0 flex-1 flex-col [overflow-anchor:none]"
          >
            <div
              className={`flex w-full flex-1 flex-col pb-4 pt-4 ${
                tab !== 'chat'
                  ? 'px-4'
                  : `mx-auto ${CHAT_COLUMN_MAX_WIDTH} ${CHAT_PROSE_MEASURE} ${chatColumnPadding(showRail, scroll.viewport.width)}`
              }`}
            >
              <JobMainPane
                panels={panels}
                job={job}
                events={events}
                threadJobs={threadJobs}
                presentation={presentation}
                subagentView={subagentView}
                lineage={lineage}
                run={run}
                eventsLoading={eventsLoading}
                recordedOutputs={recordedOutputs}
                singleKeys={singleKeys}
                transcript={
                  <JobTranscript
                    panels={panels}
                    job={job}
                    historyTurns={historyTurns}
                    currentTurn={currentTurn}
                    presentation={presentation.mode}
                    hasStoredEvents={events.length > 0}
                    rewindAnchors={rewindAnchors}
                    currentRewindAnchor={currentRewindAnchor}
                    forking={forking}
                    forkFrom={forkFrom}
                    attemptNo={attemptNo}
                    liveAttempt={liveAttempt}
                    onSelectAttempt={selectAttempt}
                    selectedAttemptIsCurrent={selectedAttemptIsCurrent}
                    firstRun={firstRun}
                    recordedOutputs={recordedOutputs}
                    onReview={canReview ? openReview : undefined}
                    onWatchPr={canWatchPr ? () => void watchPr() : undefined}
                    signIn={signInAgain.outcome}
                    inPane={subagentPane.inPane}
                    laterTurn={parentTurn !== undefined}
                    recovery={recovery}
                    outgoing={outgoing.shown}
                    run={run}
                    atEnd={scroll.mode === 'following'}
                  />
                }
              />

              <JobComposer
                job={job}
                settings={settings}
                runActions={runActions}
                draft={draft}
                attachments={attachments}
                mcp={mcp}
                ssh={ssh}
                queue={queue}
                applyGoalObjective={applyGoalObjective}
                composerRef={scroll.composerRef}
                followUpBox={followUpBox}
                questionTurn={questionTurn}
                goalHint={goalHint}
                setGoalHint={setGoalHint}
                selectedSkills={selectedSkills}
                setChosenSkills={setChosenSkills}
                mcpBlockedReason={mcpBlockedReason(config, job.runtime, t)}
                submitting={submitting}
                actionError={actionError}
                setActionError={setActionError}
                submitFollowUp={submitFollowUp}
                steerNow={steerNow}
                onReload={onReload}
                todo={tab === 'chat' ? todoControl : undefined}
                view={showingSubagent ? 'subagent' : tab}
                oneAgent={subagentView.openSubagent !== undefined}
                commands={commands}
                run={run}
                backToBottom={
                  <ComposerBackToBottom tab={tab} showRail={showRail} scroll={scroll} />
                }
              />
            </div>
          </ScrollArea>

          {/* After the transcript, so it paints above it but below the composer and the header. */}
          {showRail ? (
            <TurnRailOverlay
              navigationEntries={navigationEntries}
              scroll={scroll}
              jumpToTurn={jumpToTurn}
              composerHeight={composerHeight}
            />
          ) : null}

          {tab === 'chat' && !showingSubagent ? (
            <BackToBottomOverlay
              scroll={scroll}
              composerHeight={composerHeight}
              showRail={showRail}
              navigationNotice={navigationNotice}
            />
          ) : null}
        </div>

        <JobActivityPane
          activity={activity}
          panels={panels}
          currentTurn={currentTurn}
          attemptNo={attemptNo}
          openSubagent={openSubagent}
        />

        <JobSubagentPane
          state={subagentPane}
          panels={panels}
          job={job}
          turnNo={currentTurn.displayNo}
          presentation={presentation.mode}
        />

        <JobDetailSidePanels
          panels={panels}
          job={job}
          userId={userId}
          presentation={presentation.mode}
          config={config}
          {...{ events, eventsLoading, eventsFailed }}
          threadJobs={threadJobs}
          lineage={lineage}
          terminalWorkspaceReady={terminalWorkspaceReady}
          onReview={canReview ? openReview : undefined}
          onWatchPr={canWatchPr ? () => void watchPr() : undefined}
          onSignedIn={signInAgain.signedIn}
        />
      </div>
    </section>
  );
  return (
    <JobDetailProviders
      panels={panels}
      events={events}
      eventsLoading={eventsLoading}
      eventsFailed={eventsFailed}
    >
      <ForkProviders
        lineage={lineage}
        phase={runActions.forkPhase}
        blocked={runActions.messageForkBlocked}
        dialog={runActions.forkDialog}
      >
        {/* Around the subagent views too: a call's row is the same one there. */}
        <RowDisclosureProvider>{content}</RowDisclosureProvider>
      </ForkProviders>
    </JobDetailProviders>
  );
}
