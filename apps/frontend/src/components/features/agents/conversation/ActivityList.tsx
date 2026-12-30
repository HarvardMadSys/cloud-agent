'use client';

import { useId, useRef, useState, type MouseEvent } from 'react';
import { useT } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { IconButton } from '@/components/ui/IconButton';
import { CheckCircleIcon, ForwardIcon } from '@/components/ui/icons';
import { glideAround } from '@/lib/glide';
import type { ActivityOverview } from './activityOverview';
import type { ActivityTask } from './toolActivity';
import {
  DelegationReplyDetails,
  MARKED,
  TaskFacts,
  ToolActivityDetails,
  activityTitle,
  statusLabel,
} from './ToolActivityDetails';

const STATUS_TEXT = 'shrink-0 text-[12px] leading-5 text-muted';

/**
 * Whether a click belongs to something inside a subagent card: its controls, its expandable
 * instructions, or the end of selecting its text.
 */
function ownClick(event: MouseEvent<HTMLElement>): boolean {
  const target = event.target as Element;
  if (target.closest('a, button, details, input, select, textarea')) return true;
  const selection = window.getSelection();
  return (
    !!selection && !selection.isCollapsed && event.currentTarget.contains(selection.anchorNode)
  );
}

function TodoMark({ status }: { status?: string }) {
  if (status === 'completed') {
    return <CheckCircleIcon className="mt-0.5 text-status-success" />;
  }
  const failed = status === 'failed' || status === 'errored';
  return (
    <span aria-hidden="true" className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
      <span
        className={
          status === 'in_progress'
            ? 'h-2 w-2 rounded-full bg-status-info-mark'
            : `h-3 w-3 rounded-full border-[1.5px] ${failed ? 'border-status-error' : 'border-border-strong'}`
        }
      />
    </span>
  );
}

function TodoDetail({ id, task }: { id: string; task: ActivityTask }) {
  const t = useT();
  return (
    // Drawn only once the reader opens the to-do, so it always arrives.
    <div
      id={id}
      className="ui-arrive space-y-1 pb-2 pl-[2.375rem] pr-8 text-xs leading-5 text-secondary"
    >
      {task.description ? (
        <p className="whitespace-pre-wrap break-words">
          <span className="sr-only">{t('toolActivity.description')}: </span>
          {task.description}
        </p>
      ) : null}
      <TaskFacts task={task} />
    </div>
  );
}

/**
 * A to-do with more recorded (a description, an owner, what it blocks or waits on) opens to show
 * it.
 */
function TodoRow({ task }: { task: ActivityTask }) {
  const t = useT();
  const detailId = useId();
  const row = useRef<HTMLLIElement>(null);
  const [open, setOpen] = useState(false);
  const more = Boolean(
    task.description || task.owner || task.blockedBy.length || task.blocks.length,
  );
  const status = task.status ? statusLabel(t, task.status) : null;
  const line = (
    <>
      <TodoMark status={task.status} />
      {task.id ? (
        <span className="shrink-0 break-all font-mono text-[12px] leading-5 text-muted">
          #{task.id}
        </span>
      ) : null}
      <span className="min-w-0 flex-1 break-words text-[13px] leading-5 text-foreground">
        {task.subject}
      </span>
      {/* The mark says a common status; any other is written out. */}
      {status ? (
        <span className={MARKED.has(task.status ?? '') ? 'sr-only' : STATUS_TEXT}>{status}</span>
      ) : null}
      {more ? <DisclosureChevron open={open} className="mt-[3px] text-muted" /> : null}
    </>
  );
  const rowClass = 'flex w-full min-w-0 items-start gap-2.5 rounded-lg px-3 py-2 text-left';
  return (
    <li ref={row}>
      {more ? (
        <button
          type="button"
          onClick={() => {
            glideAround(row.current, { closing: [document.getElementById(detailId)] });
            setOpen((shown) => !shown);
          }}
          aria-expanded={open}
          aria-controls={detailId}
          className={`ui-focus-ring ${rowClass} ui-press-wide hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11`}
        >
          {line}
        </button>
      ) : (
        <div className={rowClass}>{line}</div>
      )}
      {more && open ? <TodoDetail id={detailId} task={task} /> : null}
    </li>
  );
}

/** The to-dos or the subagents that `ActivityWindow` lists. */
export function ActivityList({
  kind,
  overview,
  openSubagentKey,
  onOpenSubagent,
}: {
  kind: 'todos' | 'subagents';
  overview: ActivityOverview;
  openSubagentKey?: string | null;
  onOpenSubagent: (key: string) => void;
}) {
  const t = useT();
  const tasks = overview.taskActivity?.tasks ?? [];
  return kind === 'todos' ? (
    <div className="px-1 pb-3 pt-2">
      {overview.taskActivity?.explanation ? (
        <p className="break-words px-3 pb-1.5 pt-1 text-xs leading-5 text-secondary">
          {overview.taskActivity.explanation}
        </p>
      ) : null}
      {tasks.length === 0 ? (
        <p className="px-3 pb-1.5 pt-1 text-[13px] leading-5 text-secondary">
          {t('activityWindow.noTodos')}
        </p>
      ) : (
        <ul className="space-y-px">
          {tasks.map((task, index) => (
            <TodoRow key={`${task.id ?? index}:${index}`} task={task} />
          ))}
        </ul>
      )}
    </div>
  ) : (
    <ul className="space-y-3 p-4">
      {overview.subagents.map((agent) => {
        const open = agent.key === openSubagentKey;
        const agentTitle = agent.activity.description ?? activityTitle(t, agent.activity.title);
        return (
          <li
            key={agent.key}
            aria-current={open || undefined}
            onClick={(event) => {
              if (!open && !ownClick(event)) onOpenSubagent(agent.key);
            }}
            className={`relative min-w-0 space-y-2.5 rounded-lg border p-3 pr-10 ${
              open
                ? 'border-border-strong'
                : 'cursor-pointer border-border transition-colors hover:border-border-control hover:bg-surface-hover/60'
            }`}
          >
            {open ? (
              <span className="absolute right-3 top-3 text-[12px] font-medium text-foreground">
                {t('activityWindow.current')}
              </span>
            ) : (
              <IconButton
                onClick={() => onOpenSubagent(agent.key)}
                label={t('activityWindow.switch', { title: agentTitle })}
                tip={t('activityWindow.switchTitle')}
                size="sm"
                className="absolute right-1.5 top-1.5"
              >
                <ForwardIcon />
              </IconButton>
            )}
            <ToolActivityDetails activity={agent.activity} />
            {agent.reply ? (
              <DelegationReplyDetails reply={agent.reply} />
            ) : agent.activity.states.length === 0 ? (
              <p className="text-[12px] text-muted">{t('activityWindow.stateNotRecorded')}</p>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
