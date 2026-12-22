'use client';

import { useT } from '@/components/providers';
import { useReconnecting } from '@/lib/api/serverReach';
import { ExitGhost } from '@/lib/exitGhost';

/**
 * The one place the shell says the control plane stopped answering, once it
 * has not answered for a few seconds (`serverReach.ts`). The reads that went
 * unanswered keep what they show, without an error of their own, and read
 * again once the server answers.
 *
 * It lies over the top of the page, under the header, in a place that takes
 * no height, so showing and hiding it moves nothing. The status region stays
 * in the page, so a screen reader hears it say so.
 */
export function ReconnectingNotice() {
  const t = useT();
  const reconnecting = useReconnecting();
  return (
    <div role="status" className="pointer-events-none relative z-40 h-0">
      {reconnecting && (
        <span className="ui-enter absolute left-1/2 top-2 inline-flex -translate-x-1/2 items-center gap-2 whitespace-nowrap rounded-full border border-border bg-surface-raised px-3 py-1 text-xs text-foreground shadow-card">
          <span
            aria-hidden="true"
            className="h-3 w-3 shrink-0 animate-spin rounded-full border-[1.5px] border-muted/60 border-t-transparent motion-reduce:animate-none"
          />
          {t('shell.reconnecting')}
          <ExitGhost />
        </span>
      )}
    </div>
  );
}

/**
 * The classes that dim what the last reads showed while the shell says it is
 * reconnecting: the task list, and the view of the open task. The header, the
 * composer and the notice keep their contrast, so the owner can still read and
 * type. The fade is instant when the owner asks for less motion.
 *
 * Dimming makes the element a stacking context: a popup inside it that is not
 * portaled is drawn at the element's level. `raised` gives the element a level
 * of its own while it is dimmed, for one whose popups reach over the page.
 */
export function useStaleFade(raised = ''): string {
  const stale = useReconnecting();
  return `transition-opacity duration-enter motion-reduce:transition-none${stale ? ` opacity-60 ${raised}` : ''}`;
}
