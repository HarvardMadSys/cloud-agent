'use client';

import { useState } from 'react';

import { Bone } from '@/components/ui/Bone';
import { compactCount } from '@/lib/metricFormat';

import { AccountName } from '../accountNames';
import { EMPTY_VALUE } from '../console';
import { dateTime, number } from '../shared';
import type { PartRead } from '../useAdminRead';
import { notFinal, reportedTokens } from '../usage/dashboard';
import { LIST_ROW, NoTurns, NoTurnsOutline, OverviewPart } from './OverviewPart';
import { USAGE_DAYS } from './present';
import type { UsageRead } from './useOverview';

const ROWS = 5;

/** How the figures were counted, and what keeps them from being final. */
function AboutUsers({ read }: { read: UsageRead | null }) {
  const { clauses, detail } = read ? notFinal(read.usage.summary) : { clauses: [], detail: [] };
  return (
    <>
      <p>
        {read
          ? `Turns created from ${dateTime(read.filters.since)} to ${dateTime(read.filters.until)}`
          : `Turns created in the last ${USAGE_DAYS} days`}
        , and the input and output tokens their agents reported.
      </p>
      {clauses.length > 0 && <p>Not final: {[...clauses, ...detail].join(', ')}.</p>}
    </>
  );
}

export function MostActiveUsers({
  read,
  quiet,
}: {
  read: PartRead<UsageRead>;
  /** The week had no turn when it was last read. */
  quiet: boolean;
}) {
  // Under a list that came after the page was drawn, nothing moves up for fewer rows.
  const [reserved] = useState(read.data === null);
  return (
    <OverviewPart
      title="Most active users"
      scope={`Tokens, last ${USAGE_DAYS} days`}
      about={<AboutUsers read={read.data} />}
      read={read}
      loading={quiet ? <NoTurnsOutline /> : <Outline />}
    >
      {({ usage: { summary, by_user: users } }) =>
        // No room is held without a turn, as Turns per day holds none.
        summary.run_count === 0 ? (
          <NoTurns />
        ) : (
          <ul className={reserved ? 'min-h-[12.8125rem]' : undefined}>
            {users.groups.slice(0, ROWS).map(({ key, usage }) => {
              const tokens = reportedTokens(usage);
              return (
                <li key={key ?? 'unknown'} className={LIST_ROW}>
                  <span className="flex min-w-0 flex-1 font-medium text-foreground">
                    {key === null ? (
                      <span className={`font-normal ${EMPTY_VALUE}`}>Unknown user</span>
                    ) : (
                      <AccountName id={key} />
                    )}
                  </span>
                  <span className="shrink-0 tabular-nums text-muted">
                    {number(usage.run_count)} {usage.run_count === 1 ? 'turn' : 'turns'}
                  </span>
                  <span
                    className="w-14 shrink-0 text-right tabular-nums text-foreground"
                    title={tokens === null ? 'No usage reported yet' : `${number(tokens)} tokens`}
                  >
                    {compactCount(tokens)}
                  </span>
                </li>
              );
            })}
          </ul>
        )
      }
    </OverviewPart>
  );
}

function Outline() {
  return (
    <div>
      {Array.from({ length: ROWS }, (_, row) => (
        <div key={row} className={LIST_ROW}>
          <Bone className="h-2.5 w-32" />
          <Bone className="h-2.5 w-12" />
        </div>
      ))}
    </div>
  );
}
