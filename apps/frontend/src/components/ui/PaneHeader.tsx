'use client';

import type { ComponentPropsWithRef, ReactNode } from 'react';

import { Badge } from './Badge';
import { IconButton } from './IconButton';
import { CloseIcon } from './icons';

/**
 * The head of a side pane or window: what it shows, its own actions, and the button that closes
 * it. The cross ends where the pane's content does.
 */
export function PaneHeader({
  eyebrow,
  title,
  count,
  meta,
  actions,
  ruled = true,
  close,
}: {
  /** A line above the title, such as where the thing shown is. */
  eyebrow?: ReactNode;
  /** Cut where the pane is narrow, and then whole under the pointer. */
  title: string;
  /** How many things the pane lists. */
  count?: ReactNode;
  /** Beside the title, such as the turn it is about. */
  meta?: ReactNode;
  actions?: ReactNode;
  /** The hairline under it, for a pane that draws nothing of its own there. */
  ruled?: boolean;
  /** The close button's name, what it does, and whatever else the pane sets on it. */
  close: Omit<ComponentPropsWithRef<typeof IconButton>, 'children'>;
}) {
  return (
    <header
      className={`flex shrink-0 items-center gap-1 py-2 pl-4 pr-2.5 ${ruled ? 'border-b border-border' : ''}`}
    >
      <div className="min-w-0 flex-1">
        {eyebrow ? <p className="text-[12px] font-medium text-muted">{eyebrow}</p> : null}
        <div className="flex min-w-0 flex-wrap items-center gap-x-2">
          <h2 title={title} className="min-w-0 truncate text-sm font-semibold text-foreground">
            {title}
          </h2>
          {count === undefined ? null : <Badge>{count}</Badge>}
          {meta ? <p className="text-[12px] text-muted">{meta}</p> : null}
        </div>
      </div>
      {actions}
      <IconButton size="sm" {...close}>
        <CloseIcon />
      </IconButton>
    </header>
  );
}
