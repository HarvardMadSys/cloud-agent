'use client';

import { useEffect } from 'react';
import { whenIdle } from '@/lib/whenIdle';
import { usePrepareThreadContext } from '../context/threadContextData';
import { DeferredActivityList } from '../conversation/DeferredActivityList';
import { DeferredSubagentConversation } from '../conversation/DeferredSubagentConversation';
import { ContextView, GitPanel, TrajectoryView } from './LazyPanels';
import type { JobDetailPanels } from './useJobDetailPanels';

/**
 * Loads the code of the other views, of Changes, and of what opens from Chat (the to-dos and a
 * subagent's conversation), once the page has read its conversation and is idle.
 */
export function usePreloadedViews(ready: boolean): void {
  useEffect(() => {
    if (!ready) return undefined;
    return whenIdle(() => {
      TrajectoryView.preload();
      ContextView.preload();
      GitPanel.preload();
      // Opening one downloads again, and shows a failure then.
      DeferredActivityList.load().catch(() => undefined);
      DeferredSubagentConversation.load().catch(() => undefined);
    });
  }, [ready]);
}

/** Starts what a view needs, for a reader who points at its tab or moves focus to it. */
export function usePrepareView(): (view: JobDetailPanels['tab']) => void {
  const prepareContext = usePrepareThreadContext();
  return (view) => {
    if (view === 'trajectory') TrajectoryView.preload();
    if (view !== 'context') return;
    ContextView.preload();
    prepareContext?.();
  };
}
