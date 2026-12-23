'use client';

// Which columns the trend shows: a browsing window that follows the selection and new requests, and
// Overview over it.

import { useEffect, useRef, useState } from 'react';
import type { ContextPointApi } from '@/lib/api/agents';
import {
  clampWindow,
  columnOf,
  initialWindow,
  restoreBrowsingWindow,
  savedRangeOf,
  windowAround,
  type Granularity,
  type SavedRange,
  type TrendColumn,
} from './trendModel';

/**
 * The browsing window, and Overview as the whole conversation shown over it. Overview remembers the
 * columns that were being browsed and puts them back, translated to the current granularity and to
 * a request picked meanwhile.
 */
export function useTrendWindow({
  columns,
  points,
  selected,
  conversationKey,
  granularity,
}: {
  columns: TrendColumn[];
  points: ContextPointApi[];
  selected: number | null;
  conversationKey: string;
  granularity: Granularity;
}) {
  const n = columns.length;
  const [win, setWin] = useState(() => initialWindow(n));
  const [overview, setOverview] = useState(false);
  // The effects below read these refs, so that toggling Overview never looks like an append, a pick
  // or a granularity change.
  const overviewRef = useRef(overview);
  overviewRef.current = overview;
  const granularityRef = useRef(granularity);
  granularityRef.current = granularity;
  const columnsRef = useRef(columns);
  columnsRef.current = columns;
  const saved = useRef<SavedRange | null>(null);
  // A new conversation starts over.
  useEffect(() => {
    saved.current = null;
    setWin(initialWindow(columns.length));
    setOverview(false);
    // Not `columns.length`: an append must not discard the window saved before Overview was on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationKey]);
  // New requests show the latest, unless Overview is holding the whole history.
  useEffect(() => {
    if (!overviewRef.current) setWin(initialWindow(n));
  }, [n]);
  useEffect(() => {
    setWin(initialWindow(n));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [granularity]);
  // A request picked elsewhere is brought into view, by turn as the column that holds it. While
  // Overview is on, only the saved range moves. What counts is the request's identity: a change of
  // granularity remaps every column without anyone picking a request.
  const selectedAt = columnOf(columns, points, selected);
  const selectedAtRef = useRef(selectedAt);
  selectedAtRef.current = selectedAt;
  const latestRequest = points.at(-1)?.index ?? null;
  const latestRequestRef = useRef(latestRequest);
  latestRequestRef.current = latestRequest;
  const lastPick = useRef({ selected, latest: latestRequest });
  useEffect(() => {
    const previous = lastPick.current;
    const latestAdvanced =
      previous.latest !== latestRequestRef.current &&
      previous.selected === previous.latest &&
      selected === latestRequestRef.current;
    lastPick.current = { selected, latest: latestRequestRef.current };
    if (overviewRef.current) {
      const at = selectedAtRef.current;
      if (latestAdvanced || selected === null || at < 0) return;
      const current = restoreBrowsingWindow(
        saved.current,
        columnsRef.current,
        granularityRef.current,
      );
      const around = windowAround(current.from, current.to, at, columnsRef.current.length);
      if (around.from !== current.from || around.to !== current.to)
        saved.current = savedRangeOf(
          columnsRef.current,
          around.from,
          around.to,
          granularityRef.current,
        );
      return;
    }
    setWin((current) =>
      windowAround(current.from, current.to, selectedAtRef.current, columnsRef.current.length),
    );
    // Only an actual pick may move the window: not a refresh that rebuilds equal columns, nor a
    // change of mode or granularity.
  }, [selected]);
  const browsing = clampWindow(win.from, win.to, n);
  const shown = overview ? { from: 0, to: Math.max(0, n - 1) } : browsing;
  const toggleOverview = (next: boolean) => {
    if (next === overviewRef.current) return;
    if (next) {
      saved.current = savedRangeOf(columns, browsing.from, browsing.to, granularity);
    } else {
      setWin(restoreBrowsingWindow(saved.current, columns, granularity));
      saved.current = null;
    }
    setOverview(next);
  };
  return { ...shown, overview, toggleOverview, selectedAt };
}
