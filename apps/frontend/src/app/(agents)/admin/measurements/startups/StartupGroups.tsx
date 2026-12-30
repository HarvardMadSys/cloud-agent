'use client';

import { useMemo, useState } from 'react';

import { ListArea } from '@/components/features/admin/list/ListHead';
import { ListTable } from '@/components/features/admin/list/ListTable';
import { Section } from '@/components/ui/Section';
import { ShowMore } from '@/components/ui/ShowMore';
import type { AdminStartupGroup } from '@/lib/api/adminStartups';

import { number } from '../../shared';
import type { TimingRow } from '../present';
import { timesWords, timingColumns } from '../timingColumns';
import { groupKey, groupRows, NO_LENGTH, type GroupSelection } from './presentStartups';

type GroupRow = TimingRow<GroupSelection>;

const WORDS = { name: 'Path', one: 'startup', many: 'startups', nothing: NO_LENGTH };
const rowKey = (row: GroupRow) => row.key;

const ABOUT = (
  <>
    <p>
      A path is what a start had to do for a running agent. Those that end before that is known have
      none. Press a row to narrow the stages and the startups below to it.
    </p>
    <p>{timesWords(WORDS.many)}</p>
  </>
);

/** How many groups are shown at first: those with most startups. */
const FIRST = 8;

/** The startups by the path they took and by agent. A row narrows what is below. */
export function StartupGroups({
  groups,
  selection,
  loading,
  onOpen,
}: {
  /** Null while they are read. */
  groups: AdminStartupGroup[] | null;
  selection: GroupSelection;
  loading: boolean;
  /** Pass a stable function: every row is drawn again with another. */
  onOpen: (group: GroupSelection) => void;
}) {
  const [all, setAll] = useState(false);
  const columns = useMemo(
    () => timingColumns<GroupRow>(WORDS, (row) => row.narrows && onOpen(row.narrows)),
    [onOpen],
  );
  const rows = useMemo(() => (groups ? groupRows(groups) : null), [groups]);
  // While others are read, the rows from before stay, and so does the button under them.
  const [count, setCount] = useState(0);
  if (rows && rows.length !== count) setCount(rows.length);
  const open = groupKey(selection);
  const shown = useMemo(
    () => (all ? rows : (rows?.filter((row, at) => at < FIRST || row.key === open) ?? null)),
    [all, open, rows],
  );
  return (
    <Section id="startup-groups-heading" title="By path and agent" about={ABOUT} ruled={false}>
      <ListArea>
        <ListTable
          name="admin:measurements:startup-groups"
          label="Startups by path and agent"
          what="groups"
          columns={columns}
          rows={shown}
          rowKey={rowKey}
          open={open}
          loading={loading}
          outlineRows={4}
          empty={null}
          more={
            count > FIRST ? (
              <div>
                <ShowMore look="button" open={all} onClick={() => setAll(!all)}>
                  {all ? 'Show fewer' : `Show all ${number(count)} groups`}
                </ShowMore>
              </div>
            ) : null
          }
        />
      </ListArea>
    </Section>
  );
}
