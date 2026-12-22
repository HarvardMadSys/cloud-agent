'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { JobComposer } from './job-detail/JobComposer';
import { JobDetailHeader } from './job-detail/JobDetailHeader';
import { JobDetailProviders } from './job-detail/JobDetailProviders';
import { JobDetailSidePanels } from './job-detail/JobDetailSidePanels';
import { JobSubagentPane, useSubagentPane } from './job-detail/JobSubagentPane';
import { JobTranscript } from './job-detail/JobTranscript';
import { PaneMotion } from './job-detail/PaneMotion';
import { useJobConversation } from './job-detail/useJobConversation';
import { useJobDetailPanels } from './job-detail/useJobDetailPanels';
import { useJobRunActions } from './job-detail/useJobRunActions';
import { useJobCommandActions } from './job-detail/useJobCommandActions';
import { runRecovery } from './job-detail/runRecovery';
import { useSignInAgain } from './job-detail/useSignInAgain';
import { useViewKeys } from './job-detail/singleKeys';
import { useSingleKeysPreference } from '../settings/singleKeysPreference';
import { useTerminalWorkspaceReady } from './job-detail/terminalWorkspaceReady';
import {
  JobActivityPane,
  useActivityPane,
  useActivityPaneEscape,
} from './job-detail/JobActivityPane';
import { JobMainPane } from './job-detail/JobMainPane';
import {
  BackToBottomOverlay,
  ComposerBackToBottom,
  CHAT_COLUMN_MAX_WIDTH,
  CHAT_PROSE_MEASURE,
  chatColumnPadding,
  showsTurnRail,
  TurnRailOverlay,
} from './job-detail/TranscriptOverlays';
import { useFollowUpSend } from './job-detail/useFollowUpSend';
import { useFollowUpState } from './job-detail/useFollowUpState';
import { useOpenSubagent } from './job-detail/useOpenSubagent';
import { questionTurnOf } from './job-detail/questionTurn';
import { useT } from '@/components/providers';
import { useMountedRef } from '@/lib/useMountedRef';

import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { turnActivityOverview } from './conversation/activityOverview';
import { codeReviewPrompt } from './conversation/codeReview';
import { hasLostContext } from './conversationJob';
import { useFirstRun } from './firstRun';
import { mcpBlockedReason } from './mcp/useComposerMcp';
import { createRecordedOutputsSelector } from './conversation/recordedTurnOutputs';
import { changesMode, useTranscriptPresentation } from './conversation/transcriptPresentation';
import type { AgentJob } from './types';
import { useComposerDraftStore } from './composer/useComposerDraft';
import { ForkProviders } from './fork/ForkProviders';
import { useForkLineage } from './fork/useForkLineage';
import { runState } from './runState';
import { useShowRun } from './shownRun';

const EMPTY_STORED_EVENTS: (AgentJobEventApi | AgentThreadEventApi)[] = [];
const EMPTY_THREAD_JOBS: AgentJobApi[] = [];

