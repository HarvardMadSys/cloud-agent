'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { formatTokens } from '@/lib/metricFormat';
import { ContextBar, type ContextChip } from '../composer/ContextBar';
import { goalChip, mcpChips, skillsChip, sshChips } from '../composer/contextChips';
import { useOpenThreadContext } from '../context/threadContextData';
import type { useThreadComposerMcp } from '../mcp/useThreadComposerMcp';
import type { ComposerSsh } from '../ssh/useComposerSsh';
import { useLatestRequest } from './latestRequestContext';

/** Whether two selections name the same skills. */
function sameSkills(a: readonly SelectedSkillApi[], b: readonly SelectedSkillApi[]): boolean {
  const ids = new Set(b.map((skill) => skill.id));
  return a.length === ids.size && a.every((skill) => ids.has(skill.id));
}

/**
 * What is selected for the next message besides its text: the MCP and SSH
 * servers that are on, the skills, and the estimated size of the tool schemas
 * the latest request's run sent, when the request meter measured them. The
 * line shows while a server is on or the skills differ from the last turn's.
 * A typed `/goal` sets the task's goal and sends nothing else, so the line has
 * the goal alone. The project is in the header and an active goal in its own
 * band, so neither is repeated.
 */
export function FollowUpContextBar({
  draft,
  skills,
  sentSkills,
  onOpenSkills,
  mcp,
  mcpBlocked,
  ssh,
  disabled,
  hidden,
  returnFocus,
}: {
  draft: string;
  skills: readonly SelectedSkillApi[];
  /** The skills of the turn the page shows. */
  sentSkills: readonly SelectedSkillApi[] | undefined;
  onOpenSkills: () => void;
  mcp: ReturnType<typeof useThreadComposerMcp>;
  mcpBlocked: boolean;
  /** Its choices are read when the + menu opens, so its chips come after that. */
  ssh?: ComposerSsh;
  disabled: boolean;
  hidden: boolean;
  returnFocus: RefObject<HTMLElement>;
}) {
  const t = useT();
  const tools = useLatestRequest()?.tools;
  const openContext = useOpenThreadContext();
  const goal = goalChip(draft, t);
  const added = [...(mcpBlocked ? [] : mcpChips(mcp, t)), ...(ssh ? sshChips(ssh) : [])];
  const changed = goal.length === 0 && (added.length > 0 || !sameSkills(skills, sentSkills ?? []));
  const chips: ContextChip[] = goal;
  if (changed) chips.push(...added, ...skillsChip(skills, onOpenSkills, t));
  if (changed && tools) {
    chips.push({
      key: 'tools',
      kind: t('contextBar.toolSchemas'),
      value: formatTokens(tools.tokens),
      title: t('contextBar.toolSchemasTitle', { count: tools.count }),
      onOpen: openContext,
    });
  }
  return <ContextBar chips={chips} disabled={disabled} hidden={hidden} returnFocus={returnFocus} />;
}
