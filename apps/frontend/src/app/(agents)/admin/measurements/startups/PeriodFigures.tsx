import type { RefObject } from 'react';

import { ListStale } from '@/components/features/admin/list/ListHead';
import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { RetryNotice } from '@/components/ui/RetryNotice';

import { PERIODS } from '../../Period';
import type { GroupSelection } from './presentStartups';
import { StartupFigures } from './StartupFigures';
import { StartupGroups } from './StartupGroups';
import type { StartupSelection } from './startupSelection';
import type { PeriodState, usePeriod } from './usePeriod';

const DAY_MS = 86_400_000;

/** The figures of the whole period and its groups, or why it has none. */
export function PeriodFigures({
  state,
  whole: { data, error, loading, retry },
  selection,
  change,
  onGroup,
  title,
}: {
  state: PeriodState;
  whole: ReturnType<typeof usePeriod>['whole'];
  selection: StartupSelection;
  change: (patch: Partial<StartupSelection>) => void;
  /** Pass a stable function. */
  onGroup: (group: GroupSelection) => void;
  /** The page's title. It takes the focus from a button that is gone once it is pressed. */
  title: RefObject<HTMLHeadingElement | null>;
}) {
  if (state.is === 'not counted') return null;
  if (state.is === 'unread')
    return (
      <RetryNotice
        layout="center"
        className="py-10 text-sm"
        message="How turns started could not be read."
        detail={state.error}
        label="Try again"
        onRetry={() => {
          retry();
          title.current?.focus();
        }}
      />
    );
  if (state.is === 'too long')
    return (
      <TooLong
        selection={selection}
        onDays={(days) => {
          change({ days, since: null, until: null });
          title.current?.focus();
        }}
      />
    );
  return (
    <>
      {data && error !== null ? (
        <ListStale readAt={data.read_at} reason={error} busy={loading} onRetry={retry} />
      ) : null}
      {state.is === 'empty' ? (
        <EmptyState className="py-10 text-center text-sm">{state.why}</EmptyState>
      ) : (
        <>
          <StartupFigures summary={state.summary} busy={data === null} />
          <StartupGroups
            groups={data?.summary?.groups ?? null}
            selection={selection}
            loading={loading}
            onOpen={onGroup}
          />
        </>
      )}
    </>
  );
}

/** The period has more startups than are added up at once. */
function TooLong({
  selection: { days, since, until },
  onDays,
}: {
  selection: StartupSelection;
  onDays: (days: number) => void;
}) {
  const length = days ?? (Date.parse(until ?? '') - Date.parse(since ?? '')) / DAY_MS;
  const shorter = PERIODS.filter(({ value }) => Number(value) < length);
  return (
    <EmptyState as="div" className="flex flex-col items-center gap-3 py-10 text-center text-sm">
      <p role="status">
        This period has too many startups to add up.
        {shorter.length > 0 ? ' Choose a shorter one.' : null}
      </p>
      <div className="flex flex-wrap justify-center gap-2">
        {shorter.map(({ value, label }) => (
          <Button key={value} onClick={() => onDays(Number(value))}>
            {label}
          </Button>
        ))}
      </div>
    </EmptyState>
  );
}
