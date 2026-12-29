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
import { usePhone } from '@/lib/phoneScreen';
import { useLatestRequest } from './latestRequestContext';
import { changedModelChips } from './MessageControls';
import type { useJobComposerSettings } from './useJobComposerSettings';

function sameSkills(a: readonly SelectedSkillApi[], b: readonly SelectedSkillApi[]): boolean {
  const ids = new Set(b.map((skill) => skill.id));
  return a.length === ids.size && a.every((skill) => ids.has(skill.id));
}

/**
 * What is selected for the next message besides its text. It shows while a server is on or the
 * skills differ from the last turn's; a typed `/goal` sends nothing else, so it has the goal
 * alone.
 */
export function FollowUpContextBar({
  draft,
  settings,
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
  settings: ReturnType<typeof useJobComposerSettings>;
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
  // No control in a phone's message box shows them.
  const phone = usePhone();
  const tools = useLatestRequest()?.tools;
  const openContext = useOpenThreadContext();
  const goal = goalChip(draft, t);
  const added = [...(mcpBlocked ? [] : mcpChips(mcp, t)), ...(ssh ? sshChips(ssh) : [])];
  const changed = goal.length === 0 && (added.length > 0 || !sameSkills(skills, sentSkills ?? []));
  const chips: ContextChip[] = goal;
  if (phone && goal.length === 0) chips.push(...changedModelChips(settings, t));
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
