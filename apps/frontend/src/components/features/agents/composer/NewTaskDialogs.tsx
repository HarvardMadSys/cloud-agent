'use client';

import { Suspense } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi, AgentPluginInputApi } from '@/lib/api/agents';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { PluginSelectionDialog, SkillSelectionDialog } from '../job-detail/LazyPanels';
import { SkillSelectionLoading } from '../skills/SkillSelectionFrame';
import { ComposerDialogLoading } from './ComposerDialogLoading';

/**
 * The plus menu's Plugins and Skills dialogs for a new task, each loaded when
 * first opened, with a loading dialog meanwhile.
 */
export function NewTaskDialogs({
  pluginsOpen,
  setPluginsOpen,
  runtime,
  plugins,
  setPlugins,
  pluginBlockedReason,
  skillsOpen,
  setSkillsOpen,
  config,
  selectedSkills,
  setChosenSkills,
}: {
  pluginsOpen: boolean;
  setPluginsOpen: (open: boolean) => void;
  runtime: string;
  plugins: AgentPluginInputApi[];
  setPlugins: (plugins: AgentPluginInputApi[]) => void;
  pluginBlockedReason?: string;
  skillsOpen: boolean;
  setSkillsOpen: (open: boolean) => void;
  config: AgentConfigApi | null;
  selectedSkills: SelectedSkillApi[];
  setChosenSkills: (skills: SelectedSkillApi[]) => void;
}) {
  const t = useT();
  return (
    <>
      {pluginsOpen ? (
        <Suspense
          fallback={
            <ComposerDialogLoading
              title={t('plugins.title')}
              onClose={() => setPluginsOpen(false)}
            />
          }
        >
          <PluginSelectionDialog
            runtime={runtime}
            selected={plugins}
            onChange={setPlugins}
            onClose={() => setPluginsOpen(false)}
            blockedReason={pluginBlockedReason}
          />
        </Suspense>
      ) : null}
      {skillsOpen ? (
        <Suspense fallback={<SkillSelectionLoading onClose={() => setSkillsOpen(false)} />}>
          <SkillSelectionDialog
            limits={config?.skill_limits}
            selected={selectedSkills}
            onClose={() => setSkillsOpen(false)}
            onApply={(skills) => {
              // Only a real change is recorded. Leaving the selection alone keeps
              // `chosenSkills` null, which is what makes the request omit
              // `skill_ids` and let the server resolve account defaults.
              const originalIds = new Set(selectedSkills.map((skill) => skill.id));
              if (
                skills.length !== originalIds.size ||
                skills.some((skill) => !originalIds.has(skill.id))
              ) {
                setChosenSkills(skills);
              }
              setSkillsOpen(false);
            }}
          />
        </Suspense>
      ) : null}
    </>
  );
}
