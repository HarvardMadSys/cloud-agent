import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { RowLine, RowName, type ListColumn } from '@/components/features/admin/list/ListTable';

import { number } from '../shared';
import type { FormattedDuration, TimingRow } from './present';

/** What a table of timings is of. */
export interface TimedWords {
  /** The heading of its first column. */
  name: string;
  one: string;
  many: string;
  /** Why a row has no time. */
  nothing: string;
}

function Figure({ of, nothing }: { of: FormattedDuration; nothing: string }) {
  return (
    <span className="whitespace-nowrap" title={of.exact ?? nothing}>
      {of.display}
    </span>
  );
}

/** Those that the times leave out. */
export function Excluded({ of: { excluded } }: { of: Pick<TimingRow<unknown>, 'excluded'> }) {
  if (!excluded) return null;
  return (
    <span
      className={`cursor-help text-xs ${excluded.failed ? 'text-status-error' : 'text-status-warning'}`}
      title={excluded.title}
    >
      ({excluded.label})
    </span>
  );
}

const capital = (word: string) => `${word.charAt(0).toUpperCase()}${word.slice(1)}`;

/**
 * What the times of a table are, for the (i) of its section. Beside the headings themselves there
 * is no room for one.
 */
export const timesWords = (many: string) =>
  `Half of the ${many} were faster than the median, and 95% were faster than the 95th percentile.`;

/** How many there were in each group, and how long they took. */
export function timingColumns<Row extends TimingRow<unknown>>(
  { name, one, many, nothing }: TimedWords,
  onOpen: (row: Row) => void,
): ListColumn<Row>[] {
  return [
    {
      key: 'name',
      label: name,
      bones: ['w-32'],
      cell: (row) => (
        <>
          <span title={row.title}>
            {row.narrows ? (
              <RowName
                reach
                name={row.detail ? `${row.label}, ${row.detail}` : undefined}
                onOpen={() => onOpen(row)}
              >
                {row.label}
              </RowName>
            ) : (
              <span className="font-medium">{row.label}</span>
            )}
          </span>
          {row.detail ? <RowLine>{row.detail}</RowLine> : null}
          <RowLine className={PHONE_LINE}>
            {number(row.samples)} {row.samples === 1 ? one : many} <Excluded of={row} />
          </RowLine>
          <RowLine className={PHONE_LINE}>
            Shortest <Figure of={row.min} nothing={nothing} />, 95th percentile{' '}
            <Figure of={row.p95} nothing={nothing} />
          </RowLine>
        </>
      ),
    },
    {
      key: 'count',
      label: capital(many),
      folds: 'phone',
      end: true,
      width: 'w-[19%]',
      cell: (row) => (
        <>
          {number(row.samples)} <Excluded of={row} />
        </>
      ),
    },
    {
      key: 'shortest',
      label: 'Shortest',
      folds: 'phone',
      end: true,
      width: 'w-[11%]',
      cell: (row) => <Figure of={row.min} nothing={nothing} />,
    },
    {
      key: 'median',
      label: 'Median',
      end: true,
      width: 'w-[11%] list-phone:w-[24%]',
      cell: (row) => <Figure of={row.p50} nothing={nothing} />,
    },
    {
      key: 'p95',
      label: '95th percentile',
      folds: 'phone',
      end: true,
      width: 'w-[14%] list-narrow:w-[17%]',
      cell: (row) => <Figure of={row.p95} nothing={nothing} />,
    },
    {
      key: 'longest',
      label: 'Longest',
      end: true,
      width: 'w-[11%] list-phone:w-[24%]',
      cell: (row) => <Figure of={row.max} nothing={nothing} />,
    },
  ];
}
