import type { AgentConfigApi, ProvidedModelNoteApi } from '@/lib/api/agents/config';
import type { Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import { formatUsd } from '@/lib/money';
import type { ModelChoice } from './modelSource';
import { PLAN_SIGN_IN_NOTE, PLAN_SIGN_IN_SHORT, planSignIn } from './planSignIn';
import { findSource, isProvidedId, isSubscriptionId } from './providedModels';

// What a Model menu says beside its models, so an owner can choose one: who
// runs each model, under a label that names its source; what the
// deployment's administrator says about a provided model, under it, and then
// the context size and prices its provider lists; and, in the new-task menu,
// whether the owner is signed in to a plan, beside its label, with what comes
// next on hover. Nothing here describes a model on its
// own authority: a provided model with no note and nothing listed, and a model
// on the owner's own connection, is shown by its id alone.

type MenuRecords = Record<
  'optionGroups' | 'groupTags' | 'groupNotes' | 'optionNotes' | 'optionTags' | 'optionFacts',
  Record<string, string>
>;

/**
 * The `Picker` props for a model menu's sections, notes, facts and tags; one
 * with nothing to say is left out.
 */
export type ModelMenuSections = Partial<MenuRecords> & {
  /** What the facts are, said under the list while a row shows any. */
  factsNote?: string;
};

/**
 * The heading a choice's model is listed under: a provided source is included
 * with the deployment, a connection is the owner's own, and a plan is the
 * owner's plan with the agent's vendor. Each names its source. None for a
 * source the config does not know.
 */
function sourceHeading(
  config: AgentConfigApi | null,
  choice: ModelChoice,
  t: Translator,
): string | undefined {
  const source = findSource(config, choice.connectionId);
  if (!source) return undefined;
  if (isSubscriptionId(choice.connectionId)) {
    return t('subscription.plan', { account: source.name });
  }
  return t(
    isProvidedId(choice.connectionId) ? 'modelSource.groupIncluded' : 'modelSource.groupOwn',
    {
      name: source.name,
    },
  );
}

/** What the deployment's administrator says about a provided model, if anything. */
export function providedNote(
  config: AgentConfigApi | null,
  choice: ModelChoice,
): ProvidedModelNoteApi | undefined {
  if (!isProvidedId(choice.connectionId)) return undefined;
  const source = config?.provided_sources.find((entry) => entry.id === choice.connectionId);
  return source?.model_notes?.[choice.model];
}

/**
 * What a provided model's provider lists for it, on one line: its context
 * size, its prices, or both. A part the listing does not give is left out, and
 * a listed price of zero is shown as one. `''` when it gives neither.
 */
export function providedFacts(
  config: AgentConfigApi | null,
  { model, connectionId }: ModelChoice,
  t: Translator,
): string {
  if (!isProvidedId(connectionId)) return '';
  const source = config?.provided_sources.find((entry) => entry.id === connectionId);
  const context = source?.model_context_lengths?.[model];
  const price = source?.model_prices?.[model];
  const parts: string[] = [];
  if (context) parts.push(t('modelSource.context', { size: formatTokens(context) }));
  if (price) {
    const input = formatUsd(price.input_price, { precise: true });
    const output = formatUsd(price.output_price, { precise: true });
    parts.push(t('modelSource.price', { input, output }));
  }
  return parts.join(' · ');
}

/**
 * What a plan's label says in the new-task menu: the sign-in's state in short
 * beside it, and in whole, with the next step, on hover.
 */
function planNote(
  config: AgentConfigApi | null,
  choice: ModelChoice,
  t: Translator,
  kept: ReadonlySet<string> | null,
): { tag: string; note: string } | undefined {
  const source = config?.subscription_sources.find((entry) => entry.id === choice.connectionId);
  const runtime = source?.model_runtimes[choice.model]?.[0];
  if (!source || !runtime) return undefined;
  const state = planSignIn(config, runtime, kept);
  const short = PLAN_SIGN_IN_SHORT[state];
  return {
    tag: short ? t(short) : '',
    note: t(PLAN_SIGN_IN_NOTE[state], { agent: source.agent }),
  };
}

/**
 * The sections of a model menu, for the options `byKey` lists. Each model is
 * under its source's label, in the order the options came, so a source's
 * models sit together. A kept choice that cannot run here (`unavailable`)
 * stays first with no label, no note, no facts and no tag: no source offers it to
 * this agent.
 *
 * `signIn` is for the new-task menu, which lists the owner's plans beside the
 * connections: a plan's label then carries the sign-in's state
 * (`PlanSignIn`), from the agents whose sign-in is kept for the owner. A
 * follow-up's menu lists only its chat's kind of source, and the chat does
 * its own signing in.
 */
export function modelMenuSections(
  config: AgentConfigApi | null,
  byKey: Map<string, ModelChoice>,
  t: Translator,
  {
    unavailable,
    signIn,
  }: {
    unavailable?: string;
    signIn?: { kept: ReadonlySet<string> | null };
  },
): ModelMenuSections {
  const sections: MenuRecords = {
    optionGroups: {},
    groupTags: {},
    groupNotes: {},
    optionNotes: {},
    optionTags: {},
    optionFacts: {},
  };
  for (const [key, choice] of byKey) {
    if (key === unavailable) continue;
    const group = sourceHeading(config, choice, t);
    if (!group) continue;
    sections.optionGroups[key] = group;
    const note = providedNote(config, choice);
    if (note?.description) sections.optionNotes[key] = note.description;
    if (note?.recommended) sections.optionTags[key] = t('modelSource.recommended');
    const facts = providedFacts(config, choice, t);
    if (facts) sections.optionFacts[key] = facts;
    const plan = signIn && planNote(config, choice, t, signIn.kept);
    if (plan?.tag) sections.groupTags[group] = plan.tag;
    if (plan) sections.groupNotes[group] = plan.note;
  }
  const said: ModelMenuSections = Object.fromEntries(
    Object.entries(sections).filter(([, entries]) => Object.keys(entries).length > 0),
  );
  if (said.optionFacts) said.factsNote = t('modelSource.factsNote');
  return said;
}
