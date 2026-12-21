'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { JobComposer } from './job-detail/JobComposer';
import { JobDetailHeader } from './job-detail/JobDetailHeader';
import { JobDetailProviders } from './job-detail/JobDetailProviders';
import { JobDetailSidePanels } from './job-detail/JobDetailSidePanels';
import { JobSubagentPane, useSubagentPane } from './job-detail/JobSubagentPane';
import { JobTranscript } from './job-detail/JobTranscript';
import { ContextView, TrajectoryView } from './job-detail/LazyPanels';
import { useJobConversation } from './job-detail/useJobConversation';
import { useJobDetailPanels } from './job-detail/useJobDetailPanels';
import { useJobRunActions } from './job-detail/useJobRunActions';
import { useSignInAgain } from './job-detail/useSignInAgain';
import { useTerminalWorkspaceReady } from './job-detail/terminalWorkspaceReady';
import { useActivityWindow, useActivityWindowEscape } from './job-detail/JobActivityWindow';
import { useFollowUpSend } from './job-detail/useFollowUpSend';
import { useFollowUpState } from './job-detail/useFollowUpState';
import { useOpenSubagent } from './job-detail/useOpenSubagent';
import { questionTurnOf } from './job-detail/questionTurn';
import { useT } from '@/components/providers';
import { useMountedRef } from '@/lib/useMountedRef';

import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { ActivityWindow } from './conversation/ActivityWindow';
import { SubagentLinks } from './conversation/SubagentSwitch';
import { FloatingActivityWindow } from './conversation/FloatingActivityWindow';
import { SubagentConversation } from './conversation/SubagentConversation';
import { BackToBottom, TurnRail } from './conversation/TurnNavigator';
import { turnActivityOverview } from './conversation/activityOverview';
import { codeReviewPrompt } from './conversation/codeReview';
import { hasLostContext } from './conversationJob';
import { useFirstRun } from './firstRun';
import { mcpBlockedReason } from './mcp/useComposerMcp';
import { createRecordedOutputsSelector } from './conversation/recordedTurnOutputs';
import { changesMode, useTranscriptPresentation } from './conversation/transcriptPresentation';
import type { AgentJob } from './types';
import { useComposerDraftStore } from './composer/useComposerDraft';

const EMPTY_STORED_EVENTS: (AgentJobEventApi | AgentThreadEventApi)[] = [];
const EMPTY_THREAD_JOBS: AgentJobApi[] = [];

// The rail needs room to sit beside the text rather than over it, and a band
// tall enough that its marks mean something. Otherwise the transcript keeps
// its normal scrolling, without adding a second navigation surface.
const RAIL_MIN_COLUMN_WIDTH = 720;
const RAIL_MIN_READING_HEIGHT = 200;
const RAIL_MAX_HEIGHT = 420;
const RAIL_BAND_MARGIN = 64;
const BACK_TO_BOTTOM_INSET = 16;

