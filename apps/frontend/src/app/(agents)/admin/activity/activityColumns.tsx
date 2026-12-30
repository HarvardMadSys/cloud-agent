import { PHONE_LINE, timeWrap, WHOLE_IN_NARROW } from '@/components/features/admin/list/listFolds';
import { RowLine, RowName, type ListColumn } from '@/components/features/admin/list/ListTable';
import { RowMenu, type RowMenuItem } from '@/components/ui/RowMenu';
import { conversationHref, type AdminConversationMatch } from '@/lib/api/adminConversations';
import type { AdminRun } from '@/lib/api/adminRuns';
import { LiveText } from '@/lib/liveClock';

import { AccountName } from '../accountNames';
import { serverTitle } from '../serverName';
import { runResourceBrief } from '../runs/presentTurnResources';
import { RunStatus } from '../runs/RunStatus';
import { agentName } from '../agents/agentNames';
import { ago, number, Time } from '../shared';
import { taskName, TaskTitle, UntitledId } from '../taskTitle';
import { workplaceName, workplaceTitle } from '../workplace';
import { taskMenu, turnMenu, type RowActs } from './activityMenu';

const TITLE_BONES = ['w-44', 'w-24'];

function Workplace({ of }: { of: Parameters<typeof workplaceName>[0] }) {
  return <span title={workplaceTitle(of)}>{workplaceName(of)}</span>;
}

export function Agent({ runtime, model }: { runtime: string; model: string }) {
  return (
    <>
      {agentName(runtime)}
      <RowLine className="truncate">
        <span title={model}>{model}</span>
      </RowLine>
    </>
  );
}

/** The age in a column, or `inline` in a line of small text. */
export function Age({ at, inline = false }: { at: string; inline?: boolean }) {
  return (
    <Time value={at} className={`${inline ? 'whitespace-nowrap' : timeWrap(at)} text-muted`}>
      <LiveText read={() => ago(at)} />
    </Time>
  );
}

/** What can be done with a row, at its end. */
function menuColumn<Row extends { title?: string | null; thread_id: string | null }>(
  itemsOf: (row: Row) => RowMenuItem[],
): ListColumn<Row> {
  return {
    key: 'actions',
    label: 'Actions',
    labelHidden: true,
    end: true,
    width: 'w-[4%] list-narrow:w-[6%] list-phone:w-[12%]',
    bones: [],
    cell: (row) => (
      <RowMenu
        label={`Actions for ${taskName({ title: row.title, id: row.thread_id })}`}
        items={itemsOf(row)}
        width={208}
      />
    ),
  };
}

/** How a task stands. One that rests has the result of its latest turn. */
export const taskState = ({ state, latest_turn_state }: AdminConversationMatch) =>
  state === 'idle' ? latest_turn_state : state;

