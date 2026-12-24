'use client';

import { useT } from '@/components/providers';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  describeCurrentTurn,
  describeHistoryTurns,
  sameNavigationEntries,
  toNavigationEntry,
  type ConversationTurnNavigationEntry,
} from '../conversation/conversationTurnNavigation';
import { offersFork } from '../fork/forkAvailability';
import type { AgentJob } from '../types';
import { shouldHoldReading } from '../conversation/readingPosition';
import { useConversationScroll } from '../conversation/useConversationScroll';
import type { JobDetailPanels } from './useJobDetailPanels';

/** Shared turn descriptions, navigation announcements, and reader-controlled scrolling. */
export function useJobConversation({
  job,
  panels,
  attemptNo,
  liveAttempt,
  setAttemptNo,
}: {
  job: AgentJob;
  panels: JobDetailPanels;
  attemptNo: number;
  liveAttempt: number;
  setAttemptNo: (attemptNo: number) => void;
}) {
  const t = useT();
  const { tab, subagent, wideLayout, workspaceOpen, inspector } = panels;
  const currentAttemptNo = job.currentAttemptNo;
  const historicalRows = job.historyTurns;
  const historyTurns = useMemo(
    () => describeHistoryTurns({ historyTurns: historicalRows }),
    [historicalRows],
  );
  // Cut once: a stored turn's preview does not change while the newest turn streams.
  const historyEntries = useMemo(
    () => historyTurns.map((turn) => toNavigationEntry(turn)),
    [historyTurns],
  );
  const { rewindAnchors, currentRewindAnchor } = useMemo(() => {
    let previous: string | undefined;
    const rewindAnchors = historyTurns.map((turn) => {
      const anchor = previous;
      if (offersFork(turn)) previous = turn.jobId;
      return anchor;
    });
    return { rewindAnchors, currentRewindAnchor: previous };
  }, [historyTurns]);
  const currentTurn = useMemo(
    () => describeCurrentTurn(job, { attemptNo, currentAttemptNo }),
    [job, attemptNo, currentAttemptNo],
  );
  const visibleEvents = currentTurn.events;
  // The page gets a rebuilt job per streamed event; keeping the entries' identity spares the rail's
  // marks a rebuild.
  const previousEntriesRef = useRef<ConversationTurnNavigationEntry[]>([]);
  const navigationEntries = useMemo(() => {
    const fresh = [
      ...historyEntries,
      toNavigationEntry(currentTurn, { attemptNo, currentAttemptNo }),
    ];
    const previous = previousEntriesRef.current;
    if (sameNavigationEntries(previous, fresh)) return previous;
    previousEntriesRef.current = fresh;
    return fresh;
  }, [attemptNo, currentAttemptNo, currentTurn, historyEntries]);
  const turnKeys = useMemo(() => navigationEntries.map((entry) => entry.key), [navigationEntries]);
  const scroll = useConversationScroll({
    turnKeys,
    conversationKey: job.threadId,
    live: job.state === 'running' || job.state === 'queued',
    active:
      tab === 'chat' && subagent === null && (wideLayout || !(workspaceOpen || inspector !== null)),
  });
  // Announced only for a jump the reader asked for, never for a streamed event.
  const [announcedTurn, setAnnouncedTurn] = useState<string | null>(null);
  const jumpToTurn = useCallback(
    (key: string) => {
      const entry = navigationEntries.find((candidate) => candidate.key === key);
      setAnnouncedTurn(
        entry === undefined ? null : t('turnNavigation.turn', { turn: entry.displayNo }),
      );
      scroll.jumpToTurn(key);
    },
    [navigationEntries, scroll, t],
  );
  // What the live region says: where the reader's last jump landed, or that it could not land.
  const navigationNotice =
    scroll.unavailableKey === null ? (announcedTurn ?? '') : t('turnNavigation.unavailable');
  // A run the reader switches to is a fixed snapshot, so stop following. The selection also moves
  // by itself when a turn starts or a retry arrives, and that must keep following the newest
  // output.
  const attemptSelection = useRef({ jobId: job.id, attemptNo });
  const chosenAttemptRef = useRef<number | null>(null);
  useEffect(() => {
    const previous = attemptSelection.current;
    attemptSelection.current = { jobId: job.id, attemptNo };
    if (
      !shouldHoldReading(previous, attemptSelection.current, chosenAttemptRef.current, liveAttempt)
    )
      return;
    chosenAttemptRef.current = null;
    scroll.holdReading();
    // `scroll` changes identity on every measurement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attemptNo, job.id, liveAttempt]);

  const selectAttempt = (next: number) => {
    chosenAttemptRef.current = next;
    setAttemptNo(next);
  };
  return {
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
  };
}
