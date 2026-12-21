'use client';

import Link from 'next/link';
import { createContext, useContext } from 'react';
import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import type { Translator } from '@/lib/i18n/translate';
import type { ForkParent, InheritedSteps } from './forkLineage';

const ForkParentContext = createContext<ForkParent | null>(null);

/** The task the shown fork came from, for the views that mention it; null when it is not a fork. */
export const ForkParentProvider = ForkParentContext.Provider;

export function useForkParent(): ForkParent | null {
  return useContext(ForkParentContext);
}

/** "Forked from “title”", or what the page can say without the title. */
export function forkedFromText(t: Translator, parent: ForkParent): string {
  if (parent.title) return t('fork.from', { title: parent.title });
  return t(parent.state === 'missing' ? 'fork.fromDeleted' : 'fork.fromAnother');
}

/**
 * A link to the task the shown fork came from, opened at its newest turn.
 * Nothing when the page shows no fork or that task was deleted.
 */
export function ForkParentLink({ className = '' }: { className?: string }) {
  const t = useT();
  const parent = useForkParent();
  if (!parent || parent.state === 'missing') return null;
  return (
    <Link
      href={`/${encodeURIComponent(parent.anchorJobId)}`}
      className={`ui-focus-ring rounded-sm text-accent underline-offset-2 hover:underline ${className}`}
    >
      {t('fork.openParent')}
    </Link>
  );
}

/**
 * The fork's mark in its header: it shares its workspace with the task it came
 * from. A fork does not copy files, so a change in either shows in both.
 * `shared`: the fork still has that workspace.
 */
export function SharedWorkspaceBadge({ shared }: { shared: boolean }) {
  const t = useT();
  const parent = useForkParent();
  if (!parent || !shared) return null;
  const detail = parent.title
    ? t('fork.sharedWorkspaceTitle', { title: parent.title })
    : t('fork.sharedWorkspaceTitleAnother');
  return (
    <Tooltip content={detail}>
      <span
        // A note named by its text, which may be shown only as its icon.
        // Focusable so a keyboard reaches the tooltip; it does nothing else.
        role="note"
        aria-label={t('fork.sharedWorkspace')}
        tabIndex={0}
        className="ui-focus-ring inline-flex shrink-0 items-center gap-1 self-center rounded-md bg-amber-50 px-1.5 py-0.5 text-xs font-medium text-amber-800 ring-1 ring-inset ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-300 dark:ring-amber-400/20"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="h-3 w-3"
        >
          <path d="M5 3v6.5M11 3v1.5a3 3 0 0 1-3 3H5" />
          <circle cx="5" cy="11.5" r="1.5" />
          <circle cx="11" cy="3" r="1" />
        </svg>
        <span className="agent-conversation-badge-label">{t('fork.sharedWorkspace')}</span>
      </span>
    </Tooltip>
  );
}

const INHERITED_NOTE = {
  idle: 'fork.inheritedLoading',
  loading: 'fork.inheritedLoading',
  ready: 'fork.inheritedNote',
  partial: 'fork.inheritedPartial',
  failed: 'fork.inheritedUnavailable',
} as const;

/**
 * The line in a fork's trajectory between the steps it inherited and its own:
 * where it was forked from and at which turn, with a link to that task.
 */
export function TrajectoryForkDivider({ inherited }: { inherited: InheritedSteps }) {
  const t = useT();
  const parent = useForkParent();
  if (!parent) return null;
  return (
    <div
      data-fork-divider
      className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 border-y border-dashed border-gray-300 bg-gray-50/70 px-3 py-1.5 text-[12px] dark:border-white/15 dark:bg-white/[0.03]"
    >
      <span className="font-medium text-gray-700 dark:text-gray-200">
        {forkedFromText(t, parent)}
      </span>
      {parent.turnNo > 0 ? (
        <span className="text-muted">{t('fork.atTurn', { turn: parent.turnNo })}</span>
      ) : null}
      <span className="basis-full text-muted sm:basis-auto">
        {t(INHERITED_NOTE[inherited.status])}
      </span>
      {inherited.retry ? (
        <button
          type="button"
          onClick={inherited.retry}
          className="ui-focus-ring rounded-sm text-accent underline-offset-2 hover:underline"
        >
          {t('fork.retry')}
        </button>
      ) : null}
      <ForkParentLink className="sm:ml-auto" />
    </div>
  );
}
