import type { ApiSchemas } from './generated';
import { getJson } from './request';
import type { Sent } from './sent';

/** In English; `count` is the number its reason gives. */
export type WorkSuggestion = ApiSchemas['WorkSuggestion'];

export type WorkInsights = Sent<ApiSchemas['WorkInsights']>;

export async function getInsights(signal?: AbortSignal): Promise<WorkInsights> {
  return getJson('/v1/agent/insights', signal);
}
