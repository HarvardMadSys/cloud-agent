'use client';

import { KEYBOARD_INPUT_SELECTOR, isFreshEscape } from '@/lib/keyboardShortcuts';
import { memo, useEffect, useMemo, useRef, useState } from 'react';

import type { AgentConfigApi, AgentJobApi } from '@/lib/api/agents';
import { useT } from '@/components/providers/LocaleProvider';
import { latestAttempt, latestJob } from '../conversationJob';
import { useAttachments } from '../attachments/useAttachments';
import { readSideChatDraft, sideChatDraftKey, storeSideChatDraft } from './sideChatDraft';
import { describeConversationTurns } from './conversationTurnNavigation';
import { useOfferedEffort } from '../composer/effort';
import { isModelUnavailable, turnChoice, turnModelPicker } from '../composer/modelSource';
import { NativeQuestionPrompt } from './NativeQuestionPrompt';
import { PendingMessageQueue } from '../composer/PendingMessageQueue';
import { BackToBottom } from './TurnNavigator';
import type { AgentJob } from '../types';
import { useAgentJob } from '../useAgentJob';
import { markConversationRead } from '../sidebar/useConversationReadState';
import { useConversationScroll } from './useConversationScroll';
import { usePendingMessages } from '../composer/usePendingMessages';
import { sideChatFailure, useSideChatSession, type SideChatSource } from './useSideChatSession';
import { usePageVisible } from './usePageVisible';
import { useSideChatSend } from './useSideChatSend';
import { liveTurnOf, sideChatReview, sideChatTurnState } from './sideChatState';
import { SideChatComposer } from './SideChatComposer';
import { SideChatNotices } from './SideChatNotices';
import { SideChatTranscript } from './SideChatTranscript';
import type { TranscriptPresentation } from './transcriptPresentation';
import type { SideChatTab } from '../workspace/useWorkspaceTabs';
import { useMountedRef } from '@/lib/useMountedRef';
import { ScrollArea } from '@/components/ui/ScrollArea';

interface SideChatProps {
  sourceJob: SideChatSource &
    Pick<AgentJob, 'model' | 'modelConnectionId' | 'reasoningEffort' | 'runtime'>;
  sourceJobs: AgentJobApi[];
  userId?: string;
  config: AgentConfigApi | null;
  active: boolean;
  tab: SideChatTab;
  /** The level the task's own Chat shows. */
  presentation?: TranscriptPresentation;
}

function SideChatBoundary(props: SideChatProps) {
  // A main follow-up keeps this instance; another conversation or account cannot reuse its draft,
  // stream, or pending request.
  return (
    <SideChatContent
      key={`${props.userId ?? 'signed-out'}:${props.sourceJob.threadId}:${props.tab.id}`}
      {...props}
    />
  );
}
export const SideChat = memo(SideChatBoundary);

