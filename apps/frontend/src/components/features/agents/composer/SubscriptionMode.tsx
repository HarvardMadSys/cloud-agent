'use client';

import type { AgentConfigApi } from '@/lib/api/agents';
import { useModelSetup } from '@/components/features/agents/models/modelSetup';
import { DisclosingSlot } from '@/components/ui/Disclosing';
import { ModelConnectionNotice } from './ModelConnectionNotice';
import type { ComposerModes } from './useComposerMode';
import type { useComposerModel } from './useComposerModel';

/** Whether a model connection has to be set up first, which a notice over the task box says. */
export function useModelNotice(
  config: AgentConfigApi | null,
  modes: Pick<ComposerModes, 'mode'>,
): boolean {
  const { setup } = useModelSetup();
  const needed = setup !== null || config?.model_connection_required === true;
  return config !== null && needed && modes.mode !== 'subscription';
}

/**
 * Whether New task says that a model is still to be chosen. Not while something else is said of it,
 * a connection to set up or a pick that cannot run, nor while the service cannot start a task, nor
 * on the last visit's config, which may be from before the owner's first turn.
 */
export function modelToChoose(
  config: AgentConfigApi | null,
  modes: Pick<ComposerModes, 'mode'>,
  model: Pick<ReturnType<typeof useComposerModel>, 'missingModel' | 'unavailableHint'>,
  provisional: boolean,
): boolean {
  if (!model.missingModel || model.unavailableHint || provisional) return false;
  if (config?.github_load_status === 'unavailable') return false;
  return modes.mode === 'subscription' || config?.model_connection_required !== true;
}

/**
 * What the owner's model connections need before anything can run, which a plan does not use, and
 * how far setting them up is.
 */
export function ComposerModeNotices({
  config,
  modes,
}: {
  config: AgentConfigApi | null;
  modes: Pick<ComposerModes, 'mode'>;
}) {
  const shown = useModelNotice(config, modes);
  return (
    <DisclosingSlot>
      {config && shown ? <ModelConnectionNotice config={config} setupStays /> : null}
    </DisclosingSlot>
  );
}
