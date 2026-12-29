'use client';

import Link from 'next/link';
import { useMemo, type ReactNode } from 'react';

import { rowOpener } from '@/components/features/admin/list/listKeyboard';
import { listTime } from '@/components/features/admin/list/listTime';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';
import { CodeBox } from '@/components/ui/CodeBox';
import { Disclosure } from '@/components/ui/Disclosure';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import type { MeasurementDetail, MeasurementSummary } from '@/lib/api/adminMeasurements';

import { useAdminView } from '../adminKept';
import { ID_LINK } from '../console';
import { ReadNotice } from '../ReadNotice';
import { sampleDetail } from '../reads/measurements';
import { Time, TimeWithUtc } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { coverageLine, measuredBetween, operationLabel, partialReasons } from './present';
import { SampleDuration, SampleResult } from './sampleParts';
import { Timeline } from './Timeline';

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
        {data ? <PartialReasons of={data} /> : null}
        {sample ? <SampleFacts of={sample} onOpening={onOpening} /> : null}
        {data ? <Breakdown of={data} /> : null}
        {loading && !data ? <Outline facts={!sample} /> : null}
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

/** A link to what the sample is of, 44px high under a finger. */
function To({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link
      href={href}
      className={`${ID_LINK} [overflow-wrap:anywhere] [@media(pointer:coarse)]:-my-3.5 [@media(pointer:coarse)]:inline-block [@media(pointer:coarse)]:py-3.5`}
    >
      {children}
    </Link>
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
      {sample.host_id ? <Fact label="Server">{sample.host_id}</Fact> : null}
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
        <TimeWithUtc value={sample.observed_at} />
      </Fact>
      <Fact label="Received">
        <TimeWithUtc value={sample.received_at} />
      </Fact>
    </Facts>
  );
}

function Breakdown({ of: detail }: { of: MeasurementDetail }) {
  const { record } = detail;
  return (
    <>
      <Section
        level={3}
        title="Where the time went"
        about={coverageLine(record.coverage_scope)}
        description={measuredBetween(record)}
        ruled={false}
      >
        <Timeline record={record} />
      </Section>
      <Disclosure
        summary={
          <>
            <span className="font-medium text-foreground">Raw record</span>
            <span className="ml-auto text-xs text-muted">JSON</span>
          </>
        }
        className="border-y border-border/60"
        summaryClassName="!w-full py-3 text-sm"
        bodyClassName="pb-3"
      >
        <CodeBox label="Raw record">{JSON.stringify(detail, null, 2)}</CodeBox>
      </Disclosure>
    </>
  );
}

function Outline({ facts }: { facts: boolean }) {
  return (
    <>
      <p role="status" className="sr-only">
        Loading the sample…
      </p>
      <div aria-hidden="true">
        {Array.from({ length: facts ? 8 : 4 }, (_, row) => (
          <div key={row} className="flex h-10 items-center justify-between gap-6">
            <Bone className="h-2.5 w-32" />
            <Bone className="h-2.5 w-14" />
          </div>
        ))}
      </div>
    </>
  );
}
