'use client';

import { useId, useRef, useState, type MouseEvent } from 'react';
import { useT } from '@/components/providers';
import { glideAround } from '@/lib/glide';
import type { ActivityOverview } from './activityOverview';
import type { ActivityTask } from './toolActivity';
import {
  DelegationReplyDetails,
  ToolActivityDetails,
  MARKED,
  activityTitle,
  statusLabel,
} from './ToolActivityDetails';

export function ActivityIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={1.8}
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="m4 6 1.5 1.5L8 5M11 6h9m-16 6 1.5 1.5L8 11m3 1h9m-16 6 1.5 1.5L8 17m3 1h9"
      />
    </svg>
  );
}

/**
 * Whether a click on a subagent card belongs to something inside it rather
 * than the card: its own controls, its expandable instructions, or the end of
 * selecting its text.
 */
function ownClick(event: MouseEvent<HTMLElement>): boolean {
  const target = event.target as Element;
  if (target.closest('a, button, details, input, select, textarea')) return true;
  const selection = window.getSelection();
  return (
    !!selection && !selection.isCollapsed && event.currentTarget.contains(selection.anchorNode)
  );
}

/** The mark before a to-do: a check when completed, a dot while in progress, a ring otherwise. */
function TodoMark({ status }: { status?: string }) {
  if (status === 'completed') {
    return (
      <svg
        aria-hidden="true"
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.4}
        className="mt-0.5 h-4 w-4 shrink-0 text-status-success"
      >
        <circle cx="8" cy="8" r="6.25" />
        <path strokeLinecap="round" strokeLinejoin="round" d="m5.5 8.25 1.75 1.75 3.25-3.5" />
      </svg>
    );
  }
  const failed = status === 'failed' || status === 'errored';
  return (
    <span aria-hidden="true" className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
      <span
        className={
          status === 'in_progress'
            ? 'h-2 w-2 rounded-full bg-accent'
            : `h-3 w-3 rounded-full border-[1.5px] ${failed ? 'border-status-error' : 'border-border-strong'}`
        }
      />
    </span>
  );
}

/** What else a to-do recorded: its description, its owner, what it waits on and what it blocks. */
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
      {task.owner || task.blockedBy.length || task.blocks.length ? (
        <dl className="space-y-0.5">
          {(
            [
              ['toolActivity.owner', task.owner ?? ''],
              ['toolActivity.blockedBy', task.blockedBy.map((id) => `#${id}`).join(', ')],
              ['toolActivity.blocks', task.blocks.map((id) => `#${id}`).join(', ')],
            ] as const
          ).map(([label, value]) =>
            value ? (
              <div key={label} className="flex min-w-0 flex-wrap gap-x-2">
                <dt className="text-muted">{t(label)}</dt>
                <dd className="min-w-0 break-words text-foreground">{value}</dd>
              </div>
            ) : null,
          )}
        </dl>
      ) : null}
    </div>
  );
}

/**
 * One to-do: its mark, number, subject and status. A to-do with more recorded
 * (a description, an owner, what it blocks or waits on) opens to show it.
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
      {/* The mark says a common status; any other is written out. None recorded, none said. */}
      {status ? (
        <span className={MARKED.has(task.status ?? '') ? 'sr-only' : STATUS_TEXT}>{status}</span>
      ) : null}
      {more ? (
        <svg
          aria-hidden="true"
          viewBox="0 0 10 10"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.4}
          className={`mt-[5px] h-2.5 w-2.5 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none ${
            open ? 'rotate-90' : ''
          }`}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="m3.75 2.5 2.5 2.5-2.5 2.5" />
        </svg>
      ) : null}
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

/** At most this many to-dos get a segment each; a longer list reads as one bar. */
const MAX_SEGMENTS = 24;

function TodoProgress({ tasks }: { tasks: readonly ActivityTask[] }) {
  const done = tasks.filter((task) => task.status === 'completed').length;
  const each = tasks.length <= MAX_SEGMENTS;
  return (
    <div aria-hidden="true" className="flex gap-[3px] px-4">
      {each ? (
        tasks.map((task, index) => (
          <span
            key={`${task.id ?? index}:${index}`}
            className={`h-0.5 min-w-0 flex-1 rounded-full ${
              task.status === 'completed'
                ? 'bg-status-success'
                : task.status === 'in_progress'
                  ? 'bg-accent'
                  : 'bg-border'
            }`}
          />
        ))
      ) : (
        <span className="h-0.5 flex-1 overflow-hidden rounded-full bg-border">
          <span
            className="block h-full rounded-full bg-status-success"
            style={{ width: `${(done / tasks.length) * 100}%` }}
          />
        </span>
      )}
    </div>
  );
}

