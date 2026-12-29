import { useEffect, useId, useRef, useState } from 'react';
import { connectionAgentName } from '@/components/features/agents/models/modelConnectionDisplay';
import { useLocale } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { PLAN_SIGN_IN_SHORT, planSignIn, useSubscriptionPlanState } from './planSignIn';
import {
  agentMode,
  composerAgents,
  composerMode,
  modeRuntimes,
  runtimeSubscription,
  sourceMode,
  type ComposerMode,
} from '@/components/features/agents/models/providedModels';
import type { StartModel } from './useStartModel';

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
 * Each agent's line in the Agent menu: who makes it and, where only a plan runs it, the plan's
 * sign-in.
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
 * The agent shown: `picked` while it stands, else the first of the mode that is among `runners`,
 * which run the model New task starts on, else the first of the mode. An agent the owner is not
 * known to have picked (`owned`) stands only where it runs that model, or where none does.
 */
function shownAgent(
  config: AgentConfigApi,
  mode: ComposerMode,
  picked: string,
  owned: boolean,
  runners: string[],
): string {
  const agents = composerAgents(config);
  if (agents.includes(picked) && (owned || !runners.length || runners.includes(picked))) {
    return picked;
  }
  const offered = modeRuntimes(config, mode);
  return offered.find((agent) => runners.includes(agent)) ?? offered[0] ?? agents[0] ?? '';
}

/**
 * The new-task composer's mode (`ComposerMode`) and the agent it shows. The mode is the one the
 * owner last chose, by a model or by an agent that runs only in it, else a kept draft's, else
 * their default model's. The agent is the owner's pick, else the first of the mode that runs the
 * model New task starts on (`useStartModel`), else the first of the mode. A draft keeps the agent
 * it showed, picked or not, so one that cannot run that model gives way too, unless the draft has
 * a model of its own. Going back to a mode gives back the agent it showed.
 */
export function useComposerMode(
  config: AgentConfigApi | null,
  drafted: DraftedMode | null,
  start: StartModel,
  account?: string,
) {
  const { t } = useLocale();
  const [chosen, setChosen] = useState<ComposerMode | null>(() => {
    if (drafted?.mode) return drafted.mode;
    return drafted?.chosenModel ? sourceMode(drafted.chosenModelConnectionId) : null;
  });
  const started = start.choice.connectionId ? sourceMode(start.choice.connectionId) : null;
  const preferred = composerMode(config, chosen ?? started);
  const agents = composerAgents(config);
  const [picked, setRuntime] = useState(drafted?.runtime ?? '');
  // Whether `picked` is known to be the owner's choice, not one a draft only noted.
  const [owned, setOwned] = useState(Boolean(drafted?.chosenModel));
  const runners = preferred === started ? start.runtimes : [];
  const runtime = config ? shownAgent(config, preferred, picked, owned, runners) : picked;
  const mode = agentMode(config, preferred, runtime);
  // The agent each mode last showed, for the way back to it.
  const shown = useRef<Partial<Record<ComposerMode, string>>>({});
  useEffect(() => {
    if (runtime) shown.current[mode] = runtime;
  }, [mode, runtime]);
  const hintId = useId();
  const subscriptions = useSubscriptionPlanState(config, account);
  const { kept } = subscriptions;

  /** The owner's choice of an agent, by itself or by a model or mode chosen beside it. */
  function pick(agent: string) {
    setRuntime(agent);
    if (agent) setOwned(true);
  }

  function runtimeFor(next: ComposerMode) {
    const offered = modeRuntimes(config, next);
    if (!runtime || offered.includes(runtime)) return runtime;
    const previous = shown.current[next];
    return previous && offered.includes(previous) ? previous : (offered[0] ?? runtime);
  }

  /** Preview and commit a switch with the same agent selection. */
  function switchMode(next: ComposerMode) {
    pick(runtimeFor(next));
    setChosen(next);
  }

  /** The Agent menu's choice. One that runs only in the other mode moves the composer there. */
  function chooseAgent(next: string) {
    pick(next);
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
    runtimeFor,
    /** Whether `switchMode('models')` leads anywhere: some agent runs on a model connection. */
    canLeavePlan: !config || modeRuntimes(config, 'models').length > 0,
    /** The owner's plan the agent runs on in `subscription`, which the account menu names. */
    plan: mode === 'subscription' ? runtimeSubscription(config, runtime) : undefined,
    planSignIn: mode === 'subscription' ? planSignIn(config, runtime, kept) : undefined,
    subscriptions,
    /** The id of the subscription mode's text, which describes the task box too. */
    hintId,
    describedBy: (base?: string) =>
      mode === 'subscription' ? (base ? `${base} ${hintId}` : hintId) : base,
    /** What a draft keeps: the mode the owner switched to, if they did. */
    draftFields: chosen ? { mode: chosen } : {},
  };
}

export type ComposerModes = ReturnType<typeof useComposerMode>;
