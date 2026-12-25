import type { AgentConfigApi } from '@/lib/api/agents';
import type { SubscriptionSnapshot } from '@/lib/api/subscriptionLogins';
import type { Locale } from '@/lib/i18n/locales';
import type { Translator } from '@/lib/i18n/translate';
import { modelMenuSections, type ModelMenuSections } from './modelMenu';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';
import {
  type ComposerMode,
  findSource,
  isProvidedId,
  isSubscriptionId,
  ownConnections,
  providedSources,
  sourceMode,
  subscriptionSources,
} from './providedModels';

// Where a model runs is part of the choice. A save that would list one id on two of an owner's
// connections is refused, but connections saved before that rule may still do so (`gpt-5` on two
// keys bills two accounts), so two choices are equal only when both halves are, and the label names
// the source only then.

/** A model and the connection it runs on; null names no connection, so it cannot run. */
export interface ModelChoice {
  model: string;
  connectionId: string | null;
}

export const NO_MODEL: ModelChoice = { model: '', connectionId: null };

export function sameChoice(a: ModelChoice, b: ModelChoice): boolean {
  return a.model === b.model && a.connectionId === b.connectionId;
}

/** The model a turn ran on, with its source. */
export function turnChoice(turn: {
  model: string;
  modelConnectionId?: string | null;
}): ModelChoice {
  return { model: turn.model, connectionId: turn.modelConnectionId ?? null };
}

/**
 * A picker's identity for a choice; `''` for none. Never stored or sent. One with no connection
 * keeps its name, or is `[null, name]` if that starts with `[`, so it can never collide with a
 * pair.
 */
export function choiceKey(choice: ModelChoice): string {
  if (!choice.model) return '';
  if (!choice.connectionId && !choice.model.startsWith('[')) return choice.model;
  return JSON.stringify([choice.connectionId, choice.model]);
}

/** A choice read from a stored draft, whose fields may be missing or malformed. */
export function storedChoice(model: unknown, connectionId: unknown): ModelChoice {
  if (typeof model !== 'string' || !model) return NO_MODEL;
  return {
    model,
    connectionId: typeof connectionId === 'string' && connectionId ? connectionId : null,
  };
}

/**
 * Every model an agent's picker lists, the provided sources' first, then the owner's connections',
 * then the agent's own subscription's. Exactly what the server accepts, so nothing is offered and
 * then refused. A composer `mode` keeps to its own kind.
 */
export function listedChoices(
  config: AgentConfigApi | null,
  runtime: string,
  mode?: ComposerMode,
): ModelChoice[] {
  return [
    ...(mode === 'subscription' ? [] : [...providedSources(config), ...ownConnections(config)]),
    ...(mode === 'models' ? [] : subscriptionSources(config)),
  ].flatMap((source) =>
    source.models
      .filter((model) => source.model_runtimes[model]?.includes(runtime))
      .map((model) => ({ model, connectionId: source.id })),
  );
}

/**
 * Whether a choice may not run here: a loaded catalog that is being read again, or one that does
 * not offer its exact source. Before any catalog has loaded, an inherited source is left to the
 * server, which checks it on every message.
 */
export function isModelUnavailable(
  config: AgentConfigApi | null,
  runtime: string,
  choice: ModelChoice,
  refreshing = false,
): boolean {
  if (config === null) return false;
  if (refreshing) return true;
  return !listedChoices(config, runtime).some((option) => sameChoice(option, choice));
}

/** What the server resolved for a new task, as a choice. */
export function resolvedChoice(config: AgentConfigApi): ModelChoice {
  return storedChoice(config.default_model, config.default_model_connection_id);
}

/**
 * A choice's model, with its source's name where another source lists the same model. A
 * subscription always says so: it runs on the owner's own plan, after they sign in.
 */
function sourceLabel(config: AgentConfigApi | null, choice: ModelChoice, t: Translator): string {
  const source = findSource(config, choice.connectionId);
  const listing = [
    ...(config?.provided_sources ?? []),
    ...(config?.model_connections ?? []),
    ...(config?.subscription_sources ?? []),
  ].filter((entry) => entry.models.includes(choice.model));
  if (isSubscriptionId(choice.connectionId)) {
    return source
      ? t('subscription.choice', { model: choice.model, account: source.name })
      : t('subscription.choiceUnknown', { model: choice.model });
  }
  if (!source) {
    const provided = isProvidedId(choice.connectionId);
    return t(provided ? 'modelSource.providedUnknown' : 'modelSource.personalUnknown', {
      model: choice.model,
    });
  }
  return listing.length > 1
    ? t('modelSource.personal', { model: choice.model, name: source.name })
    : choice.model;
}

/**
 * `sourceLabel`, or the bare model with no connection; one that cannot run here (`unavailable`)
 * says so.
 */
export function choiceLabel(
  config: AgentConfigApi | null,
  choice: ModelChoice,
  t: Translator,
  { unavailable = false }: { unavailable?: boolean } = {},
): string {
  if (!choice.connectionId) return choice.model;
  const label = sourceLabel(config, choice, t);
  return unavailable ? t('modelSource.unavailable', { label }) : label;
}

