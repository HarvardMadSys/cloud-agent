import type {
  AgentConfigApi,
  ModelConnectionOptionApi,
  ProvidedModelSourceApi,
  SubscriptionModelSourceApi,
} from '@/lib/api/agents';
import type { SubscriptionSignInTarget } from '../workspace/SubscriptionSignIn';

// Models the deployment provides, as their owner-facing pages read them.
//
// A provided source (`oconn_…`) sits beside the owner's own connections
// (`mconn_…`) and is chosen the same way: a model and the source's id. It is
// every owner's, with the same models for everyone, and runs on the
// deployment's key; nothing here counts what an owner may spend on it.

const PROVIDED_PREFIX = 'oconn_';
const SUBSCRIPTION_PREFIX = 'sub_';

/** Whether an id names a connection the deployment provides. */
export function isProvidedId(id: string | null | undefined): boolean {
  return typeof id === 'string' && id.startsWith(PROVIDED_PREFIX);
}

/** Whether an id names an agent's own subscription (`sub_<runtime>`), not a connection. */
export function isSubscriptionId(id: string | null | undefined): boolean {
  return typeof id === 'string' && id.startsWith(SUBSCRIPTION_PREFIX);
}

/** The agents on offer on the owner's own subscriptions; none where model connections are off. */
export function subscriptionSources(config: AgentConfigApi | null): SubscriptionModelSourceApi[] {
  return config?.model_connections_enabled === false ? [] : (config?.subscription_sources ?? []);
}

/**
 * The new-task composer's two modes. `models` runs on a model connection, the
 * owner's own or one the deployment provides; `subscription` runs an agent on
 * its owner's own plan with the agent's vendor. The Model menu lists both, the
 * plan's models in a section of their own, and the mode is the one of the
 * model the owner chose there; the composer says so while it is `subscription`.
 */
export type ComposerMode = 'models' | 'subscription';

/** The mode a choice's source belongs to. */
export function sourceMode(connectionId: string | null | undefined): ComposerMode {
  return isSubscriptionId(connectionId) ? 'subscription' : 'models';
}

/**
 * The agents a mode offers, in the deployment's order: in `subscription`, the
 * ones some subscription runs; in `models`, every agent but those only a
 * subscription runs.
 */
export function modeRuntimes(config: AgentConfigApi | null, mode: ComposerMode): string[] {
  const runtimes = config?.runtimes ?? [];
  if (mode === 'subscription') {
    const offered = new Set(
      subscriptionSources(config).flatMap((source) => Object.values(source.model_runtimes).flat()),
    );
    return runtimes.filter((runtime) => offered.has(runtime));
  }
  const signInOnly = new Set(config?.sign_in_only_runtimes);
  return runtimes.filter((runtime) => !signInOnly.has(runtime));
}

/**
 * The mode the composer shows: the one the owner chose, else the one their
 * default model's source belongs to. Never `subscription` once a loaded
 * config offers no agent on one.
 */
export function composerMode(
  config: AgentConfigApi | null,
  chosen: ComposerMode | null,
): ComposerMode {
  const mode = chosen ?? sourceMode(config?.default_model_connection_id);
  if (mode === 'subscription' && config && !modeRuntimes(config, mode).length) return 'models';
  return mode;
}

/** Every agent either mode offers, in the deployment's order. */
export function composerAgents(config: AgentConfigApi | null): string[] {
  const offered = new Set([
    ...modeRuntimes(config, 'models'),
    ...modeRuntimes(config, 'subscription'),
  ]);
  return (config?.runtimes ?? []).filter((runtime) => offered.has(runtime));
}

/**
 * The mode `runtime` runs in: `mode` where it offers the agent, else the
 * other one where that does. An agent only a plan runs (Grok Build) is
 * always in `subscription`, and one no plan runs always in `models`.
 */
export function agentMode(
  config: AgentConfigApi | null,
  mode: ComposerMode,
  runtime: string,
): ComposerMode {
  if (!config || !runtime || modeRuntimes(config, mode).includes(runtime)) return mode;
  const other = mode === 'models' ? 'subscription' : 'models';
  return modeRuntimes(config, other).includes(runtime) ? other : mode;
}

/** The owner's own plan that runs `runtime`, while the deployment offers one. */
export function runtimeSubscription(
  config: AgentConfigApi | null,
  runtime: string,
): SubscriptionModelSourceApi | undefined {
  return subscriptionSources(config).find((source) =>
    Object.values(source.model_runtimes).some((runtimes) => runtimes.includes(runtime)),
  );
}

/**
 * The subscription a chat runs on, while this deployment offers it for the
 * chat's agent: what its sign-in is named by. `undefined` for any other source.
 */
