import { useState } from 'react';

import type { AdminStartupSummary } from '@/lib/api/adminStartups';

import { useAdminView } from '../../adminKept';
import { startupSummary } from '../../reads/startups';
import { useAdminRead } from '../../useAdminRead';
import { whyNone } from './presentStartups';
import { useServerName } from './ServerSelect';
import {
  isNarrowed,
  namesOne,
  rangeOf,
  startupFilters,
  type StartupSelection,
} from './startupSelection';

type SummaryRead = Awaited<ReturnType<typeof startupSummary.read>>;

/** What the period of a selection came to. */
export type PeriodState =
  /** A link names a turn or a task, whose startups are listed from any time. */
  | { is: 'not counted' }
  | { is: 'unread'; error: string }
  | { is: 'too long' }
  | { is: 'empty'; why: string }
  /** `summary` is null while it is first read. */
  | { is: 'counted'; summary: AdminStartupSummary | null };

function stateOf(
  selection: StartupSelection,
  read: { data: SummaryRead | null; error: string | null },
  shown: SummaryRead | null,
  server: string | null,
): PeriodState {
  if (namesOne(selection)) return { is: 'not counted' };
  if (shown === null)
    return read.error === null
      ? { is: 'counted', summary: null }
      : { is: 'unread', error: read.error };
  const { summary } = shown;
  if (summary === null) return { is: 'too long' };
  const why = whyNone(summary, selection, server);
  return why === null ? { is: 'counted', summary } : { is: 'empty', why };
}

/**
 * The figures of the period, and those of what the selection leaves of it. The ones on screen stay
 * while those of another period are read.
 */
export function usePeriod(selection: StartupSelection, refreshKey: number, onDenied: () => void) {
  const range = rangeOf(selection);
  const server = useServerName(selection.server);
  const counted = !namesOne(selection);
  const narrowed = counted && isNarrowed(selection);
  const whole = useAdminRead(
    useAdminView(startupSummary, range, { host: selection.server ?? undefined }),
    refreshKey,
    onDenied,
    counted,
  );
  const part = useAdminRead(
    useAdminView(startupSummary, range, startupFilters(selection)),
    refreshKey,
    onDenied,
    narrowed,
  );
  const [last, setLast] = useState(whole.data);
  if (whole.data?.summary?.startups.count && whole.data !== last) setLast(whole.data);
  const shown = whole.data ?? (whole.loading ? last : null);
  return {
    state: stateOf(selection, whole, shown, server),
    whole,
    /** Of what the selection leaves. */
    held: narrowed ? part : whole,
  };
}