/** Coordinates conversation requests and composes the focused job-detail views. */
export function JobDetail({
  job,
  userId,
  events = EMPTY_STORED_EVENTS,
  threadJobs = EMPTY_THREAD_JOBS,
  onReload,
}: {
  job: AgentJob;
  userId?: string;
  /** The stored stream, for the trajectory tab. Absent in fixtures. */
  events?: (AgentJobEventApi | AgentThreadEventApi)[];
  /** The conversation's turn rows, so Run details can describe a past turn. */
  threadJobs?: AgentJobApi[];
  onReload?: () => void;
}) {
  const t = useT();
  const threadId = job.threadId;
  const panels = useJobDetailPanels({ job, userId, events, threadJobs });
  const {
    tab,
    setTab,
    subagent,
    setSubagent,
    setWorkspaceOpen,
    workspaceTabs,
    activityToggleRef,
    inspector,
    setInspector,
    focusJobId,
    trajectoryQuery,
    setTrajectoryQuery,
    layoutContainerRef,
    selectStep,
    openRun,
  } = panels;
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
  const { actionError, setActionError, setWatchPrAcceptedJobId } = followUp;
  const { config } = settings;
  const runActions = useJobRunActions({ job, userId, onReload, onError: setActionError });
  const { stopping, forking, stop, forkFrom, canForkWorkspace, canForkCurrent, canReview } =
    runActions;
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

  useEffect(() => setWatchPrAcceptedJobId(null), [job.id, setWatchPrAcceptedJobId]);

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
  const subagentPane = useSubagentPane({
    panels,
    overview: activityOverview,
    events,
    threadJobs,
    jobId: currentTurn.jobId,
    holdReading: scroll.holdReading,
  });
  const activity = useActivityWindow({ panels, subagentPane });
  const { hasActivity, activityVisible, closeActivity, toggleActivity } = activity;
  const subagentView = useOpenSubagent({
    panels,
    currentTurn,
    historyTurns,
    events,
    threadJobs,
    t,
  });
  const { openSubagent, openSubagentJobId, subagentEvents, showingSubagent } = subagentView;
  const { subagentOfCall, trajectorySubagents, shownTrajectorySteps } = subagentView;
  useActivityWindowEscape(activity, panels);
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
  const showRail =
    tab === 'chat' &&
    !showingSubagent &&
    !activityVisible &&
    navigationEntries.length > 1 &&
    scroll.viewport.width >= RAIL_MIN_COLUMN_WIDTH &&
    scroll.viewport.readingHeight >= RAIL_MIN_READING_HEIGHT &&
    scroll.viewport.finePointer;
  const composerHeight = scroll.viewport.composerHeight;

  const content = (
    <section className="flex h-full min-h-0 flex-col bg-surface">
      <JobDetailHeader
        panels={panels}
        job={job}
        title={title}
        canForkCurrent={canForkCurrent}
        forking={forking}
        onFork={() => void forkFrom(job.id)}
        onRename={setTitle}
        presentation={presentation}
        onPresentationChange={(change) => {
          if (changesMode(presentation, change)) scroll.holdReading();
          setPresentation(change);
        }}
        hasActivity={hasActivity}
        activityVisible={activityVisible}
        activityToggleRef={activityToggleRef}
        toggleActivity={toggleActivity}
        subagentPane={subagentPane}
        stopping={stopping}
        onStop={() => void stop()}
      />

      <div ref={layoutContainerRef} className="flex min-h-0 flex-1 overflow-hidden">
        {/* The rail's positioning layer: a sibling of the scroller, so it never
            adds to the transcript's scrollHeight, and inside the Chat column,
            so it stays beside the conversation when the workspace opens. */}
        <div className="relative flex min-w-0 flex-1">
          <div
            ref={scroll.containerRef}
            role="region"
            aria-label={t('conversationPage.progress')}
            // A scrollable region belongs in the tab order: without it the
            // transcript can only be scrolled by focusing something inside it,
            // and the one thing this feature must never do is move a reader
            // who is looking somewhere else.
            tabIndex={0}
            className="flex min-w-0 flex-1 flex-col overflow-y-auto overscroll-y-none [overflow-anchor:none] focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-crimson/40"
          >
            {/* The rail is an overlay, so the text gives back the width it
                occupies rather than running underneath the marks. The
                trajectory is a wide table of steps, so it keeps the width the
                inspector is not holding instead of a reading column. */}
            <div
              className={`flex w-full flex-1 flex-col pb-4 pt-4 ${
                tab !== 'chat' ? 'px-4' : `mx-auto max-w-4xl ${showRail ? 'pl-4 pr-10' : 'px-4'}`
              }`}
            >
              {tab === 'context' ? (
                <ContextView job={job} onOpenPoint={panels.openContextPoint} onOpenTurn={openRun} />
              ) : tab === 'trajectory' ? (
                <div className="flex-1">
                  <TrajectoryView
                    events={events}
                    jobs={threadJobs}
                    steps={shownTrajectorySteps}
                    query={trajectoryQuery}
                    onQueryChange={setTrajectoryQuery}
                    subagents={trajectorySubagents}
                    subagentFilter={
                      openSubagent && subagent ? JSON.stringify([subagent.jobId, subagent.key]) : ''
                    }
                    onSubagentFilterChange={panels.setSubagentFilter}
                    selectedKey={inspector?.kind === 'step' ? inspector.stepKey : null}
                    onSelectStep={selectStep}
                    onOpenRun={openRun}
                    focusJobId={focusJobId}
                  />
                </div>
              ) : openSubagent ? (
                <SubagentConversation
                  agent={openSubagent}
                  events={subagentEvents}
                  jobId={openSubagentJobId ?? job.id}
                  presentation={presentation.mode}
                  onBack={() => setSubagent(null)}
                  onInspectEvent={events.length > 0 ? panels.inspectTranscriptEvent : undefined}
                />
              ) : (
                <SubagentLinks.Provider value={subagentOfCall}>
                  <JobTranscript
                    panels={panels}
                    job={job}
                    historyTurns={historyTurns}
                    currentTurn={currentTurn}
                    presentation={presentation.mode}
                    hasStoredEvents={events.length > 0}
                    rewindAnchors={rewindAnchors}
                    currentRewindAnchor={currentRewindAnchor}
                    canForkWorkspace={canForkWorkspace}
                    canForkCurrent={canForkCurrent}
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
                    outgoing={outgoing.shown}
                  />
                </SubagentLinks.Provider>
              )}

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
                todo={{ overview: activityOverview, open: activityVisible, toggle: toggleActivity }}
                view={showingSubagent ? 'subagent' : tab}
              />
            </div>
          </div>

          <FloatingActivityWindow visible={activityVisible} bottom={composerHeight + 64}>
            {(moveHandleProps, maximize) => (
              <ActivityWindow
                moveHandleProps={moveHandleProps}
                maximize={maximize}
                overview={subagentPane.windowOverview}
                turnNo={currentTurn.displayNo}
                attemptNo={attemptNo}
                onClose={closeActivity}
                openSubagentKey={
                  openSubagent && subagent?.jobId === currentTurn.jobId ? subagent.key : null
                }
                onOpenSubagent={(key) => {
                  setTab('chat');
                  setSubagent({ jobId: currentTurn.jobId, key });
                }}
              />
            )}
          </FloatingActivityWindow>

          {/* Above the transcript, below its composer and the page header:
              the design's order is body, rail preview, composer, header. */}
          {showRail ? (
            <div
              className="pointer-events-none absolute right-3 top-0 z-0 flex flex-col justify-center"
              style={{ bottom: composerHeight }}
            >
              <TurnRail
                entries={navigationEntries}
                activeKey={scroll.activeKey}
                onNavigate={jumpToTurn}
                maxHeightPx={Math.min(
                  RAIL_MAX_HEIGHT,
                  scroll.viewport.readingHeight - RAIL_BAND_MARGIN,
                )}
              />
            </div>
          ) : null}

          {tab === 'chat' && !showingSubagent ? (
            <div
              className="pointer-events-none absolute left-0 z-0 w-full max-w-full"
              style={{
                bottom: composerHeight + BACK_TO_BOTTOM_INSET,
                // Match the scroller's usable width, including when a native
                // scrollbar occupies space beside the conversation.
                width: scroll.viewport.width || undefined,
              }}
            >
              <div
                className={`mx-auto flex w-full max-w-4xl flex-col items-end gap-2 ${showRail ? 'pl-4 pr-10' : 'px-4'}`}
              >
                {/* One live region for both answers: where a jump landed, and
                  when it could not land at all. It is always in the DOM, since
                  a region added at the same moment as its text announces
                  nothing. */}
                <p
                  role="status"
                  aria-live="polite"
                  className={
                    scroll.unavailableKey === null
                      ? 'sr-only'
                      : 'rounded-full bg-white/95 px-3 py-1 text-xs text-gray-600 shadow-card dark:bg-gray-900/95 dark:text-gray-300'
                  }
                >
                  {navigationNotice}
                </p>
                {scroll.awayFromBottom ? (
                  <BackToBottom
                    hasNewContent={scroll.hasNewContent}
                    onReturn={scroll.returnToBottom}
                  />
                ) : null}
              </div>
            </div>
          ) : null}
        </div>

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
          terminalWorkspaceReady={terminalWorkspaceReady}
          onReview={canReview ? openReview : undefined}
          onWatchPr={canWatchPr ? () => void watchPr() : undefined}
          onSignedIn={signInAgain.signedIn}
        />
      </div>
    </section>
  );
  return <JobDetailProviders panels={panels}>{content}</JobDetailProviders>;
}
