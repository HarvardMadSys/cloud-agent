'use client';

// Where the task stands, in one 28px line on top of the composer: how far the
// agent's to-do list has come, how long the task's runs have taken and how
// many tool calls they made, "To-dos 6 of 6 · Elapsed 2m 48s · 45 tool calls".
// It is the page's one place for those figures: the turns' own footers keep
// only what was measured of each run, and the To-dos and subagents pane, which
// the to-dos open, lists the items.
//
// The time and the count are the whole task's, from the Trajectory tab's own
// records (`conversationMetrics`), and open the Context tab, which has the
// rest: the tokens the agents reported, cache hits, output speed and where the
// time went. While the run is live (`runState`) a dot before the time pulses,
// except where the reader asked for reduced motion, and the time counts up.
//
// When the list grows while the pane is closed, the to-dos are marked for a
// moment, with a pulse where motion is allowed, rather than the pane opening.
//
// It stays one line however narrow the column: it is cut short rather than
// wrapped. On a phone, narrower than
// the `sm` breakpoint (640px), it keeps the to-dos alone, since each line of
// the sticky block comes out of the transcript's height there; the header's
// pill keeps the run's time.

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
  /** The shown turn's recorded to-dos and subagents; only its to-do list is counted. */
  overview: ActivityOverview;
  /** Whether the To-dos and subagents pane is showing. */
  open: boolean;
  toggle: () => void;
  /**
   * The page is still reading the conversation's events. To-dos found while it
   * reads are the conversation's history, not news, so they are not marked.
   */
  loading?: boolean;
}

/** How many of the turn's to-dos are done, of how many; null when it recorded none. */
export function todoProgress(overview: ActivityOverview): { done: number; total: number } | null {
  const tasks = overview.taskActivity?.tasks ?? [];
  if (!tasks.length) return null;
  const done = tasks.filter((task) => task.status === 'completed').length;
  return { done, total: tasks.length };
}

/**
 * The task's figures, "Elapsed 2m 48s · 45 tool calls", or null when there is
 * nothing to say yet. A running turn counts up from the start its row records,
 * as the trajectory's own time does (`liveAttempts`). One whose row does not
 * say when it started is left out until it ends, which the tooltip says. The
 * count is in the words a turn's own line uses.
 */
export function figuresText(
  { elapsed, toolCalls }: Pick<ConversationMetrics, 'elapsed' | 'toolCalls'>,
  t: Translator,
) {
  const words = toolCalls === 1 ? 'turnFooter.toolCalls.one' : 'turnFooter.toolCalls.other';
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

/** How long the to-dos are marked after the list grows, in milliseconds. */
const FRESH_MS = 2400;

/**
 * Whether the to-do list just grew while the pane was closed. The to-dos are
 * marked for a moment in place of opening the pane over the output. The list
 * the page loads with is not marked: growth counts only once the page has read
 * the conversation's events (`loaded`), from the count it had when it finished.
 */
export function useFreshTodos(count: number, open: boolean, loaded: boolean): boolean {
  const seen = useRef(count);
  // Whether the events had been read by the render before this one, so a count
  // that grows in the render that finishes the read is still the history's.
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
    // The mark always expires: opening the pane hides it but leaves this timer running.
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
  /** The list just grew while the pane was closed. */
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
        // Closing returns focus to the header's toggle; one closed from here stays here.
        if (open) control.focus();
      }}
      aria-expanded={open}
      aria-controls={ACTIVITY_PANE_ID}
      aria-label={t('composer.todosLabel', { done, total })}
      data-fresh={fresh ? 'true' : undefined}
      className={`ui-focus-ring relative flex h-6 shrink-0 items-center gap-1.5 rounded-md px-1.5 transition-colors duration-[var(--ui-duration-fast)] ease-[var(--ui-ease)] hover:bg-surface-hover hover:text-foreground aria-expanded:text-foreground [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:-inset-y-2.5 [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:content-[''] ${
        fresh ? 'ring-2 ring-amber-300/80 motion-safe:animate-pulse dark:ring-amber-500/40' : ''
      }`}
    >
      <ActivityIcon />
      <span className="font-medium text-foreground">{t('composer.todos')}</span>
      <span className="tabular-nums">{t('composer.todosProgress', { done, total })}</span>
    </button>
  );
}

/** The task's figures, which open the Context tab where it can be opened. */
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
          className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-status-info motion-reduce:animate-none"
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
  /** Where the run stands (`runState`): while it is live the time counts up. */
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
    // On a conversation page the line's height is kept until its first
    // figure, so the box below it does not move when that arrives.
    return metrics ? <div aria-hidden="true" className="h-7 max-sm:hidden" /> : null;
  }
  const frame = attached ? 'mx-3 rounded-t-lg border-b-0' : 'mb-2 rounded-lg';
  return (
    <div
      className={`flex h-7 min-w-0 items-center gap-1.5 border border-border/70 bg-surface-muted px-1.5 text-[12px] leading-4 text-muted ${frame} ${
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