function SideChatContent({
  sourceJob,
  sourceJobs,
  userId,
  config,
  active: selected,
  tab,
  presentation,
}: SideChatProps) {
  const visible = usePageVisible();
  const active = selected && visible;
  const t = useT();
  const attachments = useAttachments(t, config?.attachment_limits);
  const { reset: resetAttachments } = attachments;
  const { session, status, error, recoverable, retry, restart, advance } = useSideChatSession(
    sourceJob,
    userId,
    active,
    sourceJobs,
    tab,
  );
  const {
    job,
    threadJobs,
    history,
    loading,
    error: loadError,
    reload,
  } = useAgentJob(session?.jobId ?? '', { active, hideForkedHistory: true });
  const draftKey = sideChatDraftKey(userId, sourceJob.threadId, tab.id);
  const [draft, setDraft] = useState(() => readSideChatDraft(draftKey));
  const [model, setModel] = useState(() => turnChoice(sourceJob));
  const [effort, setEffort] = useState(sourceJob.reasoningEffort ?? '');
  const [submitting, setSubmitting] = useState(false);
  const [stopping, setStopping] = useState(false);
  // A `sideChat.*` key or the service's words, translated as it is shown.
  const [actionError, setActionError] = useState<string | null>(null);
  const [sendWhenReady, setSendWhenReady] = useState(false);
  const pickedModel = useRef(false);
  const pickedEffort = useRef(false);
  const modelInitialized = useRef(false);
  const submission = useRef(false);
  const stopRequested = useRef(false);
  const mounted = useMountedRef();

  useEffect(() => {
    storeSideChatDraft(draftKey, draft);
  }, [draft, draftKey]);

  const { belongsToSide, current, ready, running, unavailable } = sideChatTurnState({
    session,
    job,
    sourceJob,
    status,
    loading,
    loadError,
  });
  // Messages sent while the side chat's turn runs wait here. Reloading finds the turn one of them
  // became, which the effect below follows.
  const queue = usePendingMessages({
    threadId: session?.threadId,
    active: active && running,
    onSent: () => reload(),
  });

  useEffect(() => {
    if (!current || modelInitialized.current) return;
    modelInitialized.current = true;
    if (!pickedModel.current) setModel(turnChoice(current));
    if (!pickedEffort.current && !pickedModel.current) setEffort(current.reasoningEffort ?? '');
  }, [current]);

  const runtime = current?.runtime ?? sourceJob.runtime;
  const effortChoice = useOfferedEffort(
    config,
    runtime,
    model.model,
    model.connectionId,
    effort,
    setEffort,
  );
  const inheritedTurn = current ?? sourceJob;
  const picker = turnModelPicker(config, runtime, model, setModel, t, turnChoice(inheritedTurn));
  const modelUnavailable = isModelUnavailable(config, runtime, model);

  useEffect(() => {
    if (running) return;
    stopRequested.current = false;
    setStopping(false);
  }, [running]);

  // Turns submitted to the child elsewhere, such as its own page, are followed; never the
  // source's.
  useEffect(() => {
    if (!ready || !session) return;
    const latest = latestJob(threadJobs);
    if (latest && latest.id !== session.jobId) {
      try {
        if (!advance(latest)) setActionError('sideChat.invalidChild');
      } catch (cause) {
        setActionError(sideChatFailure(cause, 'sideChat.openFailed'));
      }
    }
  }, [advance, ready, session, threadJobs]);

  const turns = useMemo(() => {
    if (!belongsToSide || !job) return [];
    // Only this pane hides the copied turns; they remain in the native child and the server's
    // history.
    const own = new Set(
      threadJobs
        .filter((row) => row.thread_id === session?.threadId && !row.forked_from_job_id)
        .map((row) => row.id),
    );
    return describeConversationTurns(job, { attemptNo: latestAttempt(job) })
      .filter((turn) => own.has(turn.jobId))
      .map((turn, index) => ({ ...turn, displayNo: index + 1 }));
  }, [belongsToSide, job, session?.threadId, threadJobs]);
  const turnKeys = useMemo(() => turns.map((turn) => turn.key), [turns]);
  const liveTurn = liveTurnOf(current, turns);
  const { completedReview, canFixReview } = sideChatReview({
    tab,
    session,
    current,
    turns,
    threadJobs,
    ready,
    unavailable,
    submitting,
    queue,
  });
  const scroll = useConversationScroll({
    conversationKey: session?.threadId ?? 'side-chat-preparing',
    turnKeys,
    active,
  });

  const readJob = useRef(current);
  readJob.current = current;
  useEffect(() => {
    const current = readJob.current;
    if (!active || !ready || !current || !userId) return;
    markConversationRead(
      {
        key: current.threadId,
        job: current,
        jobIds: [current.id],
        archived: Boolean(current.archivedAt),
        lastActivityAt: null,
      },
      userId,
    );
  }, [
    active,
    current?.id,
    current?.state,
    current?.conversationState,
    current?.currentAttemptId,
    ready,
    userId,
  ]);

  const { send, fixReview, stop } = useSideChatSend({
    ready,
    status,
    current,
    session,
    unavailable,
    modelUnavailable,
    running,
    canFixReview,
    draft,
    setDraft,
    model,
    effort,
    attachments,
    queue,
    advance,
    reload,
    scroll,
    submission,
    stopRequested,
    mounted,
    setSubmitting,
    setStopping,
    setActionError,
    sendWhenReady,
    setSendWhenReady,
  });

  useEffect(() => {
    if (!active) return;
    const onEscape = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      const ownsFocus =
        target === document.body ||
        target?.closest('[data-side-chat-id]')?.getAttribute('data-side-chat-id') === tab.id;
      if (!isFreshEscape(event) || !ownsFocus || target?.closest(KEYBOARD_INPUT_SELECTOR)) return;
      event.preventDefault();
      void stop();
    };
    window.addEventListener('keydown', onEscape, true);
    return () => window.removeEventListener('keydown', onEscape, true);
  }, [active, stop, tab]);
  useEffect(() => {
    const clear = (event: Event) => {
      if ((event as CustomEvent).detail === userId) {
        setDraft('');
        resetAttachments();
      }
    };
    window.addEventListener('agents:side-chat-drafts-cleared', clear);
    return () => window.removeEventListener('agents:side-chat-drafts-cleared', clear);
  }, [resetAttachments, userId]);
  return (
    <section
      aria-label={t('sideChat.region')}
      onKeyDown={(event) => {
        if (
          !isFreshEscape(event) ||
          (event.target instanceof Element && event.target.closest(KEYBOARD_INPUT_SELECTOR))
        )
          return;
        event.preventDefault();
        void stop();
      }}
      className="flex h-full min-h-0 flex-col"
    >
      {current ? (
        <NativeQuestionPrompt
          threadId={current.threadId}
          jobId={current.id}
          attemptId={current.currentAttemptId}
          active={selected && current.state === 'running' && !unavailable}
        />
      ) : null}
      <ScrollArea
        ref={scroll.containerRef}
        label={t('sideChat.messages')}
        className="flex flex-1 flex-col [overflow-anchor:none]"
      >
        <SideChatTranscript
          history={history}
          active={active}
          turns={turns}
          liveTurn={liveTurn}
          current={current}
          presentation={presentation}
        />
        <div ref={scroll.composerRef} className="sticky bottom-0 bg-white p-3 dark:bg-gray-900">
          {scroll.awayFromBottom ? (
            <div className="mb-2 flex justify-end">
              <BackToBottom hasNewContent={scroll.hasNewContent} onReturn={scroll.returnToBottom} />
            </div>
          ) : null}
          <PendingMessageQueue queue={queue} disabled={unavailable} />
          {completedReview ? (
            <div className="mb-2 flex justify-end">
              <button
                type="button"
                title={t('review.fixHint')}
                disabled={!canFixReview && !submitting}
                aria-disabled={submitting}
                aria-busy={submitting}
                onClick={() => void fixReview()}
                className="ui-button ui-button-primary ui-button-held text-[13px]"
              >
                {t(submitting ? 'review.fixing' : 'review.fix')}
              </button>
            </div>
          ) : null}
          <SideChatComposer
            send={send}
            attachments={attachments}
            setActionError={setActionError}
            draft={draft}
            setDraft={setDraft}
            userId={userId}
            ready={ready}
            unavailable={unavailable}
            submitting={submitting}
            picker={picker}
            pickedModel={pickedModel}
            pickedEffort={pickedEffort}
            model={model}
            effort={effort}
            effortChoice={effortChoice}
            config={config}
            modelUnavailable={modelUnavailable}
            running={running}
            stopping={stopping}
            stop={stop}
            active={active}
            status={status}
          />
          <SideChatNotices
            status={status}
            sendWhenReady={sendWhenReady}
            unavailable={unavailable}
            current={current}
            draft={draft}
            setDraft={setDraft}
            attachments={attachments}
            resetAttachments={resetAttachments}
            error={error}
            loadError={loadError}
            actionError={actionError}
            recoverable={recoverable}
            restart={restart}
            retry={retry}
            reload={reload}
          />
        </div>
      </ScrollArea>
    </section>
  );
}
