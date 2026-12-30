import type { ReactNode } from 'react';

import { listDay } from '@/components/features/admin/list/listTime';
import { Bone } from '@/components/ui/Bone';
import { Outlined } from '@/components/ui/Outlined';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import type { AdminStartupSummary } from '@/lib/api/adminStartups';

import { number, timeTitle } from '../../shared';
import { milliseconds } from '../present';
import { NO_LENGTH, recordedLate } from './presentStartups';

/** A line under a figure. `ui-figure-note` has room for two where one is too narrow for it. */
function Note({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <span title={title} className="ui-figure-note block">
      {children}
    </span>
  );
}

function Length({ ms }: { ms: number | null }) {
  const { display, exact } = milliseconds(ms);
  return <span title={exact ?? NO_LENGTH}>{display}</span>;
}

interface Figure {
  label: string;
  value: ReactNode;
  note: ReactNode;
}

function figuresOf(summary: AdminStartupSummary): Figure[] {
  const { startups, never_started: never } = summary;
  const { failed, stopped, lost, open } = startups;
  const late = recordedLate(summary);
  return [
    {
      label: 'Startups',
      value: number(startups.count),
      note: late ? (
        // Short, since the day has its year once that is over, and must not take a second line.
        <Note title={`Recorded since ${timeTitle(late)}\nNothing is known of the turns before.`}>
          Since {listDay(new Date(late))}
        </Note>
      ) : (
        <Note>One per run of a turn</Note>
      ),
    },
    {
      label: 'Median',
      value: <Length ms={startups.p50_ms} />,
      note: (
        <Note>
          Shortest <Length ms={startups.min_ms} />
        </Note>
      ),
    },
    {
      label: '95th percentile',
      value: <Length ms={startups.p95_ms} />,
      note: (
        <Note>
          Longest <Length ms={startups.max_ms} />
        </Note>
      ),
    },
    {
      label: 'Not finished',
      value: number(failed + stopped + lost + open),
      note:
        never > 0 ? (
          <Note title="Runs that ended before their startup began. They are in no other figure.">
            {number(never)} more never started
          </Note>
        ) : (
          <Note
            title={`${number(failed)} failed, ${number(stopped)} stopped, ${number(lost)} cut off, ${number(open)} still under way`}
          >
            {failed > 0 ? `${number(failed)} failed` : 'Cut short or under way'}
          </Note>
        ),
    },
  ];
}

const OUTLINE: Figure[] = ['Startups', 'Median', '95th percentile', 'Not finished'].map(
  (label) => ({
    label,
    value: (
      <span className="flex h-7 items-center">
        <Bone className="h-5 w-16" />
      </span>
    ),
    note: (
      <Note>
        <span className="flex h-5 items-center">
          <Bone className="h-3 w-24" />
        </span>
      </Note>
    ),
  }),
);

const statsOf = (figures: Figure[]) =>
  figures.map((figure) => <Stat key={figure.label} {...figure} />);

/** Every startup of the period, in four figures. */
export function StartupFigures({
  summary,
  busy,
}: {
  /** Null while it is first read. */
  summary: AdminStartupSummary | null;
  /** Another period is being read, and these figures are of the one before. */
  busy: boolean;
}) {
  return (
    <Outlined
      name="admin:measurements:startup-figures"
      loading={summary === null}
      label="Loading how turns started…"
      outline={<StatStrip>{statsOf(OUTLINE)}</StatStrip>}
    >
      {summary ? (
        <StatStrip label="Startups" busy={busy}>
          {statsOf(figuresOf(summary))}
        </StatStrip>
      ) : null}
    </Outlined>
  );
}
