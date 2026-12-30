import { useMemo } from 'react';

import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { ListArea } from '@/components/features/admin/list/ListHead';
import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from '@/components/features/admin/list/ListTable';
import { Section } from '@/components/ui/Section';
import { conversationHref } from '@/lib/api/adminConversations';
import type { AdminSandboxMember } from '@/lib/api/adminSandboxes';

import { AccountName } from '../../accountNames';
import { EMPTY_VALUE } from '../../console';
import { countOf } from '../../shared';
import { TaskTitle } from '../../taskTitle';

/** What the server records of a task in a sandbox, in the console's words. */
const IN_MEMORY: Record<string, string> = {
  live: 'Yes',
  stopped: 'No',
  starting: 'Starting',
  restarting: 'Restarting',
  lost: 'Lost',
};
const CONTEXT: Record<string, string> = {
  new: 'New',
  live: 'Kept',
  restored: 'Restored',
  lost: 'Lost',
  deleted: 'Deleted',
};
const AGENT_SESSION: Record<string, string> = {
  new: 'Not started',
  ready: 'Can be resumed',
  fork_preparing: 'Being forked',
  lost: 'Lost',
  deleted: 'Deleted',
};
/** A deletion leaves neither, whatever was last recorded of the task. */
const DELETED = { resident_state: 'stopped', context_status: 'deleted', native_state: 'deleted' };

function Word({ value, words }: { value: string | null | undefined; words: typeof CONTEXT }) {
  if (!value) return <span className={EMPTY_VALUE}>Unknown</span>;
  return <span title={value}>{words[value] ?? value}</span>;
}

const COLUMNS: ListColumn<AdminSandboxMember>[] = [
  {
    key: 'task',
    label: 'Task',
    cell: (task) => (
      <>
        <RowName href={conversationHref(task.thread_id)}>
          <TaskTitle title={task.title} />
        </RowName>
        {task.title ? null : <RowLine>{task.thread_id}</RowLine>}
        {task.active_attempt_id ? <RowLine>Running a turn</RowLine> : null}
        <RowLine className={PHONE_LINE}>
          <AccountName id={task.user_id} />
          <span className="block">
            In memory: <Word value={task.resident_state} words={IN_MEMORY} />. Context:{' '}
            <Word value={task.context_status} words={CONTEXT} />. Agent session:{' '}
            <Word value={task.native_state} words={AGENT_SESSION} />
          </span>
        </RowLine>
      </>
    ),
  },
  {
    key: 'user',
    label: 'User',
    folds: 'phone',
    width: 'w-[19%]',
    cell: (task) => <AccountName id={task.user_id} />,
  },
  {
    key: 'memory',
    label: 'In memory',
    folds: 'phone',
    width: 'w-[15%]',
    cell: (task) => <Word value={task.resident_state} words={IN_MEMORY} />,
  },
  {
    key: 'context',
    label: 'Context',
    folds: 'phone',
    width: 'w-[15%]',
    cell: (task) => <Word value={task.context_status} words={CONTEXT} />,
  },
  {
    key: 'session',
    label: 'Agent session',
    folds: 'phone',
    end: true,
    width: 'w-[17%]',
    cell: (task) => <Word value={task.native_state} words={AGENT_SESSION} />,
  },
];

const taskKey = (task: AdminSandboxMember) => task.thread_id;

/** The tasks that have shared the sandbox, each linked to its page. */
export function SandboxTasks({
  members,
  now,
  totalCount,
  truncated,
  deleted,
}: {
  members: AdminSandboxMember[];
  /** The tasks that are in it now, read more often than the others. */
  now: AdminSandboxMember[] | null;
  totalCount: number;
  truncated: boolean;
  /** The sandbox has been deleted, with the files and the sessions of its tasks. */
  deleted: boolean;
}) {
  const rows = useMemo(() => {
    const current = new Map((now ?? []).map((task) => [task.thread_id, task]));
    const known = members.map((task) => current.get(task.thread_id) ?? task);
    const listed = new Set(members.map(taskKey));
    const all = [...known, ...[...current.values()].filter((task) => !listed.has(task.thread_id))];
    return deleted ? all.map((task) => ({ ...task, ...DELETED })) : all;
  }, [members, now, deleted]);
  return (
    <Section
      id="sandbox-members-heading"
      title="Tasks"
      actions={<span className="text-xs tabular-nums text-muted">{totalCount}</span>}
    >
      {truncated ? (
        <p className="pt-1 text-sm leading-5 text-status-warning" role="status">
          Showing {members.length} of {countOf(totalCount, 'task', 'tasks')}.
        </p>
      ) : null}
      <ListArea>
        <ListTable
          name="admin:sandbox:tasks"
          label="Tasks"
          what="tasks"
          columns={COLUMNS}
          rows={rows}
          rowKey={taskKey}
          loading={false}
          empty="No task is in this sandbox."
        />
      </ListArea>
    </Section>
  );
}
