import type { AgentConfigApi, ProvidedModelNoteApi } from '@/lib/api/agents/config';
import type { SubscriptionSnapshot } from '@/lib/api/subscriptionLogins';
import type { Locale } from '@/lib/i18n/locales';
import type { Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import { formatUsd } from '@/lib/money';
import type { ModelChoice } from './modelSource';
import type { PickerGroupAction } from './PickerOptions';
import {
  formatComposerQuotaNotice,
  PLAN_SIGN_IN_NOTE,
  PLAN_SIGN_IN_SHORT,
  planSignIn,
} from './planSignIn';
import { findSource, isProvidedId, isSubscriptionId } from './providedModels';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';

// Nothing here describes a model on its own authority: a provided model with no note and nothing
// listed, and a model on the owner's own connection, is shown by its id alone.

type MenuRecords = Record<
  'optionGroups' | 'groupTags' | 'groupNotes' | 'optionNotes' | 'optionTags' | 'optionFacts',
  Record<string, string>
>;

/** The `Picker` props for a model menu's sections; one with nothing to say is left out. */
export type ModelMenuSections = Partial<MenuRecords> & {
  groupActions?: Record<string, PickerGroupAction>;
};

/**
 * The heading a choice's model is listed under, which names its source; none for a source the
 * config does not know.
 */
function sourceHeading(
  config: AgentConfigApi | null,
  choice: ModelChoice,
  t: Translator,
): string | undefined {
  const source = findSource(config, choice.connectionId);
  if (!source) return undefined;
  const key = isSubscriptionId(choice.connectionId)
    ? 'subscription.plan'
    : isProvidedId(choice.connectionId)
      ? 'modelSource.groupIncluded'
      : 'modelSource.groupOwn';
  return t(key, { name: source.name, account: source.name });
}

/** What the deployment's administrator says about a provided model, if anything. */
export function providedNote(
  config: AgentConfigApi | null,
  choice: ModelChoice,
): ProvidedModelNoteApi | undefined {
  const source = config?.provided_sources.find((entry) => entry.id === choice.connectionId);
  return source?.model_notes?.[choice.model];
}

/**
 * What a provided model's provider lists for it: its context size, its prices, or both; `''` for
 * neither.
 */
export function providedFacts(
  config: AgentConfigApi | null,
  { model, connectionId }: ModelChoice,
  t: Translator,
): string {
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
 * What a plan's label says in the new-task menu: the sign-in's state in short, and in whole on
 * hover.
 */
function planSignInAction(
  source: { agent: string; name: string },
  runtime: string,
  t: Translator,
  onPlanSignIn?: (target: PreTaskSignInTarget) => void,
): PickerGroupAction | undefined {
  if (!onPlanSignIn) return undefined;
  return {
    label: t('subscription.signInAction'),
    ariaLabel: t('subscription.signIn', { account: source.name }),
    onClick: () => onPlanSignIn({ runtime, agent: source.agent, account: source.name }),
  };
}

interface PlanSignInOptions {
  kept: ReadonlySet<string> | null;
  snapshots?: ReadonlyMap<string, SubscriptionSnapshot> | null;
  locale?: Locale;
  nowMs?: number;
  onPlanSignIn?: (target: PreTaskSignInTarget) => void;
}

function planNote(
  config: AgentConfigApi | null,
  choice: ModelChoice,
  t: Translator,
  signIn: PlanSignInOptions,
): { tag: string; note: string; action?: PickerGroupAction } | undefined {
  const source = config?.subscription_sources.find((entry) => entry.id === choice.connectionId);
  const runtime = source?.model_runtimes[choice.model]?.[0];
  if (!source || !runtime) return undefined;
  const state = planSignIn(config, runtime, signIn.kept);
  const short = PLAN_SIGN_IN_SHORT[state];
  const action =
    state === 'once' ? planSignInAction(source, runtime, t, signIn.onPlanSignIn) : undefined;
  const snapshot = signIn.snapshots?.get(runtime);
  const nowMs = signIn.nowMs ?? Date.now();
  const notice = formatComposerQuotaNotice(snapshot, t, signIn.locale, nowMs);
  const baseNote = t(PLAN_SIGN_IN_NOTE[state], { agent: source.agent });
  const note = notice ? `${baseNote} ${notice.note}` : baseNote;
  return {
    tag: notice?.tag ?? (short ? t(short) : ''),
    note,
    action,
  };
}

/**
 * The sections of a model menu, for the options `byKey` lists. A kept choice that cannot run here
 * (`unavailable`) gets no label, note, facts or tag. `signIn` is for the new-task menu, whose plan
 * labels carry the sign-in's state and any active rate-limit cooldown.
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
    signIn?: PlanSignInOptions;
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
  const groupActions: Record<string, PickerGroupAction> = {};
  for (const [key, choice] of byKey) {
    if (key === unavailable) continue;
    const group = sourceHeading(config, choice, t);
    if (!group) continue;
    sections.optionGroups[key] = group;
    const note = providedNote(config, choice);
    if (note?.description) sections.optionNotes[key] = note.description;
    if (note?.recommended) sections.optionTags[key] = t('modelSource.recommended');
    const facts = providedFacts(config, choice, t);
    if (facts) {
      sections.optionFacts[key] = facts;
      sections.groupNotes[group] = t('modelSource.includedNote');
    }
    const plan = signIn && planNote(config, choice, t, signIn);
    if (plan?.action) groupActions[group] = plan.action;
    else if (plan?.tag) sections.groupTags[group] = plan.tag;
    if (plan) sections.groupNotes[group] = plan.note;
  }
  const result: ModelMenuSections = Object.fromEntries(
    Object.entries(sections).filter(([, entries]) => Object.keys(entries).length > 0),
  );
  if (Object.keys(groupActions).length > 0) result.groupActions = groupActions;
  return result;
}
