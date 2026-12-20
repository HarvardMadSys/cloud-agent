import { useEffect, useId, useRef, useState } from 'react';
import { connectionAgentName } from '@/components/features/settings/modelConnectionDisplay';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { PLAN_SIGN_IN_SHORT, planSignIn, useKeptSignIns } from './planSignIn';
import {
  agentMode,
  composerAgents,
  composerMode,
  modeRuntimes,
  runtimeSubscription,
  sourceMode,
  type ComposerMode,
} from './providedModels';

/** Who makes each agent, for its line in the Agent menu. */
const AGENT_ABOUT: Readonly<Record<string, TranslationKey>> = {
  antigravity: 'agent.about.antigravity',
  'claude-code': 'agent.about.claude-code',
  codex: 'agent.about.codex',
  grok: 'agent.about.grok',
  kilo: 'agent.about.kilo',
  muse: 'agent.about.muse',
  opencode: 'agent.about.opencode',
  pi: 'agent.about.pi',
};

/** For an agent only a plan runs: that it does, and whether the owner is signed in to it. */
function planOnlyNote(
  config: AgentConfigApi | null,
  agent: string,
  kept: ReadonlySet<string> | null,
  t: Translator,
): string[] {
  const plan = config?.sign_in_only_runtimes.includes(agent)
    ? runtimeSubscription(config, agent)
    : undefined;
  if (!plan) return [];
  const state = PLAN_SIGN_IN_SHORT[planSignIn(config, agent, kept)];
  return [t('subscription.planOnly', { account: plan.name }), state ? t(state) : ''];
}

/**
 * Each agent's line in the Agent menu: who makes it and, for an agent only a
 * plan runs, that choosing it runs on that plan and whether the owner is
 * signed in to it (`PlanSignIn`). An agent with none of these has none.
 */
function agentNotes(
  config: AgentConfigApi | null,
  agents: string[],
  kept: ReadonlySet<string> | null,
  t: Translator,
) {
  const notes: Record<string, string> = {};
  for (const agent of agents) {
    const lines = [
      Object.hasOwn(AGENT_ABOUT, agent) ? t(AGENT_ABOUT[agent]) : '',
      ...planOnlyNote(config, agent, kept, t),
    ].filter(Boolean);
    if (lines.length) notes[agent] = lines.join(' · ');
  }
  return notes;
}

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
 * owner last chose, by choosing a model in it or an agent that runs only in it
 * (an agent only a plan runs, or one no plan runs, which its line in the menu
 * says), else the one a kept draft was in (its own, or its pick's), else the
 * one their default model runs in; an agent that runs in only one mode is in
 * that one. The agent shown and run is the owner's pick, else the first one of
 * the mode, else the first one of the other. Going back to the other mode
 * gives back the agent it showed when that one does not run there. The model
 * is `useComposerModel`'s, which keeps one pick per mode.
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
    !config || agents.includes(picked)
      ? picked
      : (modeRuntimes(config, preferred)[0] ?? agents[0] ?? '');
  const mode = agentMode(config, preferred, runtime);
  // The agent each mode last showed, for the way back to it.
  const shown = useRef<Partial<Record<ComposerMode, string>>>({});
  useEffect(() => {
    if (runtime) shown.current[mode] = runtime;
  }, [mode, runtime]);
  const hintId = useId();
  const kept = useKeptSignIns(config);

  function switchMode(next: ComposerMode) {
    const offered = modeRuntimes(config, next);
    if (runtime && !offered.includes(runtime)) {
      const kept = shown.current[next];
      setRuntime(kept && offered.includes(kept) ? kept : (offered[0] ?? runtime));
    }
    setChosen(next);
  }

  /** The Agent menu's choice. One that runs only in the other mode moves the composer there. */
  function chooseAgent(next: string) {
    setRuntime(next);
    const moved = agentMode(config, mode, next);
    if (moved !== preferred) setChosen(moved);
  }

  return {
    mode,
    agents,
    /** Product names for the agent picker; the submitted runtime stays its id. */
    agentLabels: Object.fromEntries(agents.map((agent) => [agent, connectionAgentName(agent)])),
    agentNotes: agentNotes(config, agents, kept, t),
    runtime,
    setRuntime,
    chooseAgent,
    switchMode,
    /** Whether `switchMode('models')` leads anywhere: some agent runs on a model connection. */
    canLeavePlan: !config || modeRuntimes(config, 'models').length > 0,
    /** The owner's plan the agent runs on in `subscription`, which the badge names. */
    plan: mode === 'subscription' ? runtimeSubscription(config, runtime) : undefined,
    /** Whether the owner is signed in to that plan before the task starts. */
    planSignIn: mode === 'subscription' ? planSignIn(config, runtime, kept) : undefined,
    /** The id of the subscription mode's text, which describes the task box too. */
    hintId,
    describedBy: (base: string) => (mode === 'subscription' ? `${base} ${hintId}` : base),
    /** What a draft keeps: the mode the owner switched to, if they did. */
    draftFields: chosen ? { mode: chosen } : {},
  };
}

export type ComposerModes = ReturnType<typeof useComposerMode>;
