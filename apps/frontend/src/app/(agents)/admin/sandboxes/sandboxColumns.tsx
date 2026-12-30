import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { RowLine, RowName, type ListColumn } from '@/components/features/admin/list/ListTable';
import { RowMenu } from '@/components/ui/RowMenu';
import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import type { ServerName } from '@/lib/api/serverNames';
import { LiveText } from '@/lib/liveClock';

import { AccountName } from '../accountNames';
import { adminSandboxHref } from '../adminLinks';
import { HostName } from '../serverNames';
import { agentName } from '../agents/agentNames';
import { ago, countOf, Time } from '../shared';
import { taskName, TaskTitle, UntitledId } from '../taskTitle';
import { workplaceName, workplaceTitle } from '../workplace';
import type { SandboxSortKey } from './inventory';
import { serverNow, SilentServer, UsageCell } from './liveReadings';
import type { SandboxObservation } from './present';
import type { SandboxAsk } from './SandboxActionDialog';
import { sandboxMenu } from './sandboxMenu';
import { SandboxState } from './SandboxState';

export const sandboxName = ({ sandbox }: SandboxObservation) =>
  taskName({ title: sandbox.title, id: sandbox.origin_thread_id });

/** The times that the list can be sorted by and has no column for. */
const TIMES: Partial<
  Record<SandboxSortKey, { word: string; of: (sandbox: AdminSandbox) => string | null | undefined }>
> = {
  last_activity: { word: 'Active', of: (sandbox) => sandbox.last_activity_at },
  heartbeat: { word: 'Server answered', of: (sandbox) => sandbox.host_last_heartbeat_at },
  created: { word: 'Created', of: (sandbox) => sandbox.created_at },
};

/** The value of a sort that has no column, so that the order can be read from the rows. */
function SortedBy({ row, sort }: { row: SandboxObservation; sort: SandboxSortKey }) {
  const { sandbox } = row;
  if (sort === 'sessions')
    return <RowLine>{countOf(sandbox.member_count, 'task', 'tasks')}</RowLine>;
  const time = TIMES[sort];
  if (!time) return null;
  const at = time.of(sandbox);
  return (
    <RowLine>
      {time.word}{' '}
      <Time value={at} fallback="never">
        <LiveText read={() => ago(at, serverNow(row, performance.now()))} />
      </Time>
    </RowLine>
  );
}

/** The columns of the Sandboxes list. */
export function sandboxColumns({
  servers,
  silent,
  sort,
  removed,
  onAsk,
}: {
  servers: Map<string, ServerName>;
  /** The hosts that have stopped answering, and how long ago. */
  silent: ReadonlyMap<string, string>;
  sort: SandboxSortKey;
  /** Rows that were removed from the list stand beside others. */
  removed: boolean;
  onAsk: (ask: SandboxAsk) => void;
}): ListColumn<SandboxObservation>[] {
  const state = (row: SandboxObservation) => (
    <>
      <SandboxState sandbox={row.sandbox} removed={removed} />
      <SortedBy row={row} sort={sort} />
    </>
  );
  return [
    {
      key: 'name',
      label: 'Task',
      sorts: true,
      bones: ['w-44', 'w-28'],
      cell: (row) => (
        <>
          <RowName href={adminSandboxHref(row.sandbox.id)}>
            <TaskTitle title={row.sandbox.title} />
          </RowName>
          <RowLine className="truncate">
            <UntitledId title={row.sandbox.title} id={row.sandbox.origin_thread_id} />
            <span title={workplaceTitle(row.sandbox)}>
              {row.sandbox.repo ?? workplaceName(row.sandbox)}
            </span>
            {' · '}
            <span title={row.sandbox.runtime_version ?? undefined}>
              {agentName(row.sandbox.runtime_id)}
            </span>
          </RowLine>
          <span className={`mt-1 ${PHONE_LINE}`}>
            {state(row)}
            <SilentServer observation={row} silent={silent} apart />
          </span>
        </>
      ),
    },
    {
      key: 'owner',
      label: 'Owner',
      folds: 'phone',
      width: 'w-[16%] list-narrow:w-[17%]',
      sorts: true,
      bones: ['w-24'],
      cell: ({ sandbox }) => <AccountName id={sandbox.user_id} />,
    },
    {
      key: 'host',
      label: 'Server',
      folds: 'phone',
      width: 'w-[15%] list-narrow:w-[14%]',
      sorts: true,
      cell: (row) => (
        <>
          <HostName
            host={row.sandbox.host}
            server={servers.get(row.sandbox.host)}
            className="line-clamp-2 [overflow-wrap:anywhere]"
          />
          <SilentServer observation={row} silent={silent} />
        </>
      ),
    },
    {
      key: 'activity',
      label: 'State',
      folds: 'phone',
      width: 'w-[8.5rem] list-narrow:w-[20%]',
      sorts: true,
      bones: ['w-24'],
      cell: state,
    },
    {
      key: 'cpu',
      label: 'CPU',
      folds: 'narrow',
      width: 'w-[7.5rem]',
      sorts: true,
      bones: ['w-24'],
      cell: (row) => <UsageCell observation={row} of="cpu" />,
    },
    {
      key: 'memory',
      label: 'Memory',
      folds: 'phone',
      width: 'w-[7.5rem] list-narrow:w-[min(5.75rem,15cqi)]',
      sorts: true,
      bones: ['w-24'],
      cell: (row) => <UsageCell observation={row} of="memory" />,
    },
    {
      key: 'actions',
      label: 'Actions',
      labelHidden: true,
      end: true,
      width: 'w-[4%] list-narrow:w-[6%] list-phone:w-[12%]',
      bones: [],
      cell: (row) => (
        <RowMenu
          label={`Actions for ${sandboxName(row)}`}
          items={sandboxMenu(row.sandbox, onAsk)}
          width={208}
        />
      ),
    },
  ];
}