/** The result that a filter asks for, in front of `turn`. One that runs or waits is the latest. */
const MATCHED: Record<string, string> = {
  succeeded: 'Successful',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

/** A task's result and, where a filter for another one found the task, the turn that it found. */
function TaskResult({ task, asked = '' }: { task: AdminConversationMatch; asked?: string }) {
  return (
    <>
      <RunStatus state={taskState(task)} />
      {MATCHED[asked] && task.latest_turn_state !== asked ? (
        <RowLine>
          {MATCHED[asked]} turn <Age at={task.last_matching_turn_at} inline />
        </RowLine>
      ) : null}
    </>
  );
}

/** The columns of Tasks. A task's page is opened with what the list is held to. */
export function taskColumns(acts: RowActs): ListColumn<AdminConversationMatch>[] {
  const context = acts.filters;
  return [
    {
      key: 'task',
      label: 'Task',
      bones: TITLE_BONES,
      cell: (task) => (
        <>
          <RowName href={conversationHref(task.thread_id, context)}>
            <TaskTitle title={task.title} />
          </RowName>
          <RowLine className={WHOLE_IN_NARROW}>
            <UntitledId title={task.title} id={task.thread_id} />
            <Workplace of={task} />
            {task.deleted_at ? ' · Deleted by user' : task.archived_at ? ' · Archived' : null}
          </RowLine>
          <span className={`mt-1 ${PHONE_LINE}`}>
            <TaskResult task={task} asked={context.state} />
          </span>
        </>
      ),
    },
    {
      key: 'user',
      label: 'User',
      folds: 'phone',
      width: 'w-[18%] list-narrow:w-[20%]',
      bones: ['w-24'],
      cell: (task) => <AccountName id={task.user_id} wraps />,
    },
    {
      key: 'result',
      label: 'Result',
      folds: 'phone',
      width: 'w-[14%] list-narrow:w-[15%]',
      cell: (task) => <TaskResult task={task} asked={context.state} />,
    },
    {
      key: 'agent',
      label: 'Agent',
      hint: 'Of the latest turn',
      folds: 'phone',
      width: 'w-[17%]',
      bones: ['w-20', 'w-16'],
      cell: (task) => <Agent runtime={task.latest_runtime} model={task.latest_model} />,
    },
    {
      key: 'turns',
      label: 'Turns',
      folds: 'phone',
      end: true,
      width: 'w-[8%]',
      bones: ['w-6'],
      cell: (task) => number(task.turn_count),
    },
    {
      key: 'active',
      label: 'Last active',
      end: true,
      width: 'w-[12%] list-narrow:w-[13%] list-phone:w-[30%]',
      cell: (task) => <Age at={task.last_activity_at} />,
    },
    menuColumn((task) => taskMenu(task, acts)),
  ];
}

/**
 * The servers a turn ran on, as the Servers page names them, with their host IDs on hover. Where it
 * has none of them, or is not read, they are what the machines called themselves.
 */
function RanOn({ run, servers }: { run: AdminRun; servers: RowActs['servers'] }) {
  const { hosts } = run;
  const names = hosts.some((host) => servers.has(host))
    ? [...new Set(hosts.map((host) => servers.get(host) ?? host))]
    : run.physical_hosts;
  if (names.length === 0) return <span className="text-muted">None yet</span>;
  return (
    <span className="block [overflow-wrap:anywhere]" title={serverTitle(names, hosts)}>
      {names.join(', ')}
    </span>
  );
}

/** What a turn used, for a heavy one to be found by looking down the list. */
function Used({ of }: { of: AdminRun['resource_summary'] }) {
  const { cpu, memory, short, title } = runResourceBrief(of);
  if (cpu === null && memory === null)
    return (
      <span title={title} className="text-xs text-muted">
        {short ?? 'Unavailable'}
      </span>
    );
  return (
    <span title={title} className="block text-xs leading-4 text-muted">
      {cpu ?? 'CPU unavailable'}
      <RowLine>{memory ?? 'Memory unavailable'}</RowLine>
      {short ? <RowLine>{short}</RowLine> : null}
    </span>
  );
}

const turnCells = (servers: RowActs['servers']): ListColumn<AdminRun>[] => [
  {
    key: 'turn',
    label: 'Turn',
    bones: TITLE_BONES,
    cell: (run) => (
      <>
        <RowName href={`/admin/runs/${encodeURIComponent(run.id)}`}>
          <TaskTitle title={run.title} />
        </RowName>
        <RowLine className={WHOLE_IN_NARROW}>
          Turn {run.turn_no} · <UntitledId title={run.title} id={run.thread_id} />
          <Workplace of={run} />
        </RowLine>
        <span className={`mt-1 ${PHONE_LINE}`}>
          <RunStatus state={run.state} />
        </span>
      </>
    ),
  },
  {
    key: 'user',
    label: 'User',
    folds: 'phone',
    width: 'w-[15%] list-narrow:w-[20%]',
    bones: ['w-24'],
    cell: (run) => <AccountName id={run.user_id} wraps />,
  },
  {
    key: 'result',
    label: 'Result',
    folds: 'phone',
    width: 'w-[6.5rem] list-narrow:w-[14%]',
    cell: (run) => <RunStatus state={run.state} />,
  },
  {
    key: 'agent',
    label: 'Agent',
    folds: 'phone',
    width: 'w-[13%] list-narrow:w-[16%]',
    bones: ['w-20', 'w-16'],
    cell: (run) => <Agent runtime={run.runtime} model={run.model} />,
  },
  {
    key: 'server',
    label: 'Server',
    folds: 'narrow',
    width: 'w-[13%]',
    cell: (run) => <RanOn run={run} servers={servers} />,
  },
  {
    key: 'tools',
    label: 'Tool calls',
    folds: 'phone',
    end: true,
    width: 'w-[5rem] list-narrow:w-[11%]',
    bones: ['w-6'],
    cell: (run) => number(run.tool_calls),
  },
  {
    key: 'used',
    label: 'CPU, memory',
    folds: 'narrow',
    end: true,
    width: 'w-[12%]',
    bones: ['w-16', 'w-12'],
    cell: (run) => <Used of={run.resource_summary} />,
  },
  {
    key: 'created',
    label: 'Created',
    end: true,
    width: 'w-[5.25rem] list-narrow:w-[13%] list-phone:w-[30%]',
    cell: (run) => <Age at={run.created_at} />,
  },
];

/** The columns of Turns. */
export const turnColumns = (acts: RowActs): ListColumn<AdminRun>[] => [
  ...turnCells(acts.servers),
  menuColumn((run) => turnMenu(run, acts)),
];
