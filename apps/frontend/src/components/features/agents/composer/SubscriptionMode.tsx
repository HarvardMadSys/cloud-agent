'use client';

import type { AgentConfigApi } from '@/lib/api/agents';
import { useModelSetup } from '@/components/features/agents/models/modelSetup';
import { DisclosingSlot } from '@/components/ui/Disclosing';
import { ModelConnectionNotice } from './ModelConnectionNotice';
import type { ComposerModes } from './useComposerMode';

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
