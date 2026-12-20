import { useEffect, useId, useRef, useState } from 'react';
import { connectionAgentName } from '@/components/features/settings/modelConnectionDisplay';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import {
  agentMode,
  composerAgents,
  composerMode,
  modeRuntimes,
  runtimeSubscription,
  sourceMode,
  type ComposerMode,
} from './providedModels';

/** What a kept draft says about the mode; see `NewTaskDraft`. */
interface DraftedMode {
  mode?: ComposerMode;
  runtime: string;
  chosenModel: string;
  chosenModelConnectionId: string;
}

/**
 * The new-task composer's mode (`ComposerMode`) and the agent it shows.
 *
 * The Agent menu lists every agent either mode runs. The mode is the one the
 * owner chose by choosing a model in it, else the one a kept draft was in (its
 * own, or its pick's), else the one their default model runs in; an agent
 * that runs in only one mode (an agent only a plan runs, or one no plan runs)
 * is in that one, which its line in the menu says. The agent shown and run is
 * the owner's pick, else the first one of the mode. Going back to the other
 * mode gives back the agent it showed when that one does not run there. The
 * model is `useComposerModel`'s, which keeps one pick per mode.
 */
export function useComposerMode(config: AgentConfigApi | null, drafted: DraftedMode | null) {
  const t = useT();
  const [chosen, setChosen] = useState<ComposerMode | null>(() => {
    if (drafted?.mode) return drafted.mode;
    return drafted?.chosenModel ? sourceMode(drafted.chosenModelConnectionId) : null;
  });
  const preferred = composerMode(config, chosen);
  const agents = composerAgents(config);
  const [picked, setRuntime] = useState(drafted?.runtime ?? '');
  const runtime =
    !config || agents.includes(picked) ? picked : (modeRuntimes(config, preferred)[0] ?? '');
  const mode = agentMode(config, preferred, runtime);
  // The agent each mode last showed, for the way back to it.
  const shown = useRef<Partial<Record<ComposerMode, string>>>({});
  useEffect(() => {
    if (runtime) shown.current[mode] = runtime;
  }, [mode, runtime]);
  const hintId = useId();

  function switchMode(next: ComposerMode) {
    const offered = modeRuntimes(config, next);
    if (runtime && !offered.includes(runtime)) {
      const kept = shown.current[next];
      setRuntime(kept && offered.includes(kept) ? kept : (offered[0] ?? runtime));
    }
    setChosen(next);
  }

  // A line for each agent only a plan runs: choosing it runs on that plan.
  const planOnly = new Set(config?.sign_in_only_runtimes);
  const agentNotes: Record<string, string> = {};
  for (const agent of agents) {
    const plan = planOnly.has(agent) ? runtimeSubscription(config, agent) : undefined;
    if (plan) agentNotes[agent] = t('subscription.planOnly', { account: plan.name });
  }

  return {
    mode,
    agents,
    /** Product names for the agent picker; the submitted runtime stays its id. */
    agentLabels: Object.fromEntries(agents.map((agent) => [agent, connectionAgentName(agent)])),
    agentNotes,
    runtime,
    setRuntime,
    switchMode,
    /** The owner's plan the agent runs on in `subscription`, which the badge names. */
    plan: mode === 'subscription' ? runtimeSubscription(config, runtime) : undefined,
    /** The id of the subscription mode's text, which describes the task box too. */
    hintId,
    describedBy: (base: string) => (mode === 'subscription' ? `${base} ${hintId}` : base),
    /** What a draft keeps: the mode the owner switched to, if they did. */
    draftFields: chosen ? { mode: chosen } : {},
  };
}

export type ComposerModes = ReturnType<typeof useComposerMode>;
