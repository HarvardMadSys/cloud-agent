'use client';

import { useT } from '@/components/providers';
import { TaskLink } from '../taskMove';
import type { AgentJob } from '../types';

/** Names the task this one is a fork of, with a link to it. */
export function ForkedFrom({
  source,
  className,
}: {
  source: AgentJob['forkedFrom'];
  className: string;
}) {
  const t = useT();
  if (!source) return null;
  return (
    <span
      className={`min-w-0 truncate text-secondary ${className}`}
      title={`${t('conversationPage.forkedFrom')} ${source.title}`}
    >
      {t('conversationPage.forkedFrom')}{' '}
      <TaskLink
        to={source}
        className="ui-focus-ring rounded-sm hover:text-foreground hover:underline"
      >
        {source.title}
      </TaskLink>
    </span>
  );
}
