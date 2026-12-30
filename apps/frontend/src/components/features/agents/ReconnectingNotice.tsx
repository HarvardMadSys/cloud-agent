'use client';

import { Spinner } from '@/components/ui/Spinner';
import { useT } from '@/components/providers';
import { useConnectionLost, useReconnecting } from '@/lib/api/serverReach';
import { ExitGhost } from '@/lib/exitGhost';

/** What to say while the server does not answer. */
export function useConnectionText(): string | null {
  const t = useT();
  const lost = useConnectionLost();
  return lost && t(`shell.${lost}`);
}

/**
 * The one place the shell says the control plane stopped answering (`serverReach.ts`). It takes no
 * height, so showing it moves nothing, and the status region stays in the page so a screen reader
 * hears it. On a phone the bar of a task shows it instead (`task-header.css`).
 */
export function ReconnectingNotice() {
  const lost = useConnectionText();
  return (
    <div role="status" className="pointer-events-none relative z-40 h-0">
      {lost && (
        <span className="ui-enter absolute left-1/2 top-2 inline-flex -translate-x-1/2 items-center gap-2 whitespace-nowrap rounded-full border border-border bg-surface-raised px-3 py-1 text-xs text-foreground shadow-card">
          <Spinner className="text-muted" />
          {lost}
          <ExitGhost />
        </span>
      )}
    </div>
  );
}

/**
 * Dims what the last reads showed while the shell is reconnecting, except on a phone, which loses
 * its connection often and is read on without one. Dimming makes the element a
 * stacking context, so `raised` gives a level of its own to one whose popups reach over the page.
 */
export function useStaleFade(raised = ''): string {
  const stale = useReconnecting();
  return `transition-opacity duration-enter motion-reduce:transition-none${stale ? ` opacity-60 phone:opacity-100 ${raised}` : ''}`;
}