/** Coordinates conversation requests and composes the focused job-detail views. */
export function JobDetail({
  job,
  userId,
  events = EMPTY_STORED_EVENTS,
  threadJobs = EMPTY_THREAD_JOBS,
  eventsLoading = false,
  eventsFailed = false,
  onReload,
}: {
  job: AgentJob;
  userId?: string;
  /** The stored stream, for the trajectory tab. Absent in fixtures. */
  events?: (AgentJobEventApi | AgentThreadEventApi)[];
  /** The conversation's turn rows, so Run details can describe a past turn. */
  threadJobs?: AgentJobApi[];
  /** The page is still reading the conversation's events, so a step link waits for them. */
  eventsLoading?: boolean;
  /** The page's last read of the conversation failed: the events may be incomplete. */
  eventsFailed?: boolean;
  onReload?: () => void;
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
  const liveAttempt = useMemo(
    () => (job.attempts.length > 0 ? job.attempts[job.attempts.length - 1].no : 0),
    [job.attempts],
  );
  const [attemptNo, setAttemptNo] = useState(liveAttempt);
  // What the remount used to do. Moving to the next turn of a conversation no
  // longer rebuilds this component, so the attempt selection has to follow the
  // turn explicitly — otherwise turn two would open showing turn one's chosen
  // attempt.
  useEffect(() => {
    setAttemptNo(liveAttempt);
    // Only when the turn changes: re-running this on every attempt update
    // would fight the reader's own selection.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job.id]);
  const [title, setTitle] = useState(job.title);
  useEffect(() => setTitle(job.title), [job.title, job.threadId]);
  // Only the composer reads the text, so a keystroke does not draw this page again.
  const draft = useComposerDraftStore({ userId, threadId });
  const { setValue: setFollowUp } = draft;
  const currentDraftScope = useRef(draft.capture().scope);
  currentDraftScope.current = draft.capture().scope;
  const composerMounted = useMountedRef();
  const [presentation, setPresentation] = useTranscriptPresentation(userId, threadId);
  const recordedOutputsSelector = useMemo(() => createRecordedOutputsSelector(), []);
  const recordedOutputs = useMemo(
    () => recordedOutputsSelector.select(threadJobs, events),
    [recordedOutputsSelector, threadJobs, events],
  );
  const followUp = useFollowUpState({ job, threadId, threadJobs, t });
  const { parentTurn, settings, attachments, mcp, ssh, followUpBox, goalHint, setGoalHint } =
    followUp;
  const { selectedSkills, setChosenSkills, submitting, readingFiles, setReadingFiles } = followUp;
  const { actionError, setActionError, setActionAcceptedJobId } = followUp;
  const { config } = settings;
  const runActions = useJobRunActions({ job, userId, onReload, onError: setActionError });
  const { stopping, forking, stop, forkFrom, canReview } = runActions;
  // One reading of where the run stands, for every place on the page that says
  // it and for the sidebar row of this conversation.
  const run = runState(job, { latest: parentTurn === undefined, stopping });
  useShowRun(job);
  const lineage = useForkLineage({ job, threadJobs, load: panels.trajectoryBuilt });
  // The first turn of the owner's first conversation explains itself as it
  // goes, and says where its pull request is when it has one.
  const { onlyThreadId } = useFirstRun();
  const firstRun = job.turnNo === 1 && onlyThreadId === threadId;
  useEffect(() => setAttemptNo(liveAttempt), [liveAttempt]);

  // Edit & rewind creates the native child immediately, then leaves the
  // replacement prompt as a one-shot draft on that child's landing page.
  useEffect(() => {
    const key = `agent-rewind-draft-${job.id}`;
    let draft: string | null = null;
    try {
      draft = sessionStorage.getItem(key);
      if (draft) sessionStorage.removeItem(key);
    } catch {
      return;
    }
    if (draft) setFollowUp(draft);
  }, [job.id, setFollowUp]);

  const isArchived = Boolean(job.archivedAt);
  // `contextStatus` describes the selected attempt. `nativeState` is the
  // current membership truth, so it also closes the composer when someone is
  // viewing an older successful turn after a later admitted turn was lost.
  const contextLost = hasLostContext(job);
  const questionTurn = questionTurnOf(job, threadJobs, contextLost);
  const terminalWorkspaceReady = useTerminalWorkspaceReady(job);

  useEffect(() => setActionAcceptedJobId(null), [job.id, setActionAcceptedJobId]);

  function openReview() {
    if (!canReview) return;
    workspaceTabs.review(codeReviewPrompt(job, threadJobs));
    setWorkspaceOpen(true);
    setInspector(null);
  }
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
  // The to-dos list belongs to Chat, and so does the status line's way in to it.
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
    currentDraftScope,
    composerMounted,
    followUp,
    contextLost,
    isArchived,
    scroll,
  });
  const { queue, outgoing, canWatchPr, watchPr } = send;
  const { insertGoalCommand, applyGoalObjective, submitFollowUp, steerNow } = send;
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
        forking={forking}
        onFork={() => void forkFrom(job.id)}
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
        stopping={stopping}
        onStop={() => void stop()}
      />

      {/* Clipped, never scrolled. Visually hidden text in the transcript is
          positioned by the column below, outside the transcript's scroller,
          so this row overflows by up to the transcript's height. As
          `overflow: hidden` it could be scrolled, and a scroll into view
          moved the chat column up and left a blank band under the composer
          until the page was reloaded.
          A grid of one row: the conversation is the first track,
          `minmax(0, 1fr)`, and each pane beside it that is open and in the
          row adds a track of its own width. Opening a pane narrows the
          conversation's track, so its views lay out again in what is left
          and nothing of them runs under the pane. A pane shown as a sheet is
          fixed, so it takes no track; one in full screen is too, and leaves
          its place empty for when it returns. */}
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
        {/* The rail's positioning layer: a sibling of the scroller, so it never
            adds to the transcript's scrollHeight, and inside the Chat column,
            so it stays beside the conversation when the workspace opens. */}
        <div className="relative flex min-h-0 min-w-0">
          <div
            ref={scroll.containerRef}
            data-conversation=""
            role="region"
            aria-label={t('conversationPage.progress')}
            // A scrollable region belongs in the tab order: without it the
            // transcript can only be scrolled by focusing something inside it,
            // and the one thing this feature must never do is move a reader
            // who is looking somewhere else.
            tabIndex={0}
            className="flex min-w-0 flex-1 flex-col overflow-y-auto overscroll-y-none [overflow-anchor:none] focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
          >
            {/* The rail is an overlay, so where the column reaches it the
                text gives back the width it occupies rather than running
                underneath the marks (chatColumnPadding). The
                trajectory is a wide table of steps, so it keeps the width the
                inspector is not holding instead of a reading column. Chat's
                column keeps one width (CHAT_COLUMN_MAX_WIDTH), which its
                prose fills (CHAT_PROSE_MEASURE). */}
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
                readingFiles={readingFiles}
                setReadingFiles={setReadingFiles}
                actionError={actionError}
                setActionError={setActionError}
                submitFollowUp={submitFollowUp}
                steerNow={steerNow}
                insertGoalCommand={insertGoalCommand}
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
          </div>

          {/* Above the transcript, below its composer and the page header:
              the design's order is body, rail preview, composer, header. */}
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
          turnNo={currentTurn.displayNo}
          presentation={presentation.mode}
        />

        <JobDetailSidePanels
          panels={panels}
          job={job}
          userId={userId}
          config={config}
          events={events}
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
        {content}
      </ForkProviders>
    </JobDetailProviders>
  );
}
