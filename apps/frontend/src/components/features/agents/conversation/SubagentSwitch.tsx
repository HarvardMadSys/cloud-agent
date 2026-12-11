'use client';

// The way from a delegating call in the transcript to the conversation of the
// subagent it started.

import { createContext, useContext } from 'react';

import { useT } from '@/components/providers';
import type { AgentEvent } from '../types';
import { activityTitle } from './ToolActivityDetails';
import { Chevron } from './activityIcons';
import type { OverviewSubagent } from './activityOverview';

/**
 * The subagent a delegating call started, when its own conversation can be
 * shown. It carries what the subagent was started for rather than a name, so
 * the switch names it in the reader's language.
 */
export type SubagentOfCall = (
  jobId: string,
  event: Extract<AgentEvent, { kind: 'tool_use' }>,
) =>
  | { activity: Pick<OverviewSubagent['activity'], 'description' | 'title'>; open: () => void }
  | undefined;

/**
 * Supplied by the page around the main conversation, so a delegating call can
 * switch to the subagent it started. Absent elsewhere, including inside a
 * subagent's own conversation.
 */
export const SubagentLinks = createContext<SubagentOfCall | null>(null);

export function SubagentSwitch({
  event,
  jobId,
  compact = false,
}: {
  event: Extract<AgentEvent, { kind: 'tool_use' }>;
  jobId?: string;
  compact?: boolean;
}) {
  const t = useT();
  const subagentOf = useContext(SubagentLinks);
  const subagent = jobId && subagentOf ? subagentOf(jobId, event) : undefined;
  if (!subagent) return null;
  // As the Tasks & subagents window names it: by the task the model gave it,
  // or else by what the call does.
  const { description, title } = subagent.activity;
  return (
    <button
      type="button"
      onClick={subagent.open}
      aria-label={t('activityWindow.switch', { title: description ?? activityTitle(t, title) })}
      title={t('activityWindow.switchTitle')}
      className="ui-focus-ring inline-flex shrink-0 items-center gap-0.5 rounded text-[11px] font-medium text-crimson hover:underline dark:text-crimson-light"
    >
      {compact ? null : t('subagent.switch')}
      <Chevron />
    </button>
  );
}
