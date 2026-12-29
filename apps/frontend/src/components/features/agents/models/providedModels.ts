import type {
  AgentConfigApi,
  ModelConnectionOptionApi,
  ProvidedModelSourceApi,
  SubscriptionModelSourceApi,
} from '@/lib/api/agents';
import type { SubscriptionSignInTarget } from '@/components/features/agents/workspace/SubscriptionSignIn';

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
 * The new-task composer's two modes: `models` runs on a model connection, the owner's own or a
 * provided one; `subscription` runs an agent on its owner's own plan with the agent's vendor.
 */
export type ComposerMode = 'models' | 'subscription';

/** The mode a choice's source belongs to. */
export function sourceMode(connectionId: string | null | undefined): ComposerMode {
  return isSubscriptionId(connectionId) ? 'subscription' : 'models';
}

/**
 * The agents a mode offers, in the deployment's order; `models` leaves out those only a
 * subscription runs.
 */
export function modeRuntimes(config: AgentConfigApi | null, mode: ComposerMode): string[] {
  const runtimes = config?.runtimes ?? [];
  if (mode === 'subscription') {
    return runtimes.filter((runtime) => runtimeSubscription(config, runtime));
  }
  const signInOnly = new Set(config?.sign_in_only_runtimes);
  return runtimes.filter((runtime) => !signInOnly.has(runtime));
}

/**
 * The mode the composer shows: the one the owner chose, else the one of their default model's
 * source. Never `subscription` once a loaded config offers no agent on one.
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
  const connected = modeRuntimes(config, 'models');
  const onPlan = modeRuntimes(config, 'subscription');
  return (config?.runtimes ?? []).filter(
    (runtime) => connected.includes(runtime) || onPlan.includes(runtime),
  );
}

/**
 * The mode `runtime` runs in: `mode` where it offers the agent, else the other one where that does.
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
 * Whether this deployment keeps the owner's sign-in to `runtime`'s vendor for their other chats.
 */
export function keepsSignIn(config: AgentConfigApi | null, runtime: string): boolean {
  return config?.kept_sign_in_runtimes.includes(runtime) === true;
}

/**
 * The sign-in a chat on its agent's own subscription offers. None for a chat on a model connection.
 */
export function chatSignIn(
  config: AgentConfigApi | null,
  connectionId: string | null | undefined,
  runtime: string | null | undefined,
): SubscriptionSignInTarget | undefined {
  const source = subscriptionSources(config).find((entry) => entry.id === connectionId);
  if (!runtime || !source || !Object.values(source.model_runtimes).flat().includes(runtime)) {
    return undefined;
  }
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

/** A source by id: a provided one, a subscription, or one of the owner's own connections. */
export function findSource(
  config: AgentConfigApi | null,
  id: string | null | undefined,
): ModelConnectionOptionApi | undefined {
  return (
    config?.provided_sources.find((entry) => entry.id === id) ??
    config?.subscription_sources.find((entry) => entry.id === id) ??
    config?.model_connections.find((entry) => entry.id === id)
  );
}

/** The provided source a newcomer is pointed at: the oldest, where new owners start. */
export function leadingProvidedSource(
  config: AgentConfigApi | null,
): ProvidedModelSourceApi | undefined {
  return providedSources(config)[0];
}

/**
 * The one name that covers what the `models` mode runs on: the name the owner's enabled connections
 * and the provided sources all go by, or, with none of either, the provider the deployment offers a
 * key at. Null where there is no single name.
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
 * The line that says a turn ran on a provided model, on this deployment's key; `null` otherwise.
 */
export function usageSourceKey(
  usage: { source?: 'personal' | 'provided' | null } | null | undefined,
): 'modelSource.usageProvided' | null {
  return usage?.source === 'provided' ? 'modelSource.usageProvided' : null;
}
