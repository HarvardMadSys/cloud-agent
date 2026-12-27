import type { ApiSchemas } from '../generated';
import { requestJson } from '../request';
import type { Sent } from '../sent';

/**
 * One of the owner's enabled connections. `model_runtimes`: the listed models a task can run now,
 * each with the agents that can run it: what the server accepts.
 */
export type ModelConnectionOptionApi = Sent<ApiSchemas['ModelConnectionOption']>;

/** `description`: a few words about the model ("Fast"); `''` for none. */
export type ProvidedModelNoteApi = Sent<ApiSchemas['ProvidedModelNote']>;

/**
 * Millionths of a US dollar per million tokens. Zero is a listed price; a model with none listed
 * has no entry.
 */
export type ProvidedModelPriceApi = Sent<ApiSchemas['ProvidedModelPrice']>;

/**
 * A connection the deployment provides to every admitted owner (`oconn_…`); lists only models that
 * an agent can use.
 */
export type ProvidedModelSourceApi = Sent<ApiSchemas['ProvidedModelSource']>;

/**
 * An agent run on the owner's own vendor subscription (`sub_<runtime>`), signed in inside each
 * chat's sandbox; `name` is the account the owner signs in with.
 */
export type SubscriptionModelSourceApi = Sent<ApiSchemas['SubscriptionModelSource']>;

/**
 * `supported`: `levels` are the declared ones that agent can send, weakest first. `unknown`: the
 * provider did not say. Auto is always available besides.
 */
export type ModelEffortOfferApi = Sent<ApiSchemas['ModelEffortOffer']>;

/**
 * `default_model` is the model of the owner's newest turn while its connection still lists it;
 * null leaves the choice to the owner. A model chosen from a provided or subscription source is
 * submitted with the source's id as `model_connection_id`. `kept_models`: `listKeptModels` is asked
 * only when it is true. `github_connected`: the owner has done what the deployment asks before
 * choosing a repository; `repos` may still be empty.
 */
export type AgentConfigApi = Sent<Omit<ApiSchemas['AgentConfigResponse'], 'named_projects'>> & {
  named_projects?: Sent<ApiSchemas['NamedProjectResponse']>[];
};

export interface AgentConfigRead {
  /** Ask GitHub again instead of reusing the service's minute-old answer. */
  fresh?: boolean;
  /** Ask GitHub again if it has just failed. That failure answers for half a minute otherwise. */
  retry?: boolean;
}

export async function getAgentConfig({
  fresh,
  retry,
}: AgentConfigRead = {}): Promise<AgentConfigApi> {
  return requestJson(`/v1/agent/config${fresh ? '?fresh=true' : retry ? '?retry=true' : ''}`);
}
