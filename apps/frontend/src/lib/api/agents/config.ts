import { requestJson } from '../request';
import type { ModelSignInOffer } from '../modelConnections';
import type { GoalLimitsApi } from './goals';
import type { SourceControlLoadStatus } from './integrations';

export interface ModelConnectionOptionApi {
  id: string;
  name: string;
  models: string[];
  /**
   * The listed models a task can run now, each with the agents that can run it: what the server
   * accepts.
   */
  model_runtimes: Record<string, string[]>;
  model_efforts: Record<string, Record<string, ModelEffortOfferApi>>;
}

export interface ProvidedModelNoteApi {
  /** A few words about the model ("Fast"); `''` for none. */
  description: string;
  recommended: boolean;
}

/**
 * Millionths of a US dollar per million tokens. Zero is a listed price; a model with none listed
 * has no entry.
 */
export interface ProvidedModelPriceApi {
  input_price: number;
  output_price: number;
}

/**
 * A connection the deployment provides to every admitted owner (`oconn_…`); lists only models that
 * an agent can use.
 */
export interface ProvidedModelSourceApi extends ModelConnectionOptionApi {
  model_prices?: Record<string, ProvidedModelPriceApi>;
  model_context_lengths?: Record<string, number>;
  model_notes?: Record<string, ProvidedModelNoteApi>;
}

/**
 * An agent run on the owner's own vendor subscription (`sub_<runtime>`), signed in inside each
 * chat's sandbox; `name` is the account the owner signs in with.
 */
export interface SubscriptionModelSourceApi extends ModelConnectionOptionApi {
  agent: string;
}

/**
 * `supported`: `levels` are the declared ones that agent can send, weakest first. `unknown`: the
 * provider did not say. Auto is always available besides.
 */
export interface ModelEffortOfferApi {
  status: 'supported' | 'unsupported' | 'unknown';
  levels: string[];
  reason?: string;
}

export interface AgentConfigApi {
  skill_limits: import('@/lib/skillLimits').SkillLimits;
  goal_limits: GoalLimitsApi;
  attachment_limits: import('@/lib/attachmentLimits').AttachmentLimits;
  repos: string[];
  runtimes: string[];
  mcp_runtimes: string[];
  /** Runtimes that install task-selected plugins when a sandbox is initialized. */
  plugin_runtimes: string[];
  /**
   * The model of the owner's newest turn while its connection still lists it; null leaves the
   * choice to the owner.
   */
  default_model: string | null;
  default_model_connection_id: string | null;
  model_connections: ModelConnectionOptionApi[];
  /** A model chosen from one is submitted with the source's id as `model_connection_id`. */
  provided_sources: ProvidedModelSourceApi[];
  /** Submitted like a provided source. */
  subscription_sources: SubscriptionModelSourceApi[];
  /** Agents that no connection can run, only their owner's own vendor subscription. */
  sign_in_only_runtimes: string[];
  /** Agents whose sign-in is kept across the owner's chats. */
  kept_sign_in_runtimes: string[];
  model_connections_enabled: boolean;
  /** Null when none is offered. */
  model_sign_in: ModelSignInOffer | null;
  /**
   * The provider may keep models that the owner's connections could add; `listKeptModels` is asked
   * only then.
   */
  kept_models: boolean;
  /** Nothing can run yet; setup is gated separately. */
  model_connection_required: boolean;
  /** Disabled connections with a model they could run once enabled. */
  disabled_model_connections: number;
  /**
   * The owner has done what the deployment asks before choosing a repository; `repos` may still be
   * empty.
   */
  github_connected: boolean;
  github_install_url: string | null;
  /** `unavailable`: configured but not loaded; the service is retrying. */
  github_load_status: SourceControlLoadStatus;
}

/** `fresh` asks GitHub again instead of reusing the service's minute-old answer. */
export async function getAgentConfig(options: { fresh?: boolean } = {}): Promise<AgentConfigApi> {
  return requestJson(`/v1/agent/config${options.fresh ? '?fresh=true' : ''}`);
}
