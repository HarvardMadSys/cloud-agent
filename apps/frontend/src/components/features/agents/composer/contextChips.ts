// The chips of the composer's context line (`ContextBar`), made from what a
// composer already holds. Nothing is read for them.

import type { SelectedSkillApi } from '@/lib/api/skills';
import type { Translator } from '@/lib/i18n/translate';
import type { McpChoice } from '../mcp/useComposerMcp';
import type { ComposerSsh } from '../ssh/useComposerSsh';
import { parseGoalCommand } from './composerCommands';
import type { ContextChip } from './ContextBar';

/** The one skill's name, or how many there are; opens the skills dialog. */
export function skillsChip(
  skills: readonly SelectedSkillApi[],
  onOpen: () => void,
  t: Translator,
): ContextChip[] {
  if (skills.length === 0) return [];
  return [
    {
      key: 'skills',
      kind: t('attach.skills'),
      value: skills.length === 1 ? skills[0].name : String(skills.length),
      title: skills.map((skill) => skill.name).join(', '),
      onOpen,
    },
  ];
}

/** Each MCP server that is on, which its chip turns off. */
export function mcpChips(
  mcp: {
    choices: McpChoice[];
    toggle: (connection: McpChoice['connection'], on: boolean) => void;
  },
  t: Translator,
): ContextChip[] {
  return mcp.choices
    .filter((choice) => choice.selected)
    .map(({ connection, toolCount, busy }) => ({
      key: `mcp:${connection.id}`,
      kind: 'MCP',
      value: connection.label,
      title: toolCount
        ? `${connection.label} · ${t('attach.mcpTools', { count: toolCount })}`
        : connection.label,
      onRemove: () => void mcp.toggle(connection, false),
      busy,
    }));
}

/** Each SSH server that is on, which its chip turns off. */
export function sshChips(ssh: Pick<ComposerSsh, 'choices' | 'saving' | 'toggle'>): ContextChip[] {
  return ssh.choices
    .filter((choice) => choice.selected && !choice.blocked)
    .map(({ id, name, login }) => ({
      key: `ssh:${id}`,
      kind: 'SSH',
      value: name,
      title: login,
      onRemove: () => ssh.toggle(id, false),
      busy: ssh.saving,
    }));
}

/** The draft is `/goal` and an objective: it is sent as the task's goal. */
export function goalChip(draft: string, t: Translator): ContextChip[] {
  const goal = parseGoalCommand(draft);
  return goal?.kind === 'set'
    ? [{ key: 'goal', kind: t('attach.goal'), title: t('contextBar.goalTitle') }]
    : [];
}
