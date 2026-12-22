'use client';

import { useId, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { DISCLOSURE_SUMMARY, DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Markdown } from '@/components/ui/Markdown';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import {
  recordedAgentStates,
  recordedAgentTargets,
  recordedTasks,
  type DelegationReply,
  type ToolActivity,
  type ToolActivityTitle,
} from './toolActivity';

const STATUS_LABELS: Record<string, TranslationKey> = {
  pending: 'toolActivity.status.pending',
  in_progress: 'toolActivity.status.inProgress',
  completed: 'toolActivity.status.completed',
  blocked: 'toolActivity.status.blocked',
  failed: 'toolActivity.status.failed',
  cancelled: 'toolActivity.status.cancelled',
  deleted: 'toolActivity.status.deleted',
  running: 'toolActivity.status.running',
  pending_init: 'toolActivity.status.starting',
  pendingInit: 'toolActivity.status.starting',
  errored: 'toolActivity.status.errored',
  shutdown: 'toolActivity.status.closed',
  not_found: 'toolActivity.status.notFound',
  notFound: 'toolActivity.status.notFound',
};

/**
 * The names `parseToolActivity` gives a call, keyed as it gives them. Typed by
 * its `ToolActivityTitle`, so a name added or renamed there must be given its
 * words here.
 */
const ACTIVITY_TITLES: Record<ToolActivityTitle, TranslationKey> = {
  Plan: 'toolActivity.title.plan',
  Tasks: 'toolActivity.title.tasks',
  'Create task': 'toolActivity.title.createTask',
  'Update task': 'toolActivity.title.updateTask',
  'Task list': 'toolActivity.title.taskList',
  'Task details': 'toolActivity.title.taskDetails',
  'Delegate task': 'toolActivity.title.delegate',
  'Start subagent': 'toolActivity.title.start',
  'Message subagent': 'toolActivity.title.message',
  'Wait for subagents': 'toolActivity.title.wait',
  'Close subagent': 'toolActivity.title.close',
  'Resume subagent': 'toolActivity.title.resume',
  'Follow up with subagent': 'toolActivity.title.followUp',
  'Interrupt subagent': 'toolActivity.title.interrupt',
  'List subagents': 'toolActivity.title.list',
};

const PROMPT_LABELS: Record<'Prompt' | 'Message', TranslationKey> = {
  Prompt: 'toolActivity.prompt',
  Message: 'toolActivity.message',
};

/**
 * A recorded call's name in the reader's language. The parsed activity keeps
 * its English name, which the overview also compares.
 */
export function activityTitle(t: Translator, title: ToolActivityTitle): string {
  return t(ACTIVITY_TITLES[title]);
}

/** A recorded status in the reader's language; one the page does not know reads as recorded. */
export function statusLabel(t: Translator, value?: string): string {
  if (!value) return t('runDetails.notRecorded');
  return Object.hasOwn(STATUS_LABELS, value) ? t(STATUS_LABELS[value]) : value;
}

export function Status({ value }: { value?: string }) {
  const t = useT();
  const tone =
    value === 'completed'
      ? 'bg-emerald-50 text-status-success dark:bg-emerald-500/10'
      : value === 'failed' || value === 'errored'
        ? 'bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-400'
        : value === 'in_progress' || value === 'running'
          ? 'bg-amber-50 text-amber-700 dark:bg-amber-500/10 dark:text-amber-400'
          : 'bg-gray-100 text-gray-500 dark:bg-white/5 dark:text-gray-400';
  return (
    <span className={`shrink-0 rounded px-1.5 py-0.5 text-[12px] ${tone}`}>
      {statusLabel(t, value)}
    </span>
  );
}

/**
 * A to-do's state: a check once done, a dot while in progress, an empty ring
 * while pending. Those three are said by the mark alone, in words only to a
 * screen reader; any other recorded state keeps its chip, and a to-do with no
 * recorded state shows none.
 */
/** The statuses a to-do's mark shows on its own; any other is also written out. */
export const MARKED = new Set(['completed', 'in_progress', 'pending']);

function TaskMark({ status }: { status?: string }) {
  const done = status === 'completed';
  return (
    <span
      aria-hidden="true"
      className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border text-[10px] ${
        done
          ? 'border-emerald-300 text-status-success dark:border-emerald-500/40'
          : 'border-gray-300 text-muted dark:border-gray-600'
      }`}
    >
      {done ? '✓' : status === 'in_progress' ? '•' : ''}
    </span>
  );
}

function TaskState({ status }: { status?: string }) {
  const t = useT();
  if (!status) return null;
  if (!MARKED.has(status)) return <Status value={status} />;
  return <span className="sr-only">{t(STATUS_LABELS[status])}</span>;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-wrap gap-x-2 gap-y-0.5 text-xs">
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words text-gray-600 dark:text-gray-300">{children}</dd>
    </div>
  );
}

/** A reading of recorded instructions and states, not a derived execution result. */
export function ToolActivityDetails({
  activity,
  output,
  isError,
}: {
  activity: ToolActivity;
  output?: string;
  isError?: boolean;
}) {
  const t = useT();
  const title = activityTitle(t, activity.title);
  if (activity.kind === 'tasks') {
    const resultTasks = !isError && output ? recordedTasks(output) : [];
    const tasks = activity.tasks.length ? activity.tasks : resultTasks;
    const completed = tasks.filter((task) => task.status === 'completed').length;
    return (
      <section aria-label={title} className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-medium text-gray-700 dark:text-gray-200">{title}</h3>
          {tasks.length ? (
            // "6 of 6" where it is seen; the whole sentence where it is heard.
            <span className="text-[12px] tabular-nums text-muted">
              <span aria-hidden="true">
                {t('toolActivity.tasksProgress', { completed, total: tasks.length })}
              </span>
              <span className="sr-only">
                {t('toolActivity.tasksDone', { completed, total: tasks.length })}
              </span>
            </span>
          ) : null}
        </div>
        {activity.explanation ? (
          <p className="break-words text-xs text-gray-500 dark:text-gray-400">
            {activity.explanation}
          </p>
        ) : null}
        {tasks.length ? (
          <ul className="space-y-2">
            {tasks.map((task, index) => (
              <li key={`${task.id ?? index}:${index}`} className="flex items-start gap-2">
                <TaskMark status={task.status} />
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                    {task.id ? (
                      <span className="min-w-0 break-all font-mono text-[12px] text-muted">
                        #{task.id}
                      </span>
                    ) : null}
                    <span className="min-w-0 break-words text-xs text-gray-700 dark:text-gray-200">
                      {task.subject}
                    </span>
                    <TaskState status={task.status} />
                  </div>
                  {task.description ? (
                    <details className="text-xs text-gray-500 dark:text-gray-400">
                      <summary className={`${DISCLOSURE_SUMMARY} w-fit`}>
                        <DisclosureChevron />
                        {t('toolActivity.description')}
                      </summary>
                      <p className="mt-1 whitespace-pre-wrap break-words">{task.description}</p>
                    </details>
                  ) : null}
                  {task.owner || task.blockedBy.length || task.blocks.length ? (
                    <dl className="space-y-0.5">
                      {task.owner ? (
                        <Field label={t('toolActivity.owner')}>{task.owner}</Field>
                      ) : null}
                      {task.blockedBy.length ? (
                        <Field label={t('toolActivity.blockedBy')}>
                          {task.blockedBy.map((id) => `#${id}`).join(', ')}
                        </Field>
                      ) : null}
                      {task.blocks.length ? (
                        <Field label={t('toolActivity.blocks')}>
                          {task.blocks.map((id) => `#${id}`).join(', ')}
                        </Field>
                      ) : null}
                    </dl>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-muted">{t('toolActivity.noTasks')}</p>
        )}
      </section>
    );
  }

  const resultStates = !isError && output ? recordedAgentStates(output) : [];
  const states = resultStates.length ? resultStates : activity.states;
  const targets = [
    ...new Set([...activity.targets, ...(!isError && output ? recordedAgentTargets(output) : [])]),
  ];
  const named = targets.join(', ');
  // One row of meta, not one per field: a delegation card carries at most a
  // handful of recorded details, and the transcript stacks many of them.
  const meta = [
    activity.agentType,
    activity.model,
    activity.background === undefined
      ? undefined
      : t(activity.background ? 'toolActivity.background' : 'toolActivity.foreground'),
    targets.length
      ? t(targets.length === 1 ? 'toolActivity.target' : 'toolActivity.targets', { targets: named })
      : undefined,
  ].filter((value): value is string => !!value);
  return (
    <section aria-label={title} className="min-w-0 space-y-1.5">
      <h3 className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-xs font-medium text-gray-700 dark:text-gray-200">
        {activity.description ?? title}
        {activity.description && activity.description !== activity.title ? (
          <>
            {' '}
            <span className="min-w-0 font-normal text-muted">{title}</span>
          </>
        ) : null}
      </h3>
      {meta.length ? (
        <p className="flex min-w-0 flex-wrap gap-x-3 gap-y-0.5 text-xs text-gray-500 dark:text-gray-400">
          {meta.map((value) => (
            <span key={value} className="min-w-0 break-words">
              {value}
            </span>
          ))}
        </p>
      ) : null}
      {activity.prompt ? (
        <details className="w-fit max-w-full rounded-md border border-gray-100 text-xs dark:border-white/5">
          <summary className={`${DISCLOSURE_SUMMARY} px-2 py-1 text-gray-500 dark:text-gray-400`}>
            <DisclosureChevron />
            {t(PROMPT_LABELS[activity.promptLabel])}
          </summary>
          <p className="max-h-60 overflow-auto whitespace-pre-wrap border-t border-gray-100 px-2 py-2 text-gray-600 [overflow-wrap:anywhere] dark:border-white/5 dark:text-gray-300">
            {activity.prompt}
          </p>
        </details>
      ) : null}
      {states.length ? (
        <ul className="space-y-1">
          {states.map((state) => (
            <li key={state.id} className="min-w-0 space-y-1.5">
              <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
                <span className="min-w-0 break-all font-mono text-[12px] text-gray-500 dark:text-gray-400">
                  {state.id}
                </span>
                <Status value={state.status} />
              </div>
              {state.message ? (
                // Codex reports a finished agent's answer, or its error, as
                // the message of the state it returns to the main agent.
                <DelegationReplyDetails
                  reply={{
                    state: state.status === 'errored' ? 'failed' : 'received',
                    text: state.message,
                  }}
                  showStatus={false}
                />
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

const LONG_REPLY_CHARACTERS = 600;
const LONG_REPLY_LINES = 8;

function ReplyNote({ children }: { children: ReactNode }) {
  return <p className="text-[12px] text-muted">{children}</p>;
}

/** What a delegating call returned to the main agent, read only from its recorded result. */
export function DelegationReplyDetails({
  reply,
  showStatus = true,
}: {
  reply: DelegationReply;
  /** Off where the agent's state is already shown beside the reply. */
  showStatus?: boolean;
}) {
  const t = useT();
  const [expanded, setExpanded] = useState(false);
  const bodyId = useId();

  if (reply.state === 'waiting') return <ReplyNote>{t('toolActivity.replyWaiting')}</ReplyNote>;
  if (reply.state === 'not_recorded') {
    return <ReplyNote>{t('toolActivity.replyNotRecorded')}</ReplyNote>;
  }
  if (reply.state === 'background') {
    return <ReplyNote>{t('toolActivity.replyBackground')}</ReplyNote>;
  }
  const status = !showStatus ? undefined : reply.state === 'received' ? reply.status : reply.state;
  const { text } = reply;
  if (!text && reply.state !== 'received') {
    return (
      <p className="flex flex-wrap items-center gap-2 text-[12px] text-gray-500 dark:text-gray-400">
        {status ? <Status value={status} /> : null}
        {t(
          reply.state === 'failed'
            ? 'toolActivity.delegationFailed'
            : 'toolActivity.delegationInterrupted',
        )}
      </p>
    );
  }
  const long =
    !!text && (text.length > LONG_REPLY_CHARACTERS || text.split('\n').length > LONG_REPLY_LINES);
  const collapsed = long && !expanded;
  return (
    <section aria-label={t('toolActivity.reply')} className="min-w-0 space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="text-[12px] font-medium text-gray-500 dark:text-gray-400">
          {t('toolActivity.returned')}
        </h4>
        {status ? <Status value={status} /> : null}
      </div>
      {text ? (
        <div
          id={bodyId}
          className={`min-w-0 [overflow-wrap:anywhere] ${
            reply.state === 'failed'
              ? 'text-rose-700 dark:text-rose-300'
              : 'text-gray-700 dark:text-gray-200'
          } ${
            collapsed
              ? 'max-h-40 overflow-hidden [mask-image:linear-gradient(to_bottom,black_60%,transparent)]'
              : ''
          }`}
        >
          <Markdown text={text} />
        </div>
      ) : (
        <ReplyNote>{t('toolActivity.noText')}</ReplyNote>
      )}
      {reply.truncated ? (
        <p role="note" className="text-[12px] text-amber-700 dark:text-amber-300">
          {t('toolActivity.truncated')}
        </p>
      ) : null}
      {long ? (
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => setExpanded((value) => !value)}
          className="rounded text-[12px] font-medium text-gray-500 hover:text-gray-800 focus-visible:outline-focus dark:text-gray-400 dark:hover:text-gray-100"
        >
          {t(expanded ? 'toolActivity.showLess' : 'toolActivity.showFull')}
        </button>
      ) : null}
    </section>
  );
}
