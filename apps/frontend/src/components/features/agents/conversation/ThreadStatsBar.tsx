'use client';

// The whole conversation in one short line under the composer: how long its
// turns ran and how many tool calls they made, "Task 3m 44s · 12 tool calls".
// It names the task because the end of the newest turn shows that run's own
// figures, which start with "This run" (`TurnFooter`), and both lines are on
// screen together. The numbers come from the Trajectory tab's own records (see
// `conversationMetrics`), and the line opens the Context tab, which has the
// rest: the tokens the agents reported, cache hits, output speed and where the
// time went.
//
// It stays one line however narrow the column: with the workspace open beside
// the chat, it is cut short rather than wrapped under the composer. A screen
// narrower than the `sm` breakpoint (640 px), a phone, does not draw it: the
// composer's controls already wrap there, and each line of the sticky block
// comes out of the transcript's height. The run's header keeps the Trajectory
// tab, which shows the time as Recorded execution and lists each tool call.

import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import { useOpenThreadContext } from '../context/threadContextData';
import {
  useConversationMetrics,
  type ConversationMetrics,
} from '../job-detail/conversationMetrics';

/**
 * The line's words, or null when there is nothing to say yet.
 *
 * A turn still running has no elapsed time of its own, so the sum carries the
 * trajectory's "≥" until it ends; a conversation whose first turn is running
 * shows only its tool calls. The count is in the words a turn's own line uses.
 */
export function statsText(
  { elapsed, toolCalls }: ConversationMetrics,
  t: Translator,
): string | null {
  const words = toolCalls === 1 ? 'turnFooter.toolCalls.one' : 'turnFooter.toolCalls.other';
  const counted = toolCalls !== null && toolCalls > 0 ? t(words, { count: toolCalls }) : null;
  const parts = [elapsed, counted].filter((part): part is string => part !== null);
  return parts.length > 0 ? t('threadStats.line', { figures: parts.join(' · ') }) : null;
}

export function ThreadStatsBar() {
  const t = useT();
  const metrics = useConversationMetrics();
  const openContext = useOpenThreadContext();
  const text = metrics ? statsText(metrics, t) : null;
  if (!text) return null;
  const title = t('threadStats.title');
  return (
    <div
      className="mt-1.5 flex min-w-0 justify-center px-2 text-[11px] text-muted max-sm:hidden"
      aria-label={t('threadStats.region')}
    >
      {openContext ? (
        <button
          type="button"
          onClick={openContext}
          title={title}
          className="min-w-0 truncate whitespace-nowrap tabular-nums underline-offset-2 hover:text-foreground hover:underline focus-visible:text-foreground"
        >
          {text}
        </button>
      ) : (
        <span title={title} className="min-w-0 truncate whitespace-nowrap tabular-nums">
          {text}
        </span>
      )}
    </div>
  );
}
