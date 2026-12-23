'use client';

// Where the task stands, in one line on top of the composer: "To-dos 6 of 6 · Elapsed 2m 48s · 45
// tool calls". The figures are the whole task's (`conversationMetrics`) and open the Context tab.
// It never wraps, and on a phone keeps the to-dos alone, since each line there comes out of the
// transcript's height.

import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import { ActivityIcon } from '../conversation/ActivityWindow';
import type { ActivityOverview } from '../conversation/activityOverview';
import { useOpenThreadContext } from '../context/threadContextData';
import { isLiveRunState, type RunState } from '../runState';
import { useConversationMetrics, type ConversationMetrics } from './conversationMetrics';
import { ACTIVITY_PANE_ID } from './JobActivityPane';

export interface ComposerTodosControl {
  overview: ActivityOverview;
  open: boolean;
  toggle: () => void;
  /**
   * The page is still reading the conversation's events, so to-dos found meanwhile are history,
   * not news.
   */
  loading?: boolean;
}

/** Null when the turn recorded no to-dos. */
export function todoProgress(overview: ActivityOverview): { done: number; total: number } | null {
  const tasks = overview.taskActivity?.tasks ?? [];
  if (!tasks.length) return null;
  const done = tasks.filter((task) => task.status === 'completed').length;
  return { done, total: tasks.length };
}

/** "Elapsed 2m 48s · 45 tool calls", or null when there is nothing to say yet. */
export function figuresText(
  { elapsed, toolCalls }: Pick<ConversationMetrics, 'elapsed' | 'toolCalls'>,
  t: Translator,
) {
  const words = toolCalls === 1 ? 'threadStats.toolCalls.one' : 'threadStats.toolCalls.other';
  const parts = [
    elapsed === null ? null : t('threadStats.elapsed', { duration: elapsed }),
    toolCalls !== null && toolCalls > 0 ? t(words, { count: toolCalls }) : null,
  ].filter((part): part is string => part !== null);
  return parts.length > 0 ? parts.join(' · ') : null;
}

/** The figures and whether their time leaves runs out, or null with nothing to say. */
function taskFigures(
  metrics: ConversationMetrics | null,
  t: Translator,
): { text: string; leftOut: boolean } | null {
  if (!metrics) return null;
  const text = figuresText(metrics, t);
  return text === null ? null : { text, leftOut: metrics.elapsed !== null && metrics.leftOut };
}

const FRESH_MS = 2400;

/**
 * Whether the to-do list just grew while the pane was closed. Growth counts only once the page has
 * read the conversation's events (`loaded`).
 */
function useFreshTodos(count: number, open: boolean, loaded: boolean): boolean {
  const seen = useRef(count);
  // `loaded` as of the previous render: a count that grows in the render that finishes the read is
  // still history.
  const wasLoaded = useRef(loaded);
  const [fresh, setFresh] = useState(false);
  useEffect(() => {
    const grew = wasLoaded.current && loaded && count > seen.current;
    wasLoaded.current = loaded;
    seen.current = count;
    if (!grew) {
      setFresh(false);
      return undefined;
    }
    setFresh(true);
    // Opening the pane hides the mark but leaves this timer running.
    const timer = window.setTimeout(() => setFresh(false), FRESH_MS);
    return () => window.clearTimeout(timer);
  }, [count, loaded]);
  return fresh && !open;
}

function Todos({
  todo,
  done,
  total,
  fresh,
}: {
  todo: ComposerTodosControl;
  done: number;
  total: number;
  fresh: boolean;
}) {
  const t = useT();
  const { open, toggle } = todo;
  return (
    <button
      type="button"
      onClick={(event) => {
        const control = event.currentTarget;
        toggle();
        // Closing returns focus to the first toggle that shows, the header's where it has one; one
        // closed from here stays here.
        if (open) control.focus();
      }}
      aria-expanded={open}
      aria-controls={ACTIVITY_PANE_ID}
      data-activity-toggle="todos"
      aria-label={t('composer.todosLabel', { done, total })}
      data-fresh={fresh ? 'true' : undefined}
      className={`ui-focus-ring relative flex h-6 shrink-0 items-center gap-1.5 rounded-md px-1.5 ui-press-wide hover:bg-surface-hover hover:text-foreground aria-expanded:text-foreground [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:-inset-y-2.5 [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:content-[''] ${
        fresh
          ? 'ring-2 ring-amber-300/80 ui-pulse motion-reduce:animate-none dark:ring-amber-500/40'
          : ''
      }`}
    >
      <ActivityIcon />
      <span className="font-medium text-foreground">{t('composer.todos')}</span>
      <span className="tabular-nums">{t('composer.todosProgress', { done, total })}</span>
    </button>
  );
}

function Figures({
  figures,
  live,
  leftOut,
}: {
  figures: string;
  live: boolean;
  /** The time leaves out a run that is not loaded or has no time yet. */
  leftOut: boolean;
}) {
  const t = useT();
  const openContext = useOpenThreadContext();
  const title = leftOut
    ? `${t('threadStats.title')}\n${t('trajectory.time.partial')}`
    : t('threadStats.title');
  return (
    <span
      role="group"
      aria-label={t('threadStats.region')}
      className="flex min-w-0 items-center gap-1.5 px-1.5 max-sm:hidden"
    >
      {live ? (
        <span
          aria-hidden="true"
          className="h-1.5 w-1.5 shrink-0 ui-pulse rounded-full bg-status-info motion-reduce:animate-none"
        />
      ) : null}
      {openContext ? (
        <button
          type="button"
          onClick={openContext}
          title={title}
          className="min-w-0 truncate whitespace-nowrap tabular-nums underline-offset-2 hover:text-foreground hover:underline focus-visible:text-foreground"
        >
          {figures}
        </button>
      ) : (
        <span title={title} className="min-w-0 truncate whitespace-nowrap tabular-nums">
          {figures}
        </span>
      )}
    </span>
  );
}

export function ComposerStatusLine({
  todo,
  run,
  attached,
}: {
  todo?: ComposerTodosControl;
  run: RunState;
  /** Whether a message box is below it, for the line to sit on its top edge. */
  attached: boolean;
}) {
  const t = useT();
  const metrics = useConversationMetrics();
  const progress = todo ? todoProgress(todo.overview) : null;
  const fresh = useFreshTodos(progress?.total ?? 0, todo?.open ?? false, !todo?.loading);
  const figures = taskFigures(metrics, t);
  if (!progress && !figures) {
    // Keep the line's height until its first figure, so the box below does not move.
    return metrics ? <div aria-hidden="true" className="h-7 max-sm:hidden" /> : null;
  }
  const frame = attached ? 'mx-3 rounded-t-lg border-b-0' : 'mb-2 rounded-lg';
  return (
    <div
      className={`flex h-7 min-w-0 items-center gap-1.5 border border-border/70 bg-surface-muted px-1.5 text-[12px] leading-4 text-secondary ${frame} ${
        progress ? '' : 'max-sm:hidden'
      }`}
    >
      {todo && progress ? <Todos todo={todo} {...progress} fresh={fresh} /> : null}
      {progress && figures ? (
        <span aria-hidden="true" className="max-sm:hidden">
          ·
        </span>
      ) : null}
      {figures ? (
        <Figures figures={figures.text} leftOut={figures.leftOut} live={isLiveRunState(run)} />
      ) : null}
    </div>
  );
}
