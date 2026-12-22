'use client';

import { createContext, useContext } from 'react';

import { useT } from '@/components/providers';
import type { ToolUseEvent } from '../types';
import { activityTitle } from './ToolActivityDetails';
import { Chevron } from './activityIcons';
import type { OverviewSubagent } from './activityOverview';

/** The subagent a delegating call started, when its own conversation can be shown. */
export type SubagentOfCall = (
  jobId: string,
  event: ToolUseEvent,
) =>
  | { activity: Pick<OverviewSubagent['activity'], 'description' | 'title'>; open: () => void }
  | undefined;

/**
 * Supplied by the page around the main conversation; absent elsewhere, including inside a
 * subagent's own conversation.
 */
export const SubagentLinks = createContext<SubagentOfCall | null>(null);

export function SubagentSwitch({
  event,
  jobId,
  compact = false,
}: {
  event: ToolUseEvent;
  jobId?: string;
  compact?: boolean;
}) {
  const t = useT();
  const subagentOf = useContext(SubagentLinks);
  const subagent = jobId && subagentOf ? subagentOf(jobId, event) : undefined;
  if (!subagent) return null;
  const { description, title } = subagent.activity;
  return (
    <button
      type="button"
      onClick={subagent.open}
      aria-label={t('activityWindow.switch', { title: description ?? activityTitle(t, title) })}
      title={t('activityWindow.switchTitle')}
      className="ui-focus-ring inline-flex shrink-0 items-center gap-0.5 rounded text-[12px] font-medium ui-link"
    >
      {compact ? null : t('subagent.switch')}
      <Chevron />
    </button>
  );
}
