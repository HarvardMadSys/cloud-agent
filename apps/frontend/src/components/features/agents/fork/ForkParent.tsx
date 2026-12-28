'use client';

import { createContext, useContext } from 'react';
import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import type { Translator } from '@/lib/i18n/translate';
import { TaskLink } from '../taskMove';
import type { ForkParent, InheritedSteps } from './forkLineage';

const ForkParentContext = createContext<ForkParent | null>(null);

export const ForkParentProvider = ForkParentContext.Provider;

function useForkParent(): ForkParent | null {
  return useContext(ForkParentContext);
}

function forkedFromText(t: Translator, parent: ForkParent): string {
  if (parent.title) return t('fork.from', { title: parent.title });
  return t(parent.state === 'missing' ? 'fork.fromDeleted' : 'fork.fromAnother');
}

/** Nothing when the page shows no fork or the task it came from was deleted. */
export function ForkParentLink({ className = '' }: { className?: string }) {
  const t = useT();
  const parent = useForkParent();
  if (!parent || parent.state === 'missing') return null;
  return (
    <TaskLink
      to={{ jobId: parent.anchorJobId, title: parent.title }}
      className={`ui-focus-ring rounded-sm ui-link ${className}`}
    >
      {t('fork.openParent')}
    </TaskLink>
  );
}

/** On a task that was made to work on the same files as the one it came from. */
export function SharedWorkspaceBadge({ sandboxId }: { sandboxId?: string | null }) {
  const t = useT();
  const parent = useForkParent();
  if (!parent || !sandboxId || parent.sandboxId !== sandboxId) return null;
  const detail = parent.title
    ? t('fork.sharedWorkspaceTitle', { title: parent.title })
    : t('fork.sharedWorkspaceTitleAnother');
  return (
    <Tooltip content={detail}>
      <span
        // Focusable so a keyboard reaches the tooltip.
        role="note"
        aria-label={t('fork.sharedWorkspace')}
        tabIndex={0}
        className="ui-focus-ring inline-flex shrink-0 items-center gap-1 self-center rounded-md bg-amber-50 px-1.5 text-xs font-medium text-amber-800 ring-1 ring-inset ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-300 dark:ring-amber-400/20"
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

/** What the divider says of the inherited steps while they are not all shown. */
const INHERITED_NOTE = {
  idle: 'fork.inheritedLoading',
  loading: 'fork.inheritedLoading',
  ready: null,
  partial: 'fork.inheritedPartial',
  failed: 'fork.inheritedUnavailable',
} as const;

/** The line in a fork's trajectory between the steps it inherited and its own. */
export function TrajectoryForkDivider({ inherited }: { inherited: InheritedSteps }) {
  const t = useT();
  const parent = useForkParent();
  if (!parent) return null;
  const note = INHERITED_NOTE[inherited.status];
  return (
    <div
      data-list-row
      data-fork-divider
      className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 border-y border-dashed border-gray-300 bg-gray-50/70 px-3 py-1.5 text-[12px] dark:border-white/15 dark:bg-white/[0.03]"
    >
      <span className="font-medium text-gray-700 dark:text-gray-200">
        {forkedFromText(t, parent)}
      </span>
      {parent.turnNo > 0 ? (
        <span className="text-muted">{t('fork.atTurn', { turn: parent.turnNo })}</span>
      ) : null}
      {note ? <span className="basis-full text-secondary sm:basis-auto">{t(note)}</span> : null}
      {inherited.retry ? (
        <button
          type="button"
          onClick={inherited.retry}
          className="ui-focus-ring rounded-sm ui-link"
        >
          {t('fork.retry')}
        </button>
      ) : null}
      <ForkParentLink className="sm:ml-auto" />
    </div>
  );
}
