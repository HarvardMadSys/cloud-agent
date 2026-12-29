'use client';

import { Suspense } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi, AgentPluginInputApi } from '@/lib/api/agents';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { PluginSelectionDialog, SkillSelectionDialog } from '../job-detail/LazyPanels';
import { SkillSelectionLoading } from '../skills/SkillSelectionFrame';
import { ComposerDialogLoading } from './ComposerDialogLoading';
import type { OpenPopup } from './useOpenPopup';

export function NewTaskDialogs({
  popup,
  runtime,
  plugins,
  setPlugins,
  pluginBlockedReason,
  config,
  selectedSkills,
  setChosenSkills,
}: {
  popup: OpenPopup;
  runtime: string;
  plugins: AgentPluginInputApi[];
  setPlugins: (plugins: AgentPluginInputApi[]) => void;
  pluginBlockedReason?: string;
  config: AgentConfigApi | null;
  selectedSkills: SelectedSkillApi[];
  setChosenSkills: (skills: SelectedSkillApi[]) => void;
}) {
  const t = useT();
  return (
    <>
      {popup.isOpen('plugins') ? (
        <Suspense
          fallback={
            <ComposerDialogLoading
              title={t('plugins.title')}
              onClose={() => popup.close('plugins')}
            />
          }
        >
          <PluginSelectionDialog
            runtime={runtime}
            selected={plugins}
            onChange={setPlugins}
            onClose={() => popup.close('plugins')}
            blockedReason={pluginBlockedReason}
          />
        </Suspense>
      ) : null}
      {popup.isOpen('skills') ? (
        <Suspense fallback={<SkillSelectionLoading onClose={() => popup.close('skills')} />}>
          <SkillSelectionDialog
            limits={config?.skill_limits}
            selected={selectedSkills}
            onClose={() => popup.close('skills')}
            onApply={(skills) => {
              // An unchanged selection keeps `chosenSkills` null, so the request omits `skill_ids`
              // and the server resolves the account's defaults.
              const originalIds = new Set(selectedSkills.map((skill) => skill.id));
              if (
                skills.length !== originalIds.size ||
                skills.some((skill) => !originalIds.has(skill.id))
              ) {
                setChosenSkills(skills);
              }
              popup.close('skills');
            }}
          />
        </Suspense>
      ) : null}
    </>
  );
}
