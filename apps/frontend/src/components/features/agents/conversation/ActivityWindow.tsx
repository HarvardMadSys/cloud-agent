'use client';

import type { MouseEvent } from 'react';
import { useT } from '@/components/providers';
import { hasActivityOverview, type ActivityOverview } from './activityOverview';
import { DelegationReplyDetails, ToolActivityDetails, activityTitle } from './ToolActivityDetails';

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

/**
 * The selected turn's recorded to-dos and delegated agents, in the pane beside
 * the conversation (`JobActivityPane`). The to-do list's own heading, which
 * names the call that recorded it, is the section's one heading.
 */
export function ActivityWindow({
  overview,
  turnNo,
  attemptNo,
  onClose,
  openSubagentKey,
  onOpenSubagent,
}: {
  overview: ActivityOverview;
  turnNo: number;
  attemptNo: number;
  onClose: () => void;
  /** The subagent whose conversation the page is showing, if any. */
  openSubagentKey?: string | null;
  onOpenSubagent: (key: string) => void;
}) {
  const t = useT();
  if (!hasActivityOverview(overview)) return null;

  const taskActivity = overview.taskActivity?.tasks.length ? overview.taskActivity : undefined;

  return (
    <>
      <header className="flex shrink-0 items-start gap-3 border-b border-border px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold text-gray-900 dark:text-gray-100">
            {t('activityWindow.title')}
          </h2>
          <p className="mt-0.5 text-[12px] text-gray-500 dark:text-gray-400">
            {t('turnNavigation.turn', { turn: turnNo })}
            {attemptNo > 0 ? ` · ${t('turnNavigation.attempt', { attempt: attemptNo })}` : ''}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={onClose}
            aria-label={t('activityWindow.close')}
            className="rounded-md p-1 text-muted transition-colors hover:bg-gray-100 hover:text-gray-700 focus-visible:outline-focus dark:hover:bg-white/5 dark:hover:text-gray-200"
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
      <div
        role="region"
        aria-label={t('activityWindow.details')}
        tabIndex={0}
        className="min-h-0 flex-1 space-y-6 overflow-x-hidden overflow-y-auto p-4 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
      >
        {taskActivity ? (
          <section aria-label={t('activityWindow.tasksOverview')}>
            <ToolActivityDetails activity={taskActivity} />
          </section>
        ) : null}
        {overview.subagents.length > 0 ? (
          <section aria-label={t('activityWindow.subagentsOverview')} className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-gray-400">
                {t('activityWindow.subagents')}
              </h3>
              <span className="text-[12px] tabular-nums text-muted">
                {overview.subagents.length}
              </span>
            </div>
            <ul className="space-y-3">
              {overview.subagents.map((agent) => {
                const open = agent.key === openSubagentKey;
                const title = agent.activity.description ?? activityTitle(t, agent.activity.title);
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
                        : 'cursor-pointer border-gray-200 transition-colors hover:border-gray-300 hover:bg-gray-50 dark:border-white/10 dark:hover:border-white/20 dark:hover:bg-white/5'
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
                        aria-label={t('activityWindow.switch', { title })}
                        title={t('activityWindow.switchTitle')}
                        className="absolute right-2 top-2 rounded-md p-1 text-muted transition-colors hover:bg-gray-100 hover:text-gray-700 focus-visible:outline-focus dark:hover:bg-white/10 dark:hover:text-gray-200"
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
                      <p className="text-[12px] text-muted">
                        {t('activityWindow.stateNotRecorded')}
                      </p>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </section>
        ) : null}
      </div>
    </>
  );
}
