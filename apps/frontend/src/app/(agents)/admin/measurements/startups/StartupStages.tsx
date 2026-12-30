'use client';

import { useMemo, useState, type Ref } from 'react';

import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { ListArea, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable, RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { Button } from '@/components/ui/Button';
import { Section } from '@/components/ui/Section';
import { ShowMore } from '@/components/ui/ShowMore';
import type { AdminStartupSummary } from '@/lib/api/adminStartups';

import { number } from '../../shared';
import { producerLabel, type FormattedDuration } from '../present';
import { timesWords } from '../timingColumns';
import { NO_LENGTH, stageRows, type StageRow } from './presentStartups';
import type { usePeriod } from './usePeriod';

function Length({ of }: { of: FormattedDuration }) {
  return (
    <span className="whitespace-nowrap" title={of.exact ?? NO_LENGTH}>
      {of.display}
    </span>
  );
}

function Failed({ of: { failed } }: { of: StageRow }) {
  if (failed === 0) return null;
  return (
    <span
      className="cursor-help text-xs text-status-error"
      title="The times are of the stages that ended well."
    >
      ({number(failed)} failed)
    </span>
  );
}

const COLUMNS: ListColumn<StageRow>[] = [
  {
    key: 'stage',
    label: 'Stage',
    bones: ['w-32'],
    cell: (row) => (
      <span className={`block ${row.inside ? 'pl-5' : ''}`}>
        <span title={row.recorded ?? undefined}>{row.name}</span>
        {row.bySandboxManager ? (
          <span className="text-secondary"> · {producerLabel('sandbox_manager')}</span>
        ) : null}
        <RowLine className={PHONE_LINE}>
          {number(row.count)} {row.count === 1 ? 'startup' : 'startups'} <Failed of={row} />
        </RowLine>
      </span>
    ),
  },
  {
    key: 'startups',
    label: 'Startups',
    folds: 'phone',
    end: true,
    width: 'w-[19%]',
    cell: (row) => (
      <>
        {number(row.count)} <Failed of={row} />
      </>
    ),
  },
  {
    key: 'median',
    label: 'Median',
    end: true,
    width: 'w-[14%] list-phone:w-[24%]',
    cell: (row) => <Length of={row.p50} />,
  },
  {
    key: 'p95',
    label: '95th percentile',
    end: true,
    width: 'w-[17%] list-phone:w-[28%]',
    cell: (row) => <Length of={row.p95} />,
  },
];

const rowKey = (row: StageRow) => row.key;

/** About how many stages are shown at first: those with the longest 95th percentile. */
const FIRST = 10;

const MANY = 'There are too many to read the stages of all. The other figures are of them all.';

const ABOUT = (
  <>
    <p>
      Stages can run at the same time, such as the clone of a repository beside the others, so they
      do not add up to the whole startup. One that is set in ran inside the stage above it.
    </p>
    <p>
      Each is counted by the startups that had it. The times are of the stages that ended well.{' '}
      {timesWords('stages')} Those with the longest 95th percentile are shown first, in the order
      they run.
    </p>
  </>
);

/** Which startups the stages are of, where they are not of all of the period's. */
function Which({
  oneIn,
  heldTo,
  onAll,
}: {
  oneIn: number;
  heldTo: string | null;
  onAll: () => void;
}) {
  return (
    <>
      {oneIn > 1 ? (
        <span className="text-[13px] text-muted" title={MANY}>
          From one in {number(oneIn)} startups
        </span>
      ) : null}
      {heldTo ? (
        <>
          <span className="min-w-0 text-[13px] text-secondary">{heldTo}</span>
          <Button look="ghost" size="sm" onClick={onAll}>
            Clear filters
          </Button>
        </>
      ) : null}
    </>
  );
}

/** While others are read, the rows from before stay, and so does what is said of them. */
function useShown(summary: AdminStartupSummary | null) {
  const [shown, setShown] = useState(summary);
  if (summary && summary !== shown) setShown(summary);
  return { count: shown?.stages.length ?? 0, oneIn: shown?.stages_one_in ?? 1 };
}

/** How long each stage took, in the order they run. */
export function StartupStages({
  titleRef,
  read: { data, loading, error, retry },
  heldTo,
  onAll,
}: {
  titleRef: Ref<HTMLHeadingElement>;
  /** The figures of the startups that are left. */
  read: ReturnType<typeof usePeriod>['held'];
  /** What they are narrowed to, in words. */
  heldTo: string | null;
  /** Ends that, and takes the focus of the button that does. */
  onAll: () => void;
}) {
  const [all, setAll] = useState(false);
  const summary = data?.summary ?? null;
  const stages = summary?.stages ?? null;
  const { count, oneIn } = useShown(summary);
  const folds = count > FIRST + 2;
  const rows = useMemo(
    () => (stages ? stageRows(stages, all || !folds ? Infinity : FIRST) : null),
    [all, folds, stages],
  );
  return (
    <Section
      id="startup-stages-heading"
      title="Stages"
      titleRef={titleRef}
      about={ABOUT}
      ruled={false}
      actions={oneIn > 1 || heldTo ? <Which {...{ oneIn, heldTo, onAll }} /> : null}
    >
      <ListArea>
        {/* Those of the whole period are above, where their own notice is. */}
        {heldTo !== null && data && error !== null ? (
          <ListStale readAt={data.read_at} reason={error} busy={loading} onRetry={retry} />
        ) : null}
        <ListTable
          name="admin:measurements:startup-stages"
          label="Stages"
          what="stages"
          columns={COLUMNS}
          rows={rows}
          rowKey={rowKey}
          loading={loading}
          outlineRows={FIRST}
          error={error ?? (data?.summary === null ? 'There are too many startups.' : null)}
          onRetry={retry}
          empty="None of these startups has a stage."
          more={
            folds ? (
              <div>
                <ShowMore look="button" open={all} onClick={() => setAll(!all)}>
                  {all ? 'Show fewer' : `Show all ${number(count)} stages`}
                </ShowMore>
              </div>
            ) : null
          }
        />
      </ListArea>
    </Section>
  );
}
