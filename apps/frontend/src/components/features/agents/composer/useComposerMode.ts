import { useId, useRef, useState, type RefObject } from 'react';
import { connectionAgentName } from '@/components/features/settings/modelConnectionDisplay';
import type { AgentConfigApi } from '@/lib/api/agents';
import { composerMode, modeRuntimes, sourceMode, type ComposerMode } from './providedModels';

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
 * The mode is the one the owner switched to, else the one a kept draft was in
 * (its own, or its pick's), else the one their default model runs in. The
 * agent shown and run is the owner's pick where the mode offers it, else the
 * mode's first agent; a mode gets back the agent it showed when the owner
 * left it. The model is `useComposerModel`'s, which keeps one pick per mode.
 */
export function useComposerMode(
  config: AgentConfigApi | null,
  drafted: DraftedMode | null,
  taskBox: RefObject<HTMLTextAreaElement | null>,
) {
  const [chosen, setChosen] = useState<ComposerMode | null>(() => {
    if (drafted?.mode) return drafted.mode;
    return drafted?.chosenModel ? sourceMode(drafted.chosenModelConnectionId) : null;
  });
  const mode = composerMode(config, chosen);
  const agents = modeRuntimes(config, mode);
  const [picked, setRuntime] = useState(drafted?.runtime ?? '');
  const runtime = !config || agents.includes(picked) ? picked : (agents[0] ?? '');
  const left = useRef<Partial<Record<ComposerMode, string>>>({});
  const hintId = useId();

  // The caret goes back to the task, which the subscription mode's box then
  // describes.
  function switchMode(next: ComposerMode) {
    left.current[mode] = runtime;
    const kept = left.current[next];
    if (kept) setRuntime(kept);
    setChosen(next);
    taskBox.current?.focus();
  }

  return {
    mode,
    agents,
    /** Product names for the agent picker; the submitted runtime stays its id. */
    agentLabels: Object.fromEntries(agents.map((agent) => [agent, connectionAgentName(agent)])),
    runtime,
    setRuntime,
    switchMode,
    /** The id of the subscription mode's text, which describes the task box too. */
    hintId,
    describedBy: (base: string) => (mode === 'subscription' ? `${base} ${hintId}` : base),
    /** What a draft keeps: the mode the owner switched to, if they did. */
    draftFields: chosen ? { mode: chosen } : {},
    /** Whether the default mode offers the way into the other. */
    subscriptionOffered: mode === 'models' && modeRuntimes(config, 'subscription').length > 0,
  };
}

export type ComposerModes = ReturnType<typeof useComposerMode>;
