import { getJson } from './request';

/** In English; `count` is the number its reason gives. */
export interface WorkSuggestion {
  id: string;
  title: string;
  reason: string;
  action: string;
  count: number;
}

export interface WorkInsights {
  suggestions: WorkSuggestion[];
  avatar: { data_url: string };
}

export async function getInsights(signal?: AbortSignal): Promise<WorkInsights> {
  return getJson('/v1/agent/insights', signal);
}
