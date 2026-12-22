'use client';

import { useEffect } from 'react';
import { whenIdle } from '@/lib/whenIdle';
import { usePrepareThreadContext } from '../context/threadContextData';
import { ContextView, TrajectoryView } from './LazyPanels';
import type { JobDetailPanels } from './useJobDetailPanels';

/** Loads the code of the other views once the page has read its conversation and is idle. */
export function usePreloadedViews(ready: boolean): void {
  useEffect(() => {
    if (!ready) return undefined;
    return whenIdle(() => {
      TrajectoryView.preload();
      ContextView.preload();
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