interface ModelPickerProps extends ModelMenuSections {
  value: string;
  options: string[];
  optionLabels: Record<string, string>;
  onChange: (key: string) => void;
}

/**
 * The new-task menu's plan models go by their ids alone under the plan's heading. A follow-up's
 * control keeps the label whole: nothing beside it names the plan.
 */
function shortenPlanLabels(
  config: AgentConfigApi | null,
  byKey: Map<string, ModelChoice>,
  optionLabels: Record<string, string>,
  optionGroups: Record<string, string>,
  t: Translator,
) {
  for (const [key, choice] of byKey) {
    if (!optionGroups[key] || !isSubscriptionId(choice.connectionId)) continue;
    if (optionLabels[key] === choiceLabel(config, choice, t)) optionLabels[key] = choice.model;
  }
}

/**
 * The props a `Picker` needs for these choices. `kept` is shown first when it is not listed (the
 * turn a follow-up inherits, or a pick that can no longer run), so the control never shows one
 * thing while another runs. `grouped` is the new-task menu, which says under each plan's heading
 * whether the owner is signed in to it, from `keptSignIns`.
 */
export function modelPicker(
  config: AgentConfigApi | null,
  listed: ModelChoice[],
  current: ModelChoice,
  onChange: (choice: ModelChoice) => void,
  t: Translator,
  {
    kept = current,
    grouped = false,
    keptSignIns = null,
    subscriptionSnapshots = null,
    locale,
    nowMs,
    onPlanSignIn,
  }: {
    kept?: ModelChoice;
    grouped?: boolean;
    keptSignIns?: ReadonlySet<string> | null;
    subscriptionSnapshots?: ReadonlyMap<string, SubscriptionSnapshot> | null;
    locale?: Locale;
    nowMs?: number;
    onPlanSignIn?: (target: PreTaskSignInTarget) => void;
  } = {},
): ModelPickerProps {
  const missing = kept.model && !listed.some((choice) => sameChoice(choice, kept));
  const choices = missing ? [kept, ...listed] : listed;
  // A model offered once keys by its own name; one offered by several sources keys by the pair.
  const keyOf = (choice: ModelChoice) =>
    choices.filter((each) => each.model === choice.model).length === 1 &&
    !choice.model.startsWith('[')
      ? choice.model
      : choiceKey(choice);
  const optionLabels: Record<string, string> = {};
  const byKey = new Map<string, ModelChoice>();
  for (const choice of choices) {
    const key = keyOf(choice);
    byKey.set(key, choice);
    optionLabels[key] = choiceLabel(config, choice, t, {
      unavailable: missing === true && choice === kept,
    });
  }
  const shown = choices.find((choice) => sameChoice(choice, current));
  const signIn = grouped
    ? { kept: keptSignIns, snapshots: subscriptionSnapshots, locale, nowMs, onPlanSignIn }
    : undefined;
  const sections = modelMenuSections(config, byKey, t, {
    unavailable: missing ? keyOf(kept) : undefined,
    signIn,
  });
  if (grouped) shortenPlanLabels(config, byKey, optionLabels, sections.optionGroups ?? {}, t);
  return {
    value: shown ? keyOf(shown) : choiceKey(current),
    options: [...byKey.keys()],
    optionLabels,
    onChange: (key) => {
      const next = byKey.get(key);
      if (next) onChange(next);
    },
    ...sections,
  };
}

/**
 * The picker for one turn of a conversation on `runtime`, or null when there is nothing to offer.
 * It keeps to the kind of source the conversation runs on (`ComposerMode`).
 */
export function turnModelPicker(
  config: AgentConfigApi | null,
  runtime: string,
  current: ModelChoice,
  onChange: (choice: ModelChoice) => void,
  t: Translator,
  inherited: ModelChoice,
): ModelPickerProps | null {
  const listed = listedChoices(config, runtime, sourceMode(inherited.connectionId));
  if (!listed.length) return null;
  return modelPicker(config, listed, current, onChange, t, {
    kept: current.model ? current : inherited,
  });
}

/**
 * What a follow-up must send to run on `choice` instead of `parent`'s source: nothing when both
 * match, since an omitted model inherits both together.
 */
export function modelOverride(
  parent: { model: string; modelConnectionId?: string | null },
  choice: ModelChoice,
): { model?: string; model_connection_id?: string } {
  if (!choice.model || sameChoice(turnChoice(parent), choice)) return {};
  return modelRequest(choice);
}

/** A choice as a message request names it. */
export function modelRequest(choice: ModelChoice): { model: string; model_connection_id?: string } {
  return {
    model: choice.model,
    ...(choice.connectionId ? { model_connection_id: choice.connectionId } : {}),
  };
}

/**
 * What the prompt rewriter is given. Hidden while connections are switched off, when no model can
 * be called.
 */
export function rewriteSource(config: AgentConfigApi | null, choice: ModelChoice) {
  return {
    model: choice.model,
    connectionId: choice.connectionId,
    hidden: config?.model_connections_enabled === false,
  };
}
