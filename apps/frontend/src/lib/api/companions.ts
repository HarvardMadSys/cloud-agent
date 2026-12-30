import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson } from './request';
import type { Sent } from './sent';

const PROFILE = '/v1/agent/profile';

/** The account's companion, and whether the owner chose it. */
export type Companion = Sent<ApiSchemas['CompanionResponse']>;

export type CompanionName = Companion['companion'];

/** Every companion, drawn as it would look on this account. */
export async function getCompanions(
  signal?: AbortSignal,
): Promise<Sent<ApiSchemas['CompanionChoices']>> {
  return getJson(`${PROFILE}/companions`, signal);
}

export async function chooseCompanion(companion: CompanionName): Promise<Companion> {
  return requestJson<Companion>(`${PROFILE}/companion`, jsonRequest('PUT', { companion }));
}
