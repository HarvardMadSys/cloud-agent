'use client';

import { useCallback, useRef, useState } from 'react';

import { ListHead } from '@/components/features/admin/list/ListHead';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { RefreshButton } from '@/components/ui/RefreshButton';

import { useAdminView } from '../../adminKept';
import { PAGE_STACK } from '../../console';
import { Below } from '../../outlines';
import { Period } from '../../Period';
import { startups } from '../../reads/startups';
import { useCursorPages } from '../../useCursorPages';
import { TITLE, type ViewTabs } from '../MeasurementsHead';
import { PeriodFigures } from './PeriodFigures';
import { heldTo, type GroupSelection } from './presentStartups';
import { ServerSelect } from './ServerSelect';
import { StartupDrawer } from './StartupDrawer';
import { StartupList } from './StartupList';
import { startupListFilters } from './startupListFilters';
import {
  listFilters,
  namesOne,
  NOT_NARROWED,
  rangeOf,
  type StartupSelection,
} from './startupSelection';
import { StartupStages } from './StartupStages';
import { usePeriod } from './usePeriod';

const ABOUT = (
  <>
    <p>
      A startup runs from a server taking a turn to the prompt reaching the agent. Every run of a
      turn has one. The wait in the queue and the model’s first answer are not in it.
    </p>
    <p>
      Medians, percentiles, the shortest and the longest are of the startups that ended well. With
      few of them they are only rough figures.
    </p>
  </>
);

type Change = (patch: Partial<StartupSelection>) => void;

/** The startups of the selection. A turn's or a task's are listed from any time. */
function useStartups(selection: StartupSelection, refreshKey: number, onDenied: () => void) {
  const account = useSignedInAccount();
  const range = namesOne(selection) ? null : rangeOf(selection);
  const filters = listFilters(selection);
  return useCursorPages({
    first: useAdminView(startups, range, filters, null),
    refreshKey,
    next: (cursor) => startups.read(account, range, filters, String(cursor)),
    merge: (previous, next) => ({
      ...next,
      read_at: previous.read_at,
      startups: [...previous.startups, ...next.startups],
    }),
    onDenied,
  });
}

/** Null while they are counted, and undefined where they could not be. */
function totalsOf({ data, error }: ReturnType<typeof usePeriod>['held']) {
  return data ? data.summary?.startups : error === null ? null : undefined;
}

/** How the turns of a period started, read from the stages that every run records. */
export function StartupView({
  selection,
  change,
  tabs,
  onDenied,
}: {
  selection: StartupSelection;
  /** Pass a stable function. */
  change: Change;
  tabs: ViewTabs;
  onDenied: () => void;
}) {
  const [refreshKey, setRefreshKey] = useState(0);
  const { state, whole, held } = usePeriod(selection, refreshKey, onDenied);
  const list = useStartups(selection, refreshKey, onDenied);
  // Each takes the focus from a button that goes with what it changes.
  const title = useRef<HTMLHeadingElement>(null);
  const stages = useRef<HTMLHeadingElement>(null);
  const onGroup = useCallback(
    (group: GroupSelection) => {
      change({ ...group, state: null });
      stages.current?.scrollIntoView?.({ block: 'start' });
      stages.current?.focus({ preventScroll: true });
    },
    [change],
  );
  const onOpen = useCallback((id: string) => change({ startup: Number(id) }), [change]);
  const open = selection.startup;
  const counted = state.is !== 'not counted';
  /** What the filters offer: what the whole period has, or else what is listed. */
  const known = (counted ? whole.data?.summary?.groups : null) ?? list.page?.startups ?? [];
  return (
    <>
      <ListHead
        title={TITLE}
        titleRef={title}
        about={ABOUT}
        tabs={tabs}
        actions={
          <>
            {counted ? <Range selection={selection} change={change} /> : null}
            <RefreshButton
              busy={list.reading || whole.loading}
              onClick={() => setRefreshKey((value) => value + 1)}
              className="max-[480px]:ml-auto"
            />
          </>
        }
      />
      <PeriodFigures {...{ state, whole, selection, change, onGroup, title }} />
      {state.is === 'empty' ? null : (
        // What stands above can have any number of rows.
        <Below ready={!counted || whole.answered} className={PAGE_STACK}>
          {state.is === 'counted' ? (
            <StartupStages
              titleRef={stages}
              read={held}
              heldTo={heldTo(selection)}
              onAll={() => {
                change(NOT_NARROWED);
                stages.current?.focus({ preventScroll: true });
              }}
            />
          ) : null}
          <StartupList
            list={list}
            totals={state.is === 'counted' ? totalsOf(held) : undefined}
            fromAnyTime={!counted}
            state={selection.state}
            open={open === null ? null : String(open)}
            filters={startupListFilters(known, selection, change)}
            onState={(next) => change({ state: next })}
            onOpen={onOpen}
            onClear={() => change({ ...NOT_NARROWED, state: null, turn: null, task: null })}
          />
        </Below>
      )}
      {open === null ? null : (
        <StartupDrawer
          attemptId={open}
          listed={list.page?.startups.find((row) => row.attempt_id === open)}
          listing={list.loading}
          turn={selection.turn}
          onClose={() => change({ startup: null })}
          onDenied={onDenied}
          refreshKey={refreshKey}
        />
      )}
    </>
  );
}

/** What all of the page is of: a server and a period. */
function Range({ selection, change }: { selection: StartupSelection; change: Change }) {
  return (
    <>
      <ServerSelect host={selection.server} onChange={(server) => change({ server })} />
      <Period
        days={selection.days}
        window={selection}
        title="When the turns started"
        onChange={(days) => change({ days, since: null, until: null })}
      />
    </>
  );
}
