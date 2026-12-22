'use client';

import { useCallback, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import type { SelectedSkillApi } from '@/lib/api/skills';
import type { useComposerMcp } from '../mcp/useComposerMcp';
import type { ComposerSsh } from '../ssh/useComposerSsh';
import { ContextBar, type ContextChip } from './ContextBar';
import { goalChip, mcpChips, skillsChip, sshChips } from './contextChips';

/** The environment a new task runs in: its name, and whether the owner picked it. */
export function useEnvironmentSummary() {
  const [environment, setEnvironment] = useState({ name: '', chosen: false });
  const onChange = useCallback(
    (name: string, chosen: boolean) => setEnvironment({ name, chosen }),
    [],
  );
  return { ...environment, onChange };
}

/**
 * What is selected for a new task besides its prompt. The line shows once
 * something differs from an untouched composer, and then has the skills too.
 * The project is in the picker under it, and an environment is named only when
 * it is not the project's default.
 */
export function NewTaskContextBar({
  task,
  environment,
  onOpenEnvironment,
  skills,
  skillsChosen,
  onOpenSkills,
  mcp,
  ssh,
  plugins,
  onOpenPlugins,
  disabled,
  returnFocus,
}: {
  task: string;
  environment: { name: string; chosen: boolean };
  onOpenEnvironment: () => void;
  skills: readonly SelectedSkillApi[];
  /** The owner changed the skills from the account's defaults. */
  skillsChosen: boolean;
  onOpenSkills: () => void;
  mcp: ReturnType<typeof useComposerMcp>;
  ssh: ComposerSsh;
  plugins: number;
  onOpenPlugins: () => void;
  disabled: boolean;
  returnFocus: RefObject<HTMLElement>;
}) {
  const t = useT();
  // The dialog gives focus back to what had it. A choice made there can take
  // the chip that opened it away, and the message box stays.
  const opening = (open: () => void) => () => {
    returnFocus.current?.focus();
    open();
  };
  const added: ContextChip[] = [...mcpChips(mcp, t), ...sshChips(ssh)];
  if (plugins > 0) {
    const kind = t('plugins.title');
    added.push({ key: 'plugins', kind, value: String(plugins), onOpen: opening(onOpenPlugins) });
  }
  added.push(...goalChip(task, t));
  if (environment.chosen && environment.name) {
    const { name } = environment;
    const kind = t('contextBar.environment');
    const onOpen = opening(onOpenEnvironment);
    added.push({ key: 'environment', kind, value: name, title: name, onOpen });
  }
  const changed = added.length > 0 || skillsChosen;
  // What was added leads, so a narrow line cuts the skills short.
  const chips = changed ? [...added, ...skillsChip(skills, opening(onOpenSkills), t)] : [];
  return <ContextBar chips={chips} disabled={disabled} returnFocus={returnFocus} />;
}