const STATUS_TEXT = 'shrink-0 text-[12px] leading-5 text-muted';

const HEADER_BUTTON =
  'ui-focus-ring ui-press rounded-md p-1.5 text-muted hover:bg-surface-hover hover:text-foreground';

/**
 * The selected turn's recorded to-dos, or the agents it delegated to, in the
 * pane beside the conversation (`JobActivityPane`): one list at a time, each
 * with its own way in.
 */
export function ActivityWindow({
  kind,
  overview,
  turnNo,
  attemptNo,
  onClose,
  openSubagentKey,
  onOpenSubagent,
}: {
  kind: 'todos' | 'subagents';
  overview: ActivityOverview;
  turnNo: number;
  attemptNo: number;
  onClose: () => void;
  /** The subagent whose conversation the page is showing, if any. */
  openSubagentKey?: string | null;
  onOpenSubagent: (key: string) => void;
}) {
  const t = useT();
  const tasks = overview.taskActivity?.tasks ?? [];
  if (kind === 'subagents' && overview.subagents.length === 0) return null;

  const name = t(`activityWindow.name.${kind}`);
  const listTitle = t(kind === 'todos' ? 'activityWindow.tasks' : 'activityWindow.subagents');
  // The to-do list goes by the call that recorded it, a plan or a task list.
  const title =
    kind === 'todos' && overview.taskActivity
      ? activityTitle(t, overview.taskActivity.title)
      : listTitle;
  const completed = tasks.filter((task) => task.status === 'completed').length;

  return (
    <>
      <header className="flex shrink-0 items-center gap-2 py-2 pl-4 pr-2">
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
            <h2 className="text-sm font-semibold tracking-tight text-foreground">{title}</h2>
            <p className="text-[13px] text-muted">
              {t('turnNavigation.turn', { turn: turnNo })}
              {attemptNo > 0 ? ` · ${t('turnNavigation.attempt', { attempt: attemptNo })}` : ''}
            </p>
          </div>
        </div>
        <span className="shrink-0 text-[13px] tabular-nums text-muted">
          {kind === 'todos' ? (
            // "6 of 6" where it is seen; the whole sentence where it is heard.
            <>
              <span aria-hidden="true">
                {t('toolActivity.tasksProgress', { completed, total: tasks.length })}
              </span>
              <span className="sr-only">
                {t('toolActivity.tasksDone', { completed, total: tasks.length })}
              </span>
            </>
          ) : (
            overview.subagents.length
          )}
        </span>
        <div className="flex shrink-0 items-center">
          <button
            type="button"
            onClick={onClose}
            aria-label={t('activityWindow.close', { name })}
            className={HEADER_BUTTON}
          >
            <svg
              aria-hidden="true"
              className="h-4 w-4"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={1.8}
            >
              <path strokeLinecap="round" d="m6 6 12 12M18 6 6 18" />
            </svg>
          </button>
        </div>
      </header>
      {kind === 'todos' && tasks.length > 0 ? (
        <TodoProgress tasks={tasks} />
      ) : (
        <div className="mx-4 h-px bg-border" />
      )}
      <div
        role="region"
        aria-label={t('activityWindow.details', { title: listTitle })}
        tabIndex={0}
        className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
      >
        {kind === 'todos' ? (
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
              const agentTitle =
                agent.activity.description ?? activityTitle(t, agent.activity.title);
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
                    <button
                      type="button"
                      onClick={() => onOpenSubagent(agent.key)}
                      aria-label={t('activityWindow.switch', { title: agentTitle })}
                      title={t('activityWindow.switchTitle')}
                      className={`absolute right-2 top-2 ${HEADER_BUTTON}`}
                    >
                      <svg
                        aria-hidden="true"
                        className="h-4 w-4"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                        strokeWidth={1.8}
                      >
                        <path strokeLinecap="round" strokeLinejoin="round" d="m9 6 6 6-6 6" />
                      </svg>
                    </button>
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
        )}
      </div>
    </>
  );
}
