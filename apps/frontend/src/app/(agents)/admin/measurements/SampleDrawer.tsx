'use client';

import { useMemo } from 'react';

import { rowOpener } from '@/components/features/admin/list/listKeyboard';
import { listTime } from '@/components/features/admin/dates';
import { Button } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import type {
  MeasurementDetail,
  MeasurementRecord,
  MeasurementSummary,
} from '@/lib/api/adminMeasurements';

import { useAdminView } from '../adminKept';
import { ReadNotice } from '../ReadNotice';
import { sampleDetail } from '../reads/measurements';
import { ServerName } from '../serverName';
import { useHostNames } from '../serverNames';
import { Time, TimeWithUtc } from '../Time';
import { useAdminRead } from '../useAdminRead';
import { DrawerOutline, RawRecord, To } from './drawerParts';
import {
  coverageLine,
  duration,
  measuredBetween,
  operationLabel,
  partialReasons,
  timelineRows,
} from './present';
import { SampleDuration, SampleResult } from './sampleParts';
import { Timeline, TIMELINE_LABEL } from './Timeline';

/** The list that it opens over, and the heading of its section. */
export const SAMPLES = { list: 'admin:measurements:samples', heading: 'samples-heading' };

/** One sample: what it timed, where the time went, and all that was recorded. */
export function SampleDrawer({
  id,
  listed,
  onOpening,
  onClose,
  onDenied,
  refreshKey,
}: {
  id: string;
  /** The same sample, where the list has it. What it says is shown at once. */
  listed?: MeasurementSummary;
  /** Shows every request of the terminal opening that it belongs to. */
  onOpening: (interactionId: string) => void;
  onClose: () => void;
  onDenied: () => void;
  refreshKey: number;
}) {
  const view = useAdminView(sampleDetail, id);
  const { data, error, loading, stale, retry } = useAdminRead(view, refreshKey, onDenied);
  // `j` and `k` show another sample in the same drawer.
  const opener = useMemo(() => rowOpener(id, SAMPLES.list, `#${SAMPLES.heading}`), [id]);
  const sample = data ?? listed;
  return (
    <Drawer
      title={sample ? operationLabel(sample) : `Sample ${id}`}
      description={
        sample ? <Time value={sample.observed_at}>{listTime(sample.observed_at)}</Time> : undefined
      }
      onClose={onClose}
      returnFocus={opener}
      lang="en"
    >
      <div key={id} className="flex flex-col gap-5">
        <ReadNotice error={error} stale={stale} onRetry={retry} />
        {sample ? <SampleFacts of={sample} onOpening={onOpening} /> : null}
        {/* Under what the list knew, which is on screen before this is read. */}
        {data ? <PartialReasons of={data} /> : null}
        {data ? <Breakdown of={data} /> : null}
        {loading && !data ? (
          <DrawerOutline rows={sample ? 4 : 8} label="Loading the sample…" />
        ) : null}
      </div>
    </Drawer>
  );
}

function PartialReasons({ of: { record } }: { of: MeasurementDetail }) {
  const reasons = partialReasons(record);
  if (reasons.length === 0) return null;
  return (
    <Callout role="alert" className="text-[13px] leading-5">
      <ul className="list-disc space-y-0.5 pl-4">
        {reasons.map((reason) => (
          <li key={reason}>{reason}</li>
        ))}
      </ul>
    </Callout>
  );
}

function SampleFacts({
  of: sample,
  onOpening,
}: {
  of: MeasurementSummary;
  onOpening: (interactionId: string) => void;
}) {
  const { thread_id: task, job_id: turn, interaction_id: interaction } = sample;
  const servers = useHostNames();
  return (
    <Facts look="drawer">
      <Fact label="Duration">
        <SampleDuration of={sample} />
      </Fact>
      <Fact label="Result">
        <SampleResult of={sample} />
      </Fact>
      {task ? (
        <Fact label="Task">
          <To href={`/admin/sessions/${encodeURIComponent(task)}`}>{task}</To>
        </Fact>
      ) : null}
      {turn ? (
        <Fact label="Turn">
          <To href={`/admin/runs/${encodeURIComponent(turn)}`}>{turn}</To>
        </Fact>
      ) : null}
      {sample.host_id ? (
        <Fact label="Server">
          <ServerName host={sample.host_id} given={servers.get(sample.host_id)} />
        </Fact>
      ) : null}
      {sample.runtime_id ? (
        <Fact label="Agent">
          {[sample.runtime_id, sample.runtime_version].filter(Boolean).join(' ')}
        </Fact>
      ) : null}
      {sample.execution_profile ? (
        <Fact label="Execution profile">{sample.execution_profile}</Fact>
      ) : null}
      {sample.operation === 'terminal.open' ? (
        <Fact label="Interaction">
          <span className="block font-mono text-xs">{interaction}</span>
          <Button
            look="link"
            onClick={() => onOpening(interaction)}
            className="mt-0.5 text-left text-[13px]"
          >
            Every request of this terminal opening
          </Button>
        </Fact>
      ) : null}
      <Fact label="Time">
        <TimeWithUtc value={sample.observed_at} seconds />
      </Fact>
      <Fact label="Received">
        <TimeWithUtc value={sample.received_at} seconds />
      </Fact>
    </Facts>
  );
}

function SampleTimeline({ record }: { record: MeasurementRecord }) {
  const rows = timelineRows(record);
  if (rows.length === 0)
    return (
      <p className="mt-2 text-[13px] text-secondary">
        Total {duration(record.duration_us).display}. This record has no stages, so there is no
        breakdown.
      </p>
    );
  return <Timeline rows={rows} totalUs={record.duration_us} sums />;
}

function Breakdown({ of: detail }: { of: MeasurementDetail }) {
  const { record } = detail;
  return (
    <>
      <Section
        level={3}
        title={TIMELINE_LABEL}
        about={coverageLine(record.coverage_scope)}
        description={measuredBetween(record)}
        ruled={false}
      >
        <SampleTimeline record={record} />
      </Section>
      <RawRecord of={detail} />
    </>
  );
}
