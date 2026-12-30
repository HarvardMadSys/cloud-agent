'use client';

import { useMemo } from 'react';

import { rowOpener } from '@/components/features/admin/list/listKeyboard';
import { listTime } from '@/components/features/admin/list/listTime';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import type { AdminAttemptTrajectory } from '@/lib/api/adminRuns';
import type { AdminStartup } from '@/lib/api/adminStartups';

import { useAdminView } from '../../adminKept';
import { DETAIL_LINK, LINK_REACH } from '../../console';
import { isolationName } from '../../isolation';
import { ReadNotice } from '../../ReadNotice';
import { startup, startupStages } from '../../reads/startups';
import { ServerName } from '../../serverName';
import { useHostNames } from '../../serverNames';
import { Time, TimeWithUtc } from '../../shared';
import { useAdminRead } from '../../useAdminRead';
import { DrawerOutline, RawRecord, To } from '../drawerParts';
import { milliseconds } from '../present';
import { Timeline, TIMELINE_LABEL } from '../Timeline';
import { agentLine, turnLine } from './presentStartups';
import { ACTIONS, pathWords } from './startupNames';
import { STARTUPS } from './StartupList';
import { StartupDuration, StartupResult } from './startupParts';
import { isStarting, useStartupPoll } from './startupPoll';
import { isUnderWay, startupTimeline } from './startupTimeline';

const TIMELINE_ABOUT = (
  <>
    <p>From a server taking the turn to the prompt reaching the agent.</p>
    <p>
      Each bar is where its stage lies in the startup. Stages can run at the same time, so they do
      not add up to it. They are recorded in whole milliseconds.
    </p>
  </>
);

/** A length of the timeline, which is given in microseconds. */
const format = (us: number | null) => milliseconds(us === null ? null : us / 1_000);

interface OpenStartup {
  attemptId: number;
  /** The same startup, where the list has it. It is shown at once, and read again if it is open. */
  listed: AdminStartup | undefined;
  /** The list may still bring it, so it is not asked for by itself. */
  listing: boolean;
  /** The turn that the link named. */
  turn: string | null;
  onDenied: () => void;
  refreshKey: number;
}

/**
 * The startup. The list has it as it was when that was read, so one that was open then is read by
 * itself, as one is that is not listed.
 */
function useOwn({ attemptId, listed, listing, onDenied, refreshKey }: OpenStartup) {
  const alone = listed ? listed.state === 'open' : !listing;
  const view = useAdminView(startup, attemptId);
  const own = useAdminRead(view, refreshKey, onDenied, alone);
  const found = (alone ? own.data?.startup : null) ?? listed ?? null;
  return {
    alone,
    view,
    own,
    found,
    /** No startup was recorded for the run. */
    none: alone && own.data !== null && found === null,
  };
}

/** The startup and its stages, both read again while it is under way. */
function useStartup(open: OpenStartup) {
  const { attemptId, listing, turn, onDenied, refreshKey } = open;
  const { alone, view, own, found, none } = useOwn(open);
  const job = found?.job_id ?? turn;
  const stagesView = useAdminView(startupStages, job ?? '', attemptId);
  const stages = useAdminRead(stagesView, refreshKey, onDenied, job !== null);
  const run = stages.data;
  const goesOn = isStarting(found, run) || isUnderWay(run);
  useStartupPoll(view, own, goesOn && alone);
  useStartupPoll(stagesView, stages, goesOn && job !== null);
  // What is above the stages comes first: it would push them down. The list's row of one that was
  // open is of when the list was read, and the stages are of now, so its own answer comes first.
  const told = alone ? own.answered && !none : found !== null;
  const missing = found === null || !told || run === null;
  const reading = listing || own.loading || stages.loading;
  return { own, stages: told ? stages : null, found, none, loading: !none && missing && reading };
}

/** The startup of one run of a turn: what it did, and where its time went. */
export function StartupDrawer({ onClose, ...open }: OpenStartup & { onClose: () => void }) {
  const { attemptId } = open;
  const { own, stages, found, none, loading } = useStartup(open);
  // `j` and `k` show another startup in the same drawer.
  const opener = useMemo(
    () => rowOpener(String(attemptId), STARTUPS.list, `#${STARTUPS.heading}`),
    [attemptId],
  );
  return (
    <Drawer
      title={found?.path ? `Startup · ${pathWords(found.path)}` : 'Startup'}
      description={
        found ? <Time value={found.started_at}>{listTime(found.started_at)}</Time> : undefined
      }
      onClose={onClose}
      returnFocus={opener}
      lang="en"
    >
      <div key={attemptId} className="flex flex-col gap-5">
        <ReadNotice error={own.error} stale={own.stale} onRetry={own.retry} />
        {none ? (
          <p className="text-sm text-secondary">No startup was recorded for this run.</p>
        ) : null}
        {found ? <StartupFacts of={found} /> : null}
        {stages ? (
          <ReadNotice error={stages.error} stale={stages.stale} onRetry={stages.retry} />
        ) : null}
        {stages?.data ? <Breakdown of={stages.data} found={found} /> : null}
        {loading ? <DrawerOutline rows={found ? 6 : 10} label="Loading the startup…" /> : null}
      </div>
    </Drawer>
  );
}

function StartupFacts({ of }: { of: AdminStartup }) {
  const servers = useHostNames();
  return (
    <Facts look="drawer">
      <Fact label="Duration">
        <StartupDuration of={of} />
      </Fact>
      <Fact label="Result">
        <StartupResult state={of.state} />
      </Fact>
      <Fact label="Task">
        <To href={`/admin/sessions/${encodeURIComponent(of.thread_id)}`}>{of.thread_id}</To>
      </Fact>
      <Fact label={turnLine(of)}>
        <To href={`/admin/runs/${encodeURIComponent(of.job_id)}`}>{of.job_id}</To>
      </Fact>
      <Fact label="Server">
        {of.host === null ? (
          'No server'
        ) : (
          <ServerName
            host={of.host}
            given={servers.get(of.host)}
            reported={of.physical_host}
            link
            className={`${DETAIL_LINK} ${LINK_REACH}`}
          />
        )}
      </Fact>
      <Fact label="Agent">{agentLine(of.runtime, of.runtime_version)}</Fact>
      <Fact label="Isolation">
        <span title={of.execution_profile}>{isolationName(of.execution_profile)}</span>
      </Fact>
      {ACTIONS.map(({ key, label, names }) => {
        const action = of[key];
        return action === null ? null : (
          <Fact key={key} label={label}>
            <span title={action}>{names[action] ?? action}</span>
          </Fact>
        );
      })}
      <Fact label="Started">
        <TimeWithUtc value={of.started_at} />
      </Fact>
    </Facts>
  );
}

function Breakdown({
  of: trajectory,
  found,
}: {
  of: AdminAttemptTrajectory;
  found: AdminStartup | null;
}) {
  const timeline = useMemo(() => startupTimeline(trajectory), [trajectory]);
  return (
    <>
      <Section level={3} title={TIMELINE_LABEL} about={TIMELINE_ABOUT} ruled={false}>
        {timeline ? (
          <Timeline {...timeline} format={format} />
        ) : (
          <p className="mt-2 text-[13px] text-secondary">No stage of it is kept.</p>
        )}
        {trajectory.spans_cut ? (
          <p className="mt-2 text-[13px] text-secondary">It had more stages than are kept.</p>
        ) : null}
      </Section>
      <RawRecord of={found ? { startup: found, trajectory } : trajectory} />
    </>
  );
}
