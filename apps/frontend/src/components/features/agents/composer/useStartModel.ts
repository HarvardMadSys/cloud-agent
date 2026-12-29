import { useCallback, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import {
  listedChoices,
  NO_MODEL,
  resolvedChoice,
  sameChoice,
  type ModelChoice,
} from './modelSource';
import { modeRuntimes, sourceMode } from '@/components/features/agents/models/providedModels';

/** What New task starts on until the owner picks. */
export interface StartModel {
  /** The model the server resolved for the owner. */
  choice: ModelChoice;
  /** The agents of that model's mode that run it on its source, in the deployment's order. */
  runtimes: string[];
}

function startModel(config: AgentConfigApi): StartModel {
  const choice = resolvedChoice(config);
  const mode = sourceMode(choice.connectionId);
  const runtimes = modeRuntimes(config, mode).filter((agent) =>
    listedChoices(config, agent, mode).some((option) => sameChoice(option, choice)),
  );
  return { choice, runtimes };
}

/**
 * The model New task starts on and the agents that run it, decided together from a loaded config.
 * Both then stay for the visit: a source already displayed must not change silently when its
 * connection disappears and the server resolves another default. Ones from a `provisional` config,
 * the last visit's, give way to what the server resolves now; Run waits for that.
 */
export function useStartModel() {
  const [{ start }, setStart] = useState<{ start: StartModel; settled: boolean }>({
    start: { choice: NO_MODEL, runtimes: [] },
    settled: false,
  });
  const adoptStart = useCallback(
    (config: AgentConfigApi, provisional = false) =>
      setStart((current) => {
        if (current.settled) return current;
        const next = startModel(config);
        return { start: next, settled: !provisional && next.choice.connectionId !== null };
      }),
    [],
  );
  return { start, adoptStart };
}