export function chatSubscription(
  config: AgentConfigApi | null,
  connectionId: string | null | undefined,
  runtime: string | null | undefined,
): SubscriptionModelSourceApi | undefined {
  if (!isSubscriptionId(connectionId) || !runtime) return undefined;
  return subscriptionSources(config).find(
    (source) =>
      source.id === connectionId &&
      Object.values(source.model_runtimes).some((runtimes) => runtimes.includes(runtime)),
  );
}

/**
 * Whether this deployment keeps the owner's sign-in to `runtime`'s vendor for
 * their other chats: one sign-in, in any chat, signs in the rest.
 */
export function keepsSignIn(config: AgentConfigApi | null, runtime: string): boolean {
  return config?.kept_sign_in_runtimes.includes(runtime) === true;
}

/**
 * The sign-in a chat on its agent's own subscription offers: the agent, the
 * account it signs in to, and whether the deployment keeps that sign-in for
 * the owner's other chats. None for a chat on a model connection.
 */
export function chatSignIn(
  config: AgentConfigApi | null,
  connectionId: string | null | undefined,
  runtime: string | null | undefined,
): SubscriptionSignInTarget | undefined {
  const source = chatSubscription(config, connectionId, runtime);
  if (!source || !runtime) return undefined;
  return {
    account: source.name,
    agent: source.agent,
    runtime,
    kept: keepsSignIn(config, runtime),
  };
}

/** The provided sources on offer; none where model connections are switched off. */
export function providedSources(config: AgentConfigApi | null): ProvidedModelSourceApi[] {
  return config?.model_connections_enabled === false ? [] : (config?.provided_sources ?? []);
}

/** The owner's own enabled connections on offer. */
export function ownConnections(config: AgentConfigApi | null): ModelConnectionOptionApi[] {
  return config?.model_connections_enabled === false ? [] : (config?.model_connections ?? []);
}

/** The provided source with this id, whether or not it is on offer right now. */
function providedSource(
  config: AgentConfigApi | null,
  id: string | null | undefined,
): ProvidedModelSourceApi | undefined {
  return id ? config?.provided_sources.find((source) => source.id === id) : undefined;
}

/** A source by id: a provided one, or one of the owner's own connections. */
export function findSource(
  config: AgentConfigApi | null,
  id: string | null | undefined,
): ModelConnectionOptionApi | undefined {
  if (!id) return undefined;
  return (
    providedSource(config, id) ??
    config?.subscription_sources.find((entry) => entry.id === id) ??
    config?.model_connections.find((entry) => entry.id === id)
  );
}

/** Whether any provided source has a model some agent can run for this owner. */
export function hasRunnableProvidedModel(config: AgentConfigApi | null): boolean {
  return providedSources(config).some((source) =>
    source.models.some((model) => (source.model_runtimes[model]?.length ?? 0) > 0),
  );
}

/**
 * Whether nothing can run until the owner adds a connection of their own.
 *
 * The server says so (`model_connection_required`), and it already counts a
 * provided model as enough. A provided model that can run is checked here too,
 * so an answer that lists one never sends its owner to set up a key.
 */
export function modelSetupRequired(config: AgentConfigApi | null): boolean {
  return config?.model_connection_required === true && !hasRunnableProvidedModel(config);
}

/** The provided source a newcomer is pointed at: the oldest, where new owners start. */
export function leadingProvidedSource(
  config: AgentConfigApi | null,
): ProvidedModelSourceApi | undefined {
  return providedSources(config)[0];
}

/**
 * What the composer's `models` mode runs on, by the one name that covers it:
 * the name the owner's own enabled connections and the provided sources all
 * go by, or, with none of either, the provider the deployment offers a key at,
 * which that mode's notice then offers (not where it asks to enable a
 * connection instead). Null where they go by several names, or there is
 * nothing to name: the copy then says "a model connection".
 */
export function modelsModeName(config: AgentConfigApi | null): string | null {
  const names = new Set(
    [...ownConnections(config), ...providedSources(config)]
      .map((source) => source.name.trim())
      .filter(Boolean),
  );
  if (names.size > 1) return null;
  const [name] = names;
  if (name) return name;
  if (config?.model_connections_enabled !== true || config.disabled_model_connections > 0) {
    return null;
  }
  return config.model_sign_in?.name.trim() || null;
}

/**
 * The line that says a turn ran on a provided model, on this deployment's
 * key; `null` for a turn on the owner's own connection, or one that named no
 * connection, which has no such line.
 */
export function usageSourceKey(
  usage: { source?: 'personal' | 'provided' | null } | null | undefined,
): 'modelSource.usageProvided' | null {
  return usage?.source === 'provided' ? 'modelSource.usageProvided' : null;
}
